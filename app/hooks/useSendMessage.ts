"use client";


import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { isGatewayDown, relay, RelayError, sendTransportOutcome, type OFMedia, type OFMessage, type RelayContext, type SendMessageBody, type VaultMedia } from "@/lib/relay";
import { type FanId } from "@/lib/fanId";
import { relayNow } from "@/lib/ageClock";
import { bumpAfterSend, patchChatCaches, settleSentRow, type SentMessage } from "@/lib/chatsCache";
import { ATTACH_AGAIN_REASON, parseSendFailure, plainReason, UNCERTAIN, type SendFailure } from "@/lib/sendFailure";
import { detailText, isPlatformLacks, namesLack, namesPlatform } from "@/lib/refusalDetail";
import { accountPlatform } from "@/lib/platformTable";
import { cachedAccountRow, useRosterRef } from "@/hooks/useAccountRow";
import { useEmployee } from "@/contexts/EmployeeContext";
import { useOptionalUser } from "@/contexts/UserContext";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import {
  adoptOutbox, discardQueued, holdOutbox, isOutboxCheckChat, isOutboxDeleted, isOutboxNotSent, savedOutbox, setOutboxPrincipal,
  warmOutbox, type OutboxHold, type OutboxSend,
} from "@/lib/outboxFlusher";
import type { StoredRow } from "@/lib/outboxStore";
import { chatterLogin, principalOf } from "@/lib/outbox";
import { uploadErrorText, uploadToVault, type PendingUpload } from "@/hooks/useComposerUploads";
import { sendStash, type RetryOpts, type ScriptSendStep, type SendInput, type StashEntry } from "@/lib/sendStash";
import { newOpId, sendKey, withRetainedOp, type RetainedOps } from "@/lib/opId";
import {
  classifySendError, markSendPosting, sendPerfDone, sendPerfFailed, startSendPerf, type SendPerf,
} from "@/lib/sendPerf";

import { markScriptSent, refreshFanSent } from "./useSavedReplies";
import { episodeSendAccepted, episodeSendRefused } from "./useUpdateEpisode";
import { useChatMessages } from "./useChatMessages";
import { scheduledSendsKey } from "./useServerScheduledSends";

// OF's native queue lags/rejects too-near times, so near ones ride our executor.
export const EXECUTOR_MAX_MINUTES = 15;

export type SendSettled = { sent: true } | { sent: false; failure?: SendFailure };

export type SendStatus = "sent" | "scheduled" | "failed";

export interface SendOutcome {
  tempId: number;
  failure: SendFailure | null;
  settled: Promise<SendSettled>;
}

// Shared by every hook instance: two can write one Fan's cache, and per-instance counters would reuse an id and overwrite a message. Negative never collides with OF.
let nextTempId = -1;

let nextPlaceholderId = -1_000_000_000;
const pendingPosts = new Map<string, Promise<void>>();
const queuedTemps = new Set<number>();
const POST_QUEUE_WAIT_MS = 65_000;
let lastAt = 0;
const nextAt = () => (lastAt = Math.max(Date.now(), lastAt + 1));

const STEP_SENDING: SendFailure = { reason: "This script step is still sending" };
const STEP_UNCERTAIN: SendFailure = { uncertain: true, reason: "This script step may have sent. Check the chat." };
const scriptSends = new Map<string, SendFailure>();
const scriptSendListeners = new Set<() => void>();
let scriptSendVersion = 0;

function scriptSendKey(accountId: string, fanId: FanId, step: ScriptSendStep): string {
  return JSON.stringify([accountId, String(fanId), step.scriptId, step.scriptStep]);
}

export function scriptSendBlock(
  accountId: string | null, fanId: FanId | null, step: ScriptSendStep | null | undefined,
): SendFailure | undefined {
  if (accountId && fanId != null && step) return scriptSends.get(scriptSendKey(accountId, fanId, step));
}

function subscribeScriptSends(listener: () => void): () => void {
  scriptSendListeners.add(listener);
  return () => { scriptSendListeners.delete(listener); };
}

export function useScriptSendBlocks(): void {
  useSyncExternalStore(subscribeScriptSends, () => scriptSendVersion, () => 0);
}

function informScriptSendListeners() {
  scriptSendVersion++;
  scriptSendListeners.forEach((listener) => listener());
}

async function trackScriptSend<T extends SendSettled>(
  accountId: string, fanId: FanId, step: ScriptSendStep | undefined, send: () => Promise<T>,
): Promise<T> {
  if (!step) return send();
  const key = scriptSendKey(accountId, fanId, step);
  scriptSends.set(key, STEP_SENDING);
  informScriptSendListeners();
  try {
    const outcome = await send();
    if (!outcome.sent && outcome.failure?.uncertain) scriptSends.set(key, STEP_UNCERTAIN);
    return outcome;
  } finally {
    if (scriptSends.get(key) === STEP_SENDING) scriptSends.delete(key);
    informScriptSendListeners();
  }
}


function placeholderMedia(file: File, previewUrl: string | null): VaultMedia {
  return {
    id: nextPlaceholderId--,
    type: file.type.startsWith("video") ? "video" : "photo",
    files: null,
    _localPreview: previewUrl ?? undefined,
  };
}

function buildBody(input: SendInput, attached: VaultMedia[], acceptConsent = false): SendMessageBody {
  const body: SendMessageBody = {
    text: input.text,
    locked_text: input.lockedText ?? false,
    price: input.price ?? 0,
    media_files: attached.map((m) => m._claim ?? m.id),
  };
  if (input.previews && input.previews.length > 0 && (input.price ?? 0) > 0) {
    body.previews = input.previews;
  }
  if (input.replyToMessageId) body.reply_to_message_id = input.replyToMessageId;
  if (input.taggedUsers && input.taggedUsers.length > 0) {
    body.tagged_users = input.taggedUsers;
  }
  if (input.giphyId) body.giphy_id = input.giphyId;
  if (input.savedReplyId != null) body.saved_reply_id = input.savedReplyId;
  if (acceptConsent) body.accept_consent = true;
  return body;
}

export interface UseSendMessageOpts {
  accountId: string | null;
  fanId: FanId | null;
  fromUserId?: number | string;
  fromUserName?: string;
  hookHandle: ReturnType<typeof useChatMessages>;
  onStart?: () => void;
  onSettled?: (status: SendStatus) => void;
}

interface SendOpts extends SendInput {
  uploads?: PendingUpload[];
  clickedAt?: number;
}

function vaultToOFMedia(v: VaultMedia): OFMedia {
  // Local preview wins: the CDN hasn't seen a just-uploaded file yet, and fresh claims have no `files`.
  const thumbUrl =
    v._localPreview || v.files?.thumb?.url || null;
  const sourceUrl =
    v._localPreview ||
    v.files?.full?.url ||
    v.files?.preview?.url ||
    null;
  return {
    id: v.id,
    type: v.type,
    files: {
      thumb: thumbUrl ? { url: thumbUrl } : null,
      source: sourceUrl ? { url: sourceUrl } : null,
    },
  };
}

function hasMedia(entry: StashEntry): boolean {
  return (entry.input.attached?.length ?? 0) + entry.files.length > 0 || !!entry.input.giphyId;
}

export function useSendMessage(opts: UseSendMessageOpts) {
  const { accountId, fanId, fromUserId, fromUserName, hookHandle, onStart, onSettled } = opts;
  const { appendLocal, reconcileLocal, failLocal, queueLocal, dropLocal } = hookHandle;
  const qc = useQueryClient();
  const { current: currentEmployee } = useEmployee();
  const employeeId = currentEmployee?.id ?? null;
  const chatterCtx = useOptionalChatter();
  const chatterId = chatterCtx?.chatter?.chatter_id ?? null;
  const ownerId = useOptionalUser()?.user?.user_id ?? null;
  const login = ownerId ?? (chatterId ? chatterLogin(chatterId) : null);
  const chatterAccounts = useRef(chatterCtx?.accounts);
  useEffect(() => { chatterAccounts.current = chatterCtx?.accounts; }, [chatterCtx?.accounts]);
  const agencyOf = useCallback(
    (acct: string) => ownerId ?? chatterAccounts.current?.find((a) => a.account_id === acct)?.owner_id ?? null,
    [ownerId],
  );

  const [inflight, setInflight] = useState(0);
  const roster = useRosterRef();

  const report = useCallback((ending: Promise<SendSettled | undefined>) => {
    void ending.then(
      (ended) => onSettled?.(ended?.sent ? "sent" : "failed"),
      () => onSettled?.("failed"),
    );
  }, [onSettled]);

  const outboxSend = useCallback(
    (entry: StashEntry, acct: string, fan: FanId, body: SendMessageBody): OutboxSend => ({
      opId: entry.opId, accountId: acct, fanId: String(fan), employeeId, agency: agencyOf(acct), body: JSON.stringify(body),
    }),
    [employeeId, agencyOf],
  );

  const doSend = useCallback(
    async (
      tempId: number, body: SendMessageBody, entry: StashEntry, capturedAccountId: string, capturedFanId: FanId,
      perf: SendPerf, adopted?: Promise<OFMessage | { status: "reconciled" }>, holding?: Promise<OutboxHold | null>,
    ): Promise<SendFailure | null> => {
      setInflight((n) => n + 1);
      const claimedAt = nextAt();
      const key = JSON.stringify([capturedAccountId, String(capturedFanId)]);
      const previous = pendingPosts.get(key) ?? Promise.resolve();
      let release!: () => void;
      const tail = new Promise<void>((resolve) => { release = resolve; });
      pendingPosts.set(key, tail);
      let queueTimer: ReturnType<typeof setTimeout> | undefined;
      const ctx: RelayContext = { accountId: capturedAccountId, employeeId, opId: entry.opId, rid: undefined };
      let hold: OutboxHold | null = null;
      try {
        [hold] = await Promise.all([holding ?? null, previous]);
        if (sendStash.get(tempId) !== entry) {
          void hold?.cancel();
          sendPerfFailed(perf, "cancelled");
          return { reason: "Send cancelled" };
        }
        markSendPosting(perf);
        queueTimer = setTimeout(release, POST_QUEUE_WAIT_MS);
        if (adopted) release();
        const post = () => relay.post<OFMessage | { status: "reconciled" }>(
          `/api/of/v2/chats/${capturedFanId}/messages`,
          body,
          ctx,
        );
        const onQueued = () => { queuedTemps.add(tempId); queueLocal(tempId); clearTimeout(queueTimer); release(); };
        const server = adopted ? await adopted : hold ? await hold.send(JSON.stringify(body), post, onQueued, claimedAt) : await post();
        if (!server) throw new Error("Message send returned no receipt");
        if (!("id" in server)) {
          if (server.status !== "reconciled") throw new Error("Message send returned no receipt");
          dropLocal(tempId);
          settleChatList(qc, capturedAccountId, capturedFanId, tempId, { id: null });
          void qc.invalidateQueries({ queryKey: ["messages", capturedAccountId, capturedFanId] });
        } else {
          reconcileLocal(tempId, server);
          settleChatList(qc, capturedAccountId, capturedFanId, tempId, { id: server.id });
          recordVaultSends(qc, capturedAccountId, capturedFanId, server, body.price ?? 0);
        }
        qc.invalidateQueries({ queryKey: ["msg-attribution", capturedAccountId, capturedFanId] });
        const firstReceipt = !sendStash.delivered(tempId);
        sendStash.sent(tempId);
        if (firstReceipt && body.saved_reply_id != null) {
          void markScriptSent(body.saved_reply_id, capturedAccountId);
        }
        if (firstReceipt) void refreshFanSent(qc, capturedAccountId, capturedFanId);
        sendPerfDone(perf, ctx.rid);
        episodeSendAccepted(entry.input, entry.files.length, capturedAccountId, capturedFanId);
        return null;
      } catch (err) {
        if (isOutboxDeleted(err)) {
          dropLocal(tempId);
          sendStash.discard(tempId);
          sendPerfFailed(perf, "cancelled");
          return { reason: "Send cancelled" };
        }
        const transport = isOutboxNotSent(err) || isOutboxCheckChat(err) ? null : sendTransportOutcome(err);
        const { outcome, status } = classifySendError(err, isGatewayDown(err, { includeBare500: true }));
        let failure: SendFailure;
        let fanvueLacks = false;
        if (err instanceof RelayError) {
          console.warn("[send] failed", { status: err.status, body: err.body, message: err.message });
          const parsed = parseSendFailure(err.body);
          let reason = plainReason(parsed.reason, err.status);
          if (isPlatformLacks(err)) {
            const row = cachedAccountRow(qc, roster(), capturedAccountId);
            const platform = row ? accountPlatform(row) : null;
            fanvueLacks = platform === "fanvue" && namesLack(err);
            reason = namesPlatform(platform) ? detailText(err, platform) ?? reason
              : parsed.reason ?? detailText(err) ?? reason;
          }
          failure = { ...parsed, reason };
        } else {
          console.warn("[send] failed", err);
          failure = { reason: (err as Error)?.message };
        }
        if ((transport && !fanvueLacks) || isOutboxCheckChat(err)) failure = { ...UNCERTAIN };
        sendPerfFailed(perf, outcome, status, { rid: ctx.rid, uncertain: !!failure.uncertain });
        if (transport === "updating") {
          failure.updating = true;
          episodeSendRefused(entry.input, entry.files.length, capturedAccountId, capturedFanId);
        }
        failLocal(tempId, failure);
        settleChatList(qc, capturedAccountId, capturedFanId, tempId, "failed");
        return failure;
      } finally {
        hold?.end();
        clearTimeout(queueTimer);
        release();
        queuedTemps.delete(tempId);
        if (pendingPosts.get(key) === tail) pendingPosts.delete(key);
        setInflight((n) => n - 1);
      }
    },
    [dropLocal, failLocal, queueLocal, reconcileLocal, qc, employeeId, roster],
  );

  const optimisticMessage = useCallback(
    (tempId: number, input: SendInput, media: OFMedia[], uploading: boolean): OFMessage => ({
      id: tempId,
      _tempId: tempId,
      _pending: true,
      _uploading: uploading || undefined,
      text: input.text,
      fromUser: { id: fromUserId ?? -1, name: fromUserName ?? "you" },
      createdAt: new Date().toISOString(),
      media,
      mediaCount: media.length,
      price: input.price ?? 0,
      replyToMessageId: input.replyToMessageId,
      replyToMessage: input.replyToMessage ?? null,
      giphyId: input.giphyId,
    }),
    [fromUserId, fromUserName],
  );

  const adopt = useCallback(
    (row: StoredRow, wait: Promise<OFMessage | { status: "reconciled" }>, capturedAccountId: string, capturedFanId: FanId) => {
      const body = JSON.parse(row.request.body) as SendMessageBody;
      const attached: VaultMedia[] = (body.media_files ?? []).map((m) => (typeof m === "number"
        ? { id: m, type: "photo", files: null }
        : { id: nextPlaceholderId--, type: "photo", files: null, _claim: m as VaultMedia["_claim"] }));
      const input: SendInput = {
        text: body.text, price: body.price, lockedText: body.locked_text, attached, previews: body.previews,
        replyToMessageId: body.reply_to_message_id, taggedUsers: body.tagged_users, giphyId: body.giphy_id,
        savedReplyId: body.saved_reply_id,
      };
      const tempId = nextTempId--;
      const attachAgain = row.status === "uploading" || row.status === "attach-again";
      const entry: StashEntry = { input, opId: row.opId, files: [], ...(attachAgain && { attachAgain: true as const }) };
      sendStash.set(tempId, entry);
      appendLocal({ ...optimisticMessage(tempId, input, attached.map(vaultToOFMedia), false), createdAt: new Date(row.createdAt).toISOString() });
      if (attachAgain) {
        failLocal(tempId, { reason: ATTACH_AGAIN_REASON });
        void wait.catch(() => {});
        return;
      }
      queuedTemps.add(tempId);
      queueLocal(tempId);
      const perf = startSendPerf(capturedAccountId, attached.length > 0 || !!body.giphy_id, true);
      void doSend(tempId, body, entry, capturedAccountId, capturedFanId, perf, wait).then((failure) => {
        if (failure?.uncertain) entry.uncertain = true;
      });
    },
    [appendLocal, failLocal, queueLocal, doSend, optimisticMessage],
  );
  const adoptRef = useRef(adopt);
  useEffect(() => { adoptRef.current = adopt; }, [adopt]);

  useEffect(() => {
    const principal = login ? principalOf(login, employeeId) : null;
    setOutboxPrincipal(principal);
    if (!principal || !accountId) return;
    let live = true;
    void (async () => {
      if (fanId != null) {
        for (const row of await savedOutbox(accountId, String(fanId))) {
          const wait = live ? adoptOutbox<OFMessage | { status: "reconciled" }>(row.opId) : null;
          if (wait) adoptRef.current(row, wait, accountId, fanId);
        }
      }
      await warmOutbox(accountId);
    })().catch(() => {});
    return () => { live = false; };
  }, [login, employeeId, accountId, fanId]);

  const sendAfterUploads = useCallback(
    async (
      tempId: number, entry: StashEntry, done: Array<Promise<VaultMedia[]>>,
      capturedAccountId: string, capturedFanId: FanId, perf: SendPerf, acceptConsent = false,
      onSaved?: (saved: Promise<unknown>) => void,
    ): Promise<SendSettled> => {
      const { input } = entry;
      const waited = entry.files.some((f) => !f.media);
      const ready = [...(input.attached ?? []), ...entry.files.flatMap((f) => f.media ?? [])];
      const holding = holdOutbox(
        outboxSend(entry, capturedAccountId, capturedFanId, buildBody(input, ready, acceptConsent)), { uploading: waited, at: nextAt() },
      ).catch(() => null);
      onSaved?.(holding);
      try {
        const settled = await Promise.allSettled(done);
        if (sendStash.get(tempId) !== entry) {
          void holding.then((hold) => hold?.cancel());
          sendPerfFailed(perf, "cancelled");
          return { sent: false };
        }
        settled.forEach((r, i) => {
          if (r.status === "fulfilled") entry.files[i].media = r.value;
          entry.files[i].cancel = undefined;
        });
        const lost = settled.find((r): r is PromiseRejectedResult => r.status === "rejected");
        if (lost) {
          console.warn("[send] upload failed", lost.reason);
          void holding.then((hold) => hold?.uploadFailed());
          const raw = lost.reason instanceof Error ? lost.reason.message : "";
          const failure: SendFailure = { reason: uploadErrorText(raw) };
          sendPerfFailed(perf, "upload_failed");
          failLocal(tempId, failure);
          settleChatList(qc, capturedAccountId, capturedFanId, tempId, "failed");
          return { sent: false, failure };
        }
        const attached = [...(input.attached ?? []), ...entry.files.flatMap((f) => f.media ?? [])];
        if (waited) {
          dropLocal(tempId);
          appendLocal(optimisticMessage(tempId, input, attached.map(vaultToOFMedia), false));
        }
        const failure = await doSend(tempId, buildBody(input, attached, acceptConsent), entry, capturedAccountId, capturedFanId, perf, undefined, holding);
        if (failure?.uncertain) entry.uncertain = true;
        return failure ? { sent: false, failure } : { sent: true };
      } finally {
        void holding.then((hold) => hold?.end());
      }
    },
    [appendLocal, dropLocal, failLocal, doSend, optimisticMessage, qc, outboxSend],
  );

  const sendNow = useCallback(
    async (
      input: SendOpts, capturedAccountId: string, capturedFanId: FanId, onSaved?: (saved: Promise<unknown>) => void,
    ): Promise<SendOutcome> => {
      const { uploads = [], clickedAt, ...rest } = input;
      const attached = rest.attached ?? [];
      const tempId = nextTempId--;
      const entry: StashEntry = {
        input: rest,
        opId: newOpId(),
        files: uploads.map((u) => ({ file: u.file, previewUrl: u.previewUrl, cancel: u.cancel })),
      };
      const perf = startSendPerf(capturedAccountId, hasMedia(entry), false, tempId, clickedAt);
      sendStash.set(tempId, entry);
      const optimisticMedia: OFMedia[] = [
        ...attached,
        ...uploads.map((u) => placeholderMedia(u.file, u.previewUrl)),
      ].map(vaultToOFMedia);
      appendLocal(optimisticMessage(tempId, rest, optimisticMedia, uploads.length > 0));
      patchChatListAfterSend(qc, capturedAccountId, capturedFanId, {
        // Raw account id, not Number(): a Fansly snowflake is past 2^53 and the yellow unanswered dot would return.
        fromUserId: fromUserId ?? capturedAccountId,
        fromUserName: fromUserName ?? "you",
        text: input.text,
        mediaCount: optimisticMedia.length,
        price: input.price ?? 0,
        tempId,
      });
      const sending = trackScriptSend(capturedAccountId, capturedFanId, rest.script, () =>
        sendAfterUploads(tempId, entry, uploads.map((u) => u.done), capturedAccountId, capturedFanId, perf, false, onSaved));
      if (uploads.length > 0) return { tempId, failure: null, settled: sending };
      const ended = await sending;
      return { tempId, failure: ended.sent ? null : ended.failure ?? null, settled: sending };
    },
    [fromUserId, fromUserName, appendLocal, sendAfterUploads, optimisticMessage, qc],
  );

  const scheduleOp = useRef<RetainedOps | null>(null);
  const schedule = useCallback(
    async (input: SendOpts, scheduledAt: string, accountId: string, fanId: FanId): Promise<void> => {
      if (input.uploads?.length) throw new Error("Wait for the upload to finish before scheduling");
      const fireAt = new Date(scheduledAt).getTime();
      const delay = fireAt - Date.now();
      const localPath = "/api/of/v2/scheduled-sends";
      const path = delay > 0 && delay <= EXECUTOR_MAX_MINUTES * 60_000
        ? localPath : `/api/of/v2/chats/${fanId}/messages/scheduled`;
      const body = {
        text: input.text,
        locked_text: input.lockedText ?? false,
        price: input.price ?? 0,
        media_files: (input.attached ?? []).map((m) => m._claim ?? m.id),
      };
      const previews = body.price > 0 ? input.previews ?? [] : [];
      const taggedUsers = input.taggedUsers ?? [];
      const key = sendKey(accountId, fanId, scheduledAt, body, previews, taggedUsers, input.giphyId);
      await withRetainedOp(scheduleOp, key, async (opId, retainedPath) => {
        const local = retainedPath === localPath;
        const scheduledBody = local ? {
          ...body, fan_id: fanId, run_at: scheduledAt, previews, tagged_users: taggedUsers, giphy_id: input.giphyId,
        } : {
          ...body, scheduled_date: scheduledAt,
          ...(previews.length ? { previews } : {}),
          ...(taggedUsers.length ? { tagged_users: taggedUsers } : {}),
          ...(input.giphyId ? { giphy_id: input.giphyId } : {}),
        };
        const outcome = await trackScriptSend(accountId, fanId, input.script, async () => {
          try {
            await relay.post(retainedPath, scheduledBody, { accountId, employeeId, opId });
            episodeSendAccepted(input, 0, accountId, fanId);
            return { sent: true } as const;
          } catch (err) {
            console.warn(local ? "[schedule] near-term enqueue failed" : "[schedule] failed", err);
            if (sendTransportOutcome(err) === "updating") episodeSendRefused(input, 0, accountId, fanId);
            const failure = err instanceof RelayError ? parseSendFailure(err.body) : UNCERTAIN;
            return { sent: false, error: err, failure: sendTransportOutcome(err) ? UNCERTAIN : failure } as const;
          }
        });
        if (!outcome.sent) throw outcome.error;
        if (local) qc.invalidateQueries({ queryKey: scheduledSendsKey(accountId, fanId) });
      }, path);
    },
    [qc, employeeId],
  );

  const send = useCallback(
    async (input: SendOpts, onSaved?: (saved: Promise<unknown>) => void): Promise<SendOutcome | undefined> => {
      onStart?.();
      if (!accountId || fanId == null) {
        console.warn("[send] missing accountId or fanId — refusing to send");
        onSettled?.("failed");
        return;
      }
      if (input.scheduledAt) {
        try {
          await schedule(input, input.scheduledAt, accountId, fanId);
        } catch (err) {
          onSettled?.("failed");
          throw err;
        }
        onSettled?.("scheduled");
        return;
      }
      const sending = sendNow(input, accountId, fanId, onSaved);
      report(sending.then((outcome) => outcome.settled));
      return sending;
    },
    [accountId, fanId, sendNow, schedule, onStart, onSettled, report],
  );

  const retry = useCallback(
    async (tempId: number, opts?: RetryOpts): Promise<SendSettled> => {
      onStart?.();
      const entry = sendStash.get(tempId);
      if (!accountId || fanId == null || !entry) {
        onSettled?.("failed");
        return { sent: false };
      }
      if (entry.uncertain) {
        onSettled?.("failed");
        return { sent: false, failure: UNCERTAIN };
      }
      if (entry.attachAgain) {
        const failure: SendFailure = { reason: ATTACH_AGAIN_REASON };
        failLocal(tempId, failure);
        onSettled?.("failed");
        return { sent: false, failure };
      }
      const { input } = entry;
      const failure = scriptSendBlock(accountId, fanId, input.script);
      if (failure) {
        if (failure.uncertain) failLocal(tempId, failure);
        onSettled?.("failed");
        return { sent: false, failure };
      }
      const perf = startSendPerf(accountId, hasMedia(entry), true, tempId);
      const done = entry.files.map((f) => {
        if (f.media) return Promise.resolve(f.media);
        const ctl = new AbortController();
        f.cancel = () => ctl.abort();
        return uploadToVault(accountId, f.file, f.previewUrl, ctl.signal);
      });
      const media = [
        ...(entry.input.attached ?? []),
        ...entry.files.flatMap((f) => f.media ?? [placeholderMedia(f.file, f.previewUrl)]),
      ].map(vaultToOFMedia);
      dropLocal(tempId);
      appendLocal(optimisticMessage(tempId, input, media, entry.files.some((f) => !f.media)));
      const sending = trackScriptSend(accountId, fanId, input.script, () =>
        sendAfterUploads(tempId, entry, done, accountId, fanId, perf, opts?.acceptConsent));
      report(sending);
      return await sending;
    },
    [accountId, fanId, appendLocal, dropLocal, failLocal, optimisticMessage, sendAfterUploads, onStart, onSettled, report],
  );

  const cancelOptimistic = useCallback(
    (tempId: number) => {
      const entry = sendStash.get(tempId);
      const drop = () => { dropLocal(tempId); sendStash.discard(tempId); };
      if (!entry || !queuedTemps.has(tempId)) {
        if (entry) void discardQueued(entry.opId).catch(() => {});
        drop();
        return;
      }
      void discardQueued(entry.opId).then((deleted) => { if (deleted) drop(); }, () => {});
    },
    [dropLocal],
  );

  return { send, retry, cancelOptimistic, inflight };
}

function recordVaultSends(
  qc: ReturnType<typeof useQueryClient>,
  accountId: string,
  fanId: FanId,
  server: OFMessage,
  priceDollars: number,
): void {
  // Ids from OF's reply, not the body: a fresh claim has no id until OF assigns one, and an upload may collapse onto an existing item.
  const mediaIds = (server.media ?? [])
    .map((m) => (typeof m.id === "number" ? m.id : Number(m.id)))
    .filter((n) => Number.isFinite(n) && n > 0);
  if (mediaIds.length === 0) return;
  const msgId = typeof server.id === "number" ? server.id : Number(server.id);
  relay
    .post("/admin/vault/sends", {
      account_id: accountId,
      fan_id: fanId,
      media_ids: mediaIds,
      message_id: Number.isFinite(msgId) && msgId > 0 ? msgId : null,
      price_cents: Math.max(0, Math.round((priceDollars || 0) * 100)),
    }, { cellAccountId: accountId })
    .then(() => {
      qc.invalidateQueries({ queryKey: ["vault-history", accountId, fanId] });
    })
    .catch((err) => console.warn("[vault-sends] record failed", err));
}

export function patchChatListAfterSend(
  qc: ReturnType<typeof useQueryClient>,
  accountId: string,
  fanId: FanId,
  msg: SentMessage,
): void {
  const nowIso = new Date(relayNow()).toISOString();
  patchChatCaches(qc, accountId, (data, { key }) => bumpAfterSend(key, data, accountId, fanId, msg, nowIso));
}

function settleChatList(
  qc: ReturnType<typeof useQueryClient>, accountId: string, fanId: FanId, tempId: number,
  outcome: Parameters<typeof settleSentRow>[4],
): void {
  patchChatCaches(qc, accountId, (data) => settleSentRow(data, accountId, fanId, tempId, outcome));
}
