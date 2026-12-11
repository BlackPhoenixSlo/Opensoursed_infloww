"use client";


import { useCallback, useEffect, useState, useSyncExternalStore, type Dispatch, type SetStateAction } from "react";

import type { FanId } from "@/lib/fanId";
import { registerIdentityReset } from "@/lib/identityReset";

const drafts = new Map<string, string>();
const riches = new Map<string, ChatRich>();
const listeners = new Map<string, Set<() => void>>();

export const chatDraftKey = (accountId: string, fanId: FanId) => `mp:draft:${accountId}:${fanId}`;

const keyFor = (accountId: string | null, fanId: FanId | null) =>
  accountId && fanId != null ? chatDraftKey(accountId, fanId) : null;

export function readChatDraft(accountId: string | null, fanId: FanId | null): string {
  const key = keyFor(accountId, fanId);
  return key ? drafts.get(key) ?? "" : "";
}

export function writeChatDraft(accountId: string, fanId: FanId, text: string): void {
  const key = chatDraftKey(accountId, fanId);
  const next = text.trim() ? text : "";
  if ((drafts.get(key) ?? "") === next) return;
  if (next) drafts.set(key, next);
  else drafts.delete(key);
  listeners.get(key)?.forEach((fn) => fn());
}

export function subscribeChatDraft(accountId: string, fanId: FanId, fn: () => void): () => void {
  const key = chatDraftKey(accountId, fanId);
  const set = listeners.get(key) ?? new Set();
  listeners.set(key, set);
  set.add(fn);
  return () => {
    set.delete(fn);
    if (!set.size && listeners.get(key) === set) listeners.delete(key);
  };
}

export function clearChatDrafts(): void {
  drafts.clear();
  riches.clear();
  for (const set of listeners.values()) set.forEach((fn) => fn());
}

registerIdentityReset(clearChatDrafts);

export interface ChatRich { html: string; plain: string }

export function readChatRich(accountId: string | null, fanId: FanId | null): ChatRich | null {
  const key = keyFor(accountId, fanId);
  const r = key ? riches.get(key) : undefined;
  return r && readChatDraft(accountId, fanId).trim() === r.plain.trim() ? r : null;
}

export function writeChatRich(accountId: string | null, fanId: FanId | null, rich: ChatRich | null): void {
  const key = keyFor(accountId, fanId);
  if (!key) return;
  if (rich) riches.set(key, rich);
  else riches.delete(key);
}

export function useChatDraft(accountId: string | null, fanId: FanId | null): [string, Dispatch<SetStateAction<string>>] {
  const [text, setText] = useState(() => readChatDraft(accountId, fanId));
  useEffect(() => {
    if (accountId && fanId != null) writeChatDraft(accountId, fanId, text);
  }, [accountId, fanId, text]);
  const set = useCallback((next: SetStateAction<string>) => {
    if (typeof next === "string" && accountId && fanId != null) writeChatDraft(accountId, fanId, next);
    setText(next);
  }, [accountId, fanId]);
  return [text, set];
}

const noop = () => {};

export function useChatDraftText(accountId: string | null, fanId: FanId | null): string {
  const subscribe = useCallback(
    (fn: () => void) => (accountId && fanId != null ? subscribeChatDraft(accountId, fanId, fn) : noop),
    [accountId, fanId],
  );
  return useSyncExternalStore(subscribe, () => readChatDraft(accountId, fanId), () => "");
}
