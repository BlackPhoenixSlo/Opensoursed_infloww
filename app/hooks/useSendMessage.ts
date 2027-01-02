"use client";


import { useCallback, useRef, useSyncExternalStore } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { isGatewayDown, relay, RelayError, sendTransportOutcome, type OFMedia, type OFMessage, type RelayContext, type SendMessageBody, type VaultMedia } from "@/lib/relay";
import { exactIds, type FanId } from "@/lib/fanId";
import { relayNow } from "@/lib/ageClock";
import { cellMode } from "@/lib/cellFlag";
import { cellIsDown, cellQuietLeftMs, cellQuietWait, currentCellMap, noteAccountRead } from "@/lib/cellMap";
import { CELL_QUIET_MS } from "@/lib/cellUpdating";
import { chatDraftKey, readChatDraft } from "@/lib/chatDrafts";
import { registerIdentityReset } from "@/lib/identityReset";
import { perfPrincipal } from "@/lib/perfIdentity";
import { bumpAfterSend, patchChatCaches, setQueuedRow, settleSentRow, type SentMessage } from "@/lib/chatsCache";
import { parseSendFailure, plainReason, UNCERTAIN, type SendFailure } from "@/lib/sendFailure";
import { detailText, isPlatformLacks, namesLack, namesPlatform, refusesMedia } from "@/lib/refusalDetail";
import { accountPlatform, type AccountPlatform } from "@/lib/platformTable";
import { cachedAccountRow, useRosterRef } from "@/hooks/useAccountRow";
import { useEmployee } from "@/contexts/EmployeeContext";
import { uploadErrorText, uploadToVault, type PendingUpload } from "@/hooks/useComposerUploads";
import { echoSettled, setMsgQueued } from "@/lib/threadCache";
import { revokeOnceReplaced, shownPreviews } from "@/lib/shownPreviews";
import { sendStash, type RetryOpts, type ScriptSendStep, type SendInput, type StashEntry } from "@/lib/sendStash";
import { newOpId, sendKey, withRetainedOp, type RetainedOps } from "@/lib/opId";
import {
  classifySendError, markMediaWait, markSendAnswered, markSendPosting, markSendQueued, markSendQueueOn, sendPerfDone, sendPerfFailed, startSendPerf, type SendPerf,
} from "@/lib/sendPerf";

import { markScriptSent, refreshFanSent } from "@/lib/savedRepliesKeys";
import { episodeSendAccepted, episodeSendRefused } from "./useUpdateEpisode";
import { EXECUTOR_MAX_MINUTES } from "@/lib/sendLimits";
import { msgAttributionKey } from "./useChatAttribution";
import { useChatMessages } from "./useChatMessages";
import { scheduledSendsKey } from "./useServerScheduledSends";
import { afterPaint } from "./useVisibleWait";

export { EXECUTOR_MAX_MINUTES };

export type SendSettled = { sent: true } | { sent: false; failure?: SendFailure };

export type SendStatus = "sent" | "scheduled" | "failed" | "uncertain";

export interface SendOutcome {
  tempId: number;
  failure: SendFailure | null;
  settled: Promise<SendSettled>;
}

// Shared by every hook instance: two can write one Fan's cache, and per-instance counters would reuse an id and overwrite a message. Negative never collides with OF.
let nextTempId = -1;

let nextPlaceholderId = -1_000_000_000;
const PREV_WAIT_MS = 3_000;
interface ChatPost { opId: string; afterOp?: string; ready: Promise<void>; quietWait?: Promise<void>; dispatched: Promise<void>; done: Promise<void> }
const chatPosts = new Map<string, ChatPost[]>();
const chatPostListeners = new Set<() => void>();

function chatPostKey(accountId: string, fanId: FanId): string {
  return JSON.stringify([accountId, String(fanId)]);
}

function subscribeChatPosts(listener: () => void): () => void {
  chatPostListeners.add(listener);
  return () => { chatPostListeners.delete(listener); };
}

function notifyChatPosts(): void {
  chatPostListeners.forEach((listener) => listener());
}

export function useSendInflight(accountId: string | null | undefined, fanId: FanId | null | undefined): number {
  const key = accountId && fanId != null ? chatPostKey(accountId, fanId) : null;
  return useSyncExternalStore(
    subscribeChatPosts,
    () => (key ? chatPosts.get(key)?.length ?? 0 : 0),
    () => 0,
  );
}
const orderedAccounts = new Map<string, boolean>();
let identityGen = 0;
registerIdentityReset(() => { identityGen++; });

export function learnSendOrder(accountId: string, ordered: boolean | undefined): void {
  if (ordered !== undefined) orderedAccounts.set(accountId, ordered);
}

function afterOpFor(line: ChatPost[], mine: ChatPost): string | undefined {
  for (let i = line.indexOf(mine) - 1; i >= 0; i--) {
    let p: ChatPost | undefined = line[i];
    for (let n = 0; p && p.afterOp !== mine.opId && n < line.length; n++) p = line.find((q) => q.opId === p!.afterOp);
    if (!p) return line[i].opId;
  }
  return undefined;
}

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

const isDefiniteLack = (err: unknown, platform: AccountPlatform | null): boolean =>
  refusesMedia(err) || (platform === "fanvue" && namesLack(err));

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
  const { appendLocal, reconcileLocal, failLocal, dropLocal } = hookHandle;
  const qc = useQueryClient();
  const { current: currentEmployee } = useEmployee();
  const employeeId = currentEmployee?.id ?? null;

  const roster = useRosterRef();

  const report = useCallback((ending: Promise<SendSettled | undefined>) => {
    void ending.then(
      (ended) => onSettled?.(ended?.sent ? "sent" : ended?.failure?.uncertain ? "uncertain" : "failed"),
      () => onSettled?.("failed"),
    );
  }, [onSettled]);

  const doSend = useCallback(
    async (
      tempId: number, body: SendMessageBody, entry: StashEntry, capturedAccountId: string, capturedFanId: FanId,
      perf: SendPerf, initiallyQueued = false,
    ): Promise<SendFailure | null> => {
      const key = chatPostKey(capturedAccountId, capturedFanId);
      const line = chatPosts.get(key) ?? [];
      chatPosts.set(key, line);
      const previous = line.at(-1);
      let markReady!: () => void;
      let dispatch!: () => void;
      let finish!: () => void;
      const ready = new Promise<void>((resolve) => { markReady = resolve; });
      const dispatched = new Promise<void>((resolve) => { dispatch = resolve; });
      const done = new Promise<void>((resolve) => { finish = resolve; });
      const mine: ChatPost = { opId: entry.opId, ready, dispatched, done };
      line.push(mine);
      notifyChatPosts();
      let capTimer: ReturnType<typeof setTimeout> | undefined;
      let late = false;
      let queued = initiallyQueued;
      let stashedKey: string | null = null;
      let pagehideOn = false;
      const platform = cellMode() ? (() => {
        const row = cachedAccountRow(qc, roster(), capturedAccountId);
        return row ? accountPlatform(row) : null;
      })() : null;
      const plainTextOnly = !!entry.input.text.trim()
        && !(entry.input.price && entry.input.price > 0)
        && !entry.input.lockedText
        && !hasMedia(entry);
      const saveUnsent = (e: PageTransitionEvent) => {
        if (e.persisted || !plainTextOnly || sendStash.get(tempId) !== entry) return;
        if (readChatDraft(capturedAccountId, capturedFanId)) return;
        const who = perfPrincipal();
        if (!who) return;
        const k = chatDraftKey(capturedAccountId, capturedFanId);
        try {
          if (window.sessionStorage.getItem(k)) return;
          window.sessionStorage.setItem(k, JSON.stringify({ who, at: Date.now(), text: entry.input.text }));
          stashedKey = k;
        } catch { }
      };
      const setPagehide = (on: boolean) => {
        if (pagehideOn === on || typeof window === "undefined") return;
        pagehideOn = on;
        if (on) window.addEventListener("pagehide", saveUnsent);
        else window.removeEventListener("pagehide", saveUnsent);
      };
      const setQueued = (on: boolean) => {
        if (queued === on) return;
        queued = on;
        qc.setQueryData<OFMessage[]>(["messages", capturedAccountId, capturedFanId], (prev) =>
          prev ? setMsgQueued(prev, tempId, on) : prev);
        setChatQueued(qc, capturedAccountId, capturedFanId, tempId, on);
      };
      const quietDeadline = Date.now() + CELL_QUIET_MS;
      const waitQuiet = async () => {
        if (!cellMode()) return;
        const waiting = cellQuietLeftMs(capturedAccountId, platform) > 0;
        if (waiting) setQueued(true);
        setPagehide(true);
        await cellQuietWait(capturedAccountId, platform, quietDeadline);
      };
      const ctx: RelayContext = {
        accountId: capturedAccountId, employeeId, opId: entry.opId, ordered: undefined, rid: undefined, up: perf.opId ? [perf.opId] : undefined,
      };
      try {
        markSendQueued(perf);
        if (cellMode()) await waitQuiet();
        markReady();
        if (previous) {
          await previous.ready;
          const armCap = () => new Promise<void>((resolve) => {
            capTimer = setTimeout(() => { late = true; resolve(); }, PREV_WAIT_MS);
          });
          let capped = armCap();
          await Promise.race([previous.dispatched, capped]);
          if (previous.quietWait) {
            clearTimeout(capTimer);
            late = false;
            await previous.quietWait;
            capped = armCap();
            await Promise.race([previous.dispatched, capped]);
          }
          const ordered = orderedAccounts.get(capturedAccountId) === true;
          markSendQueueOn(perf, ordered ? "post" : "answer");
          if (!ordered) await Promise.race([previous.done, capped]);
          clearTimeout(capTimer);
        }
        if (cellMode() && cellQuietLeftMs(capturedAccountId, platform) > 0) {
          const secondWait = waitQuiet();
          mine.quietWait = secondWait;
          try { await secondWait; } finally { mine.quietWait = undefined; }
        }
        setPagehide(false);
        if (stashedKey) {
          try { window.sessionStorage.removeItem(stashedKey); } catch { }
          stashedKey = null;
        }
        if (sendStash.get(tempId) !== entry) {
          sendPerfFailed(perf, "cancelled");
          return { reason: "Send cancelled" };
        }
        setQueued(false);
        ctx.afterOp = mine.afterOp = late ? undefined : afterOpFor(line, mine);
        markSendPosting(perf);
        const posting = relay.post<OFMessage | { status: "reconciled" }>(
          `/api/of/v2/chats/${capturedFanId}/messages`,
          body,
          ctx,
        );
        dispatch();
        const server = await posting;
        markSendAnswered(perf);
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
        qc.invalidateQueries({ queryKey: msgAttributionKey(capturedAccountId, capturedFanId) });
        const firstReceipt = !sendStash.delivered(tempId);
        const kept = shownPreviews(qc, tempId);
        sendStash.sent(tempId, new Set(kept.keys()));
        revokeOnceReplaced(qc, kept);
        if (firstReceipt && body.saved_reply_id != null) {
          void markScriptSent(body.saved_reply_id, capturedAccountId);
          void refreshFanSent(qc, capturedAccountId, capturedFanId);
        }
        sendPerfDone(perf, ctx.rid);
        episodeSendAccepted(entry.input, entry.files.length, capturedAccountId, capturedFanId);
        return null;
      } catch (err) {
        markSendAnswered(perf);
        const transport = sendTransportOutcome(err);
        const { outcome, status } = classifySendError(err, isGatewayDown(err, { includeBare500: true }));
        let failure: SendFailure;
        let definiteLack = false;
        if (err instanceof RelayError) {
          console.warn("[send] failed", { status: err.status, body: err.body, message: err.message });
          const parsed = parseSendFailure(err.body);
          let reason = plainReason(parsed.reason, err.status);
          if (isPlatformLacks(err)) {
            const row = cachedAccountRow(qc, roster(), capturedAccountId);
            const platform = row ? accountPlatform(row) : null;
            definiteLack = isDefiniteLack(err, platform);
            reason = namesPlatform(platform) ? detailText(err, platform) ?? reason
              : parsed.reason ?? detailText(err) ?? reason;
          }
          failure = { ...parsed, reason };
        } else {
          console.warn("[send] failed", err);
          failure = { reason: (err as Error)?.message };
        }
        if (transport && !definiteLack) failure = { ...UNCERTAIN };
        if (cellMode() && cellIsDown(err)) noteAccountRead(capturedAccountId, err, false, platform);
        sendPerfFailed(perf, outcome, status, { rid: ctx.rid, uncertain: !!failure.uncertain });
        if (transport === "updating") {
          failure.updating = true;
          episodeSendRefused(entry.input, entry.files.length, capturedAccountId, capturedFanId);
        }
        const echoed = failure.uncertain
          && echoSettled(qc.getQueryData<OFMessage[]>(["messages", capturedAccountId, capturedFanId]), tempId);
        failLocal(tempId, failure);
        settleChatList(qc, capturedAccountId, capturedFanId, tempId, echoed ? { id: null } : failure.uncertain ? "uncertain" : "failed");
        return failure;
      } finally {
        setPagehide(false);
        clearTimeout(capTimer);
        learnSendOrder(capturedAccountId, ctx.ordered);
        markReady();
        dispatch();
        finish();
        const idx = line.indexOf(mine);
        if (idx >= 0) line.splice(idx, 1);
        if (line.length === 0 && chatPosts.get(key) === line) chatPosts.delete(key);
        notifyChatPosts();
      }
    },
    [dropLocal, failLocal, reconcileLocal, qc, employeeId, roster],
  );

  const optimisticMessage = useCallback(
    (tempId: number, input: SendInput, media: OFMedia[], uploading: boolean, queued = false): OFMessage => ({
      id: tempId,
      _tempId: tempId,
      _pending: true,
      _queued: queued || undefined,
      _uploading: uploading || undefined,
      text: input.text,
      fromUser: { id: fromUserId ?? -1, name: fromUserName ?? "you" },
      createdAt: new Date(relayNow()).toISOString(),
      media,
      mediaCount: media.length,
      price: input.price ?? 0,
      replyToMessageId: input.replyToMessageId,
      replyToMessage: input.replyToMessage ?? null,
      giphyId: input.giphyId,
    }),
    [fromUserId, fromUserName],
  );

  const sendAfterUploads = useCallback(
    async (
      tempId: number, entry: StashEntry, done: Array<Promise<VaultMedia[]>>,
      capturedAccountId: string, capturedFanId: FanId, perf: SendPerf, acceptConsent = false, initiallyQueued = false,
    ): Promise<SendSettled> => {
      const { input } = entry;
      const waited = entry.files.some((f) => !f.media);
      if (waited) markMediaWait(perf, false);
      const settled = await Promise.allSettled(done);
      if (waited) markMediaWait(perf, true);
      if (sendStash.get(tempId) !== entry) {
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
        appendLocal(optimisticMessage(tempId, input, attached.map(vaultToOFMedia), false, initiallyQueued));
      }
      const failure = await doSend(tempId, buildBody(input, attached, acceptConsent), entry, capturedAccountId, capturedFanId, perf, initiallyQueued);
      if (failure?.uncertain) entry.uncertain = true;
      return failure ? { sent: false, failure } : { sent: true };
    },
    [appendLocal, dropLocal, failLocal, doSend, optimisticMessage, qc],
  );

  const sendNow = useCallback(
    async (
      input: SendOpts, capturedAccountId: string, capturedFanId: FanId,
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
      const platform = cellMode() ? (() => {
        const row = cachedAccountRow(qc, roster(), capturedAccountId);
        return row ? accountPlatform(row) : null;
      })() : null;
      const queued = cellMode() && cellQuietLeftMs(capturedAccountId, platform) > 0;
      appendLocal(optimisticMessage(tempId, rest, optimisticMedia, uploads.length > 0, queued));
      patchChatListAfterPaint(qc, capturedAccountId, capturedFanId, {
        // Raw account id, not Number(): a Fansly snowflake is past 2^53 and the yellow unanswered dot would return.
        fromUserId: fromUserId ?? capturedAccountId,
        fromUserName: fromUserName ?? "you",
        text: input.text,
        mediaCount: optimisticMedia.length,
        price: input.price ?? 0,
        tempId,
        ...(queued ? { queued: true } : {}),
      });
      const sending = trackScriptSend(capturedAccountId, capturedFanId, rest.script, () =>
        sendAfterUploads(tempId, entry, uploads.map((u) => u.done), capturedAccountId, capturedFanId, perf, false, queued));
      if (uploads.length > 0) return { tempId, failure: null, settled: sending };
      const ended = await sending;
      return { tempId, failure: ended.sent ? null : ended.failure ?? null, settled: sending };
    },
    [fromUserId, fromUserName, appendLocal, sendAfterUploads, optimisticMessage, qc, roster],
  );

  const scheduleOp = useRef<RetainedOps | null>(null);
  const schedule = useCallback(
    async (input: SendOpts, scheduledAt: string, accountId: string, fanId: FanId): Promise<SendSettled & { error?: unknown }> => {
      if (input.uploads?.length) throw new Error("Wait for the upload to finish before scheduling");
      const platform = cellMode() ? (() => {
        const row = cachedAccountRow(qc, roster(), accountId);
        return row ? accountPlatform(row) : null;
      })() : null;
      const fireAt = new Date(scheduledAt).getTime();
      const localPath = "/api/of/v2/scheduled-sends";
      return trackScriptSend(accountId, fanId, input.script, async () => {
        let waited = false;
        if (cellMode()) {
          const gen = identityGen;
          const actor = currentCellMap()?.actor ?? null;
          waited = cellQuietLeftMs(accountId, platform) > 0;
          await cellQuietWait(accountId, platform);
          const nextActor = currentCellMap()?.actor ?? null;
          if (gen !== identityGen || (actor !== null && nextActor !== actor)) {
            return { sent: false, error: new Error("Send cancelled") } as const;
          }
        }
        const delay = fireAt - Date.now();
        if (waited && delay <= 0) {
          return { sent: false, error: new Error("Scheduled time has already passed") } as const;
        }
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
        let isLocal = false;
        try {
          await withRetainedOp(scheduleOp, key, async (opId, retainedPath) => {
            isLocal = retainedPath === localPath;
            const scheduledBody = isLocal ? {
              ...body, fan_id: fanId, run_at: scheduledAt, previews, tagged_users: taggedUsers, giphy_id: input.giphyId,
            } : {
              ...body, scheduled_date: scheduledAt,
              ...(previews.length ? { previews } : {}),
              ...(taggedUsers.length ? { tagged_users: taggedUsers } : {}),
              ...(input.giphyId ? { giphy_id: input.giphyId } : {}),
            };
            await relay.post(retainedPath, scheduledBody, { accountId, employeeId, opId });
            episodeSendAccepted(input, 0, accountId, fanId);
          }, path);
        } catch (err) {
          console.warn(isLocal ? "[schedule] near-term enqueue failed" : "[schedule] failed", err);
          if (cellMode() && cellIsDown(err)) noteAccountRead(accountId, err, false, platform);
          if (sendTransportOutcome(err) === "updating") episodeSendRefused(input, 0, accountId, fanId);
          const failure = err instanceof RelayError ? parseSendFailure(err.body) : UNCERTAIN;
          const row = cachedAccountRow(qc, roster(), accountId);
          const unsure = sendTransportOutcome(err) && !isDefiniteLack(err, row ? accountPlatform(row) : null);
          return { sent: false, error: err, failure: unsure ? UNCERTAIN : failure } as const;
        }
        if (isLocal) qc.invalidateQueries({ queryKey: scheduledSendsKey(accountId, fanId) });
        return { sent: true } as const;
      });
    },
    [qc, employeeId, roster],
  );

  const send = useCallback(
    async (input: SendOpts): Promise<SendOutcome | undefined> => {
      onStart?.();
      if (!accountId || fanId == null) {
        console.warn("[send] missing accountId or fanId — refusing to send");
        onSettled?.("failed");
        return;
      }
      if (input.scheduledAt) {
        const outcome = await schedule(input, input.scheduledAt, accountId, fanId)
          .catch((error: unknown): SendSettled & { error?: unknown } => ({ sent: false, error }));
        if (!outcome.sent) {
          onSettled?.(outcome.failure?.uncertain ? "uncertain" : "failed");
          throw outcome.error;
        }
        onSettled?.("scheduled");
        return;
      }
      const sending = sendNow(input, accountId, fanId);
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
        onSettled?.("uncertain");
        return { sent: false, failure: UNCERTAIN };
      }
      const { input } = entry;
      const failure = scriptSendBlock(accountId, fanId, input.script);
      if (failure) {
        if (failure.uncertain) failLocal(tempId, failure);
        onSettled?.(failure.uncertain ? "uncertain" : "failed");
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
      const platform = cellMode() ? (() => {
        const row = cachedAccountRow(qc, roster(), accountId);
        return row ? accountPlatform(row) : null;
      })() : null;
      const queued = cellMode() && cellQuietLeftMs(accountId, platform) > 0;
      dropLocal(tempId);
      appendLocal(optimisticMessage(tempId, input, media, entry.files.some((f) => !f.media), queued));
      const sending = trackScriptSend(accountId, fanId, input.script, () =>
        sendAfterUploads(tempId, entry, done, accountId, fanId, perf, opts?.acceptConsent, queued));
      report(sending);
      return await sending;
    },
    [accountId, fanId, appendLocal, dropLocal, failLocal, optimisticMessage, sendAfterUploads, onStart, onSettled, report, qc, roster],
  );

  const cancelOptimistic = useCallback(
    (tempId: number) => {
      dropLocal(tempId);
      sendStash.discard(tempId);
    },
    [dropLocal],
  );

  return { send, retry, cancelOptimistic };
}

function recordVaultSends(
  qc: ReturnType<typeof useQueryClient>,
  accountId: string,
  fanId: FanId,
  server: OFMessage,
  priceDollars: number,
): void {
  // Ids from OF's reply, not the body: a fresh claim has no id until OF assigns one, and an upload may collapse onto an existing item.
  const mediaIds = exactIds((server.media ?? []).map((m) => m.id));
  if (mediaIds.length === 0) return;
  relay
    .post("/admin/vault/sends", {
      account_id: accountId,
      fan_id: fanId,
      media_ids: mediaIds,
      message_id: exactIds([server.id])[0] ?? null,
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

const pendingListPatch = new Map<number, () => void>();

// The chat list's raw QueryCache listeners re-render FanList, FanTabs, FanDrawer and the money rail synchronously
// inside the Enter keydown; run them after the bubble paints. settleChatList flushes first so the order holds.
function patchChatListAfterPaint(qc: ReturnType<typeof useQueryClient>, accountId: string, fanId: FanId, msg: SentMessage & { tempId: number }): void {
  const run = () => {
    pendingListPatch.delete(msg.tempId);
    patchChatListAfterSend(qc, accountId, fanId, msg);
  };
  const cancel = afterPaint(run);
  pendingListPatch.set(msg.tempId, () => { cancel(); run(); });
}

function setChatQueued(
  qc: ReturnType<typeof useQueryClient>, accountId: string, fanId: FanId, tempId: number, queued: boolean,
): void {
  pendingListPatch.get(tempId)?.();
  patchChatCaches(qc, accountId, (data) => setQueuedRow(data, accountId, fanId, tempId, queued));
}

function settleChatList(
  qc: ReturnType<typeof useQueryClient>, accountId: string, fanId: FanId, tempId: number,
  outcome: Parameters<typeof settleSentRow>[4],
): void {
  pendingListPatch.get(tempId)?.();
  patchChatCaches(qc, accountId, (data) => settleSentRow(data, accountId, fanId, tempId, outcome));
}
