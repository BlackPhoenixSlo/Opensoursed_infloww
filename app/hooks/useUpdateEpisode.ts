"use client";

import { useEffect, useLayoutEffect, useRef } from "react";

import { chatDraftKey, readChatDraft } from "@/lib/chatDrafts";
import type { FanId } from "@/lib/fanId";
import { registerIdentityReset } from "@/lib/identityReset";
import { perfBeforeUnload, perfFgNow, perfIngestOff, perfLog, perfOpId } from "@/lib/perfLog";
import { useRelayUpdating } from "@/lib/relayUpdating";
import type { SendInput } from "@/lib/sendStash";
import {
  type BlockReason, carryOf, episodeInit, episodeReduce, type EpisodeAction, nextSettleIn, type Sendable, type Snap, snapOf,
} from "@/lib/updateEpisode";

import { readScriptCursorFor } from "./useScriptCursor";

export const EPISODE_CHATS_MAX = 200;
const chats = new Map<string, [string, FanId]>();
registerIdentityReset(() => chats.clear());
const chatOf = (accountId: string | null, fanId: FanId | null): string => {
  if (!accountId || fanId == null) return "";
  const key = chatDraftKey(accountId, fanId);
  chats.delete(key);
  chats.set(key, [accountId, fanId]);
  if (chats.size > EPISODE_CHATS_MAX) chats.delete(chats.keys().next().value as string);
  return key;
};
export const episodeChatCount = (): number => chats.size;
const saved = (chat: string): Snap => {
  const [accountId, fanId] = chats.get(chat) ?? [null, null];
  return snapOf({ text: readChatDraft(accountId, fanId) }, chat, readScriptCursorFor(accountId, fanId));
};
const EMPTY = saved("");
let state = episodeInit();
let snapNow: () => Snap = () => EMPTY;
let timer: ReturnType<typeof setTimeout> | null = null;

function dispatch(a: EpisodeAction): void {
  try {
    if (perfIngestOff()) return;
    state = episodeReduce(state, a, { fg: perfFgNow(), snap: snapNow(), saved });
    for (const r of state.out) perfLog(perfOpId(r.kind), r.kind, "done", r.meta);
    if (timer != null) clearTimeout(timer);
    const ms = nextSettleIn(state, perfFgNow());
    timer = ms == null ? null : setTimeout(() => dispatch({ type: "settle" }), ms);
  } catch (err) {
    console.warn("[perf] update episode", err);
  }
}

const sendable = (input: SendInput, files: number): Sendable => ({
  text: input.text, price: input.price, lockedText: input.lockedText, ids: (input.attached ?? []).map((m) => m.id),
  previews: input.previews, uploads: files, script: input.script,
});

export function episodeSendRefused(input: SendInput, files: number, accountId: string, fanId: FanId): void {
  dispatch({
    type: "refused", what: input.script ? "step" : "send", reason: "updating", accountId, chat: chatOf(accountId, fanId),
    held: carryOf(sendable(input, files)),
  });
}

export function episodeSendAccepted(input: SendInput, files: number, accountId: string, fanId: FanId): void {
  dispatch({ type: "accepted", chat: chatOf(accountId, fanId), sent: carryOf(sendable(input, files)) });
}

export function episodeStepRefused(accountId: string, fanId: FanId): void {
  dispatch({ type: "refused", what: "step", reason: "updating", accountId, chat: chatOf(accountId, fanId) });
}

export function episodeStepAccepted(accountId: string, fanId: FanId): void {
  dispatch({ type: "accepted", chat: chatOf(accountId, fanId) });
}

export function episodeComposerRefused(reason: BlockReason, accountId: string | null, fanId: FanId): void {
  dispatch({ type: "refused", what: "send", reason, accountId, chat: chatOf(accountId, fanId) });
}

export function episodeFlush(): void {
  dispatch({ type: "flush" });
}

export function useUpdateEpisode(accountId: string | null, fanId: FanId, live: () => Sendable): void {
  const updating = useRelayUpdating();
  const latest = useRef({ live, accountId, fanId });
  useLayoutEffect(() => {
    latest.current = { live, accountId, fanId };
  });
  useEffect(() => {
    const read = () => {
      const l = latest.current;
      return snapOf(l.live(), chatOf(l.accountId, l.fanId), readScriptCursorFor(l.accountId, l.fanId));
    };
    snapNow = read;
    const off = perfBeforeUnload(episodeFlush);
    return () => {
      off();
      if (snapNow === read) snapNow = () => EMPTY;
    };
  }, []);
  useEffect(() => {
    dispatch({ type: "updating", on: updating, accountId });
  }, [updating, accountId]);
}
