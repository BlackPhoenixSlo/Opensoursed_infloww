"use client";


import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type Dispatch, type SetStateAction } from "react";

import type { FanId } from "@/lib/fanId";
import { registerIdentityReset } from "@/lib/identityReset";
import { onPerfIdentity, perfPrincipal } from "@/lib/perfIdentity";
import { registerChatDraftFlush } from "@/lib/chatDraftFlush";

const drafts = new Map<string, string>();
const riches = new Map<string, ChatRich>();
const orphanRiches = new Set<string>();
const listeners = new Map<string, Set<() => void>>();
const owners = new Map<string, { who: string | null; at: number }>();
const held = new Map<string, Stored>();
const stored = new Map<string, string | null>();
let clearVersion = 0;

const DRAFT_PREFIX = "mp:draft:";
const KEEP = 50;
export const DRAFT_RAM_MAX = 100;
export const chatDraftKey = (accountId: string, fanId: FanId) => `${DRAFT_PREFIX}${accountId}:${fanId}`;

export function chatRichCount(): number {
  return riches.size;
}

function evictOrphanRiches(): void {
  while (orphanRiches.size > DRAFT_RAM_MAX) {
    const oldest = orphanRiches.values().next().value;
    if (oldest === undefined) break;
    orphanRiches.delete(oldest);
    if (!drafts.has(oldest)) riches.delete(oldest);
  }
}

interface Stored { who: string; at: number; text: string; rich?: ChatRich }

// Stored only when the tab hides so a keystroke never touches storage, yet a reload restores the draft for the person who typed it.
function tabStore(): Storage | null {
  try { return typeof window === "undefined" ? null : window.sessionStorage; } catch { return null; }
}

function parse(raw: string | null): Stored | null {
  try {
    const v = raw ? JSON.parse(raw) as Partial<Stored> : null;
    return v && typeof v.who === "string" && typeof v.text === "string" && v.text.trim() && typeof v.at === "number"
      ? { who: v.who, at: v.at, text: v.text, ...(v.rich ? { rich: v.rich } : {}) } : null;
  } catch { return null; }
}

function drop(store: Storage | null, key: string): void {
  stored.delete(key);
  try { store?.removeItem(key); } catch { }
}

export function hydrateChatDrafts(store: Storage | null = tabStore()): void {
  if (!store) return;
  try {
    for (let i = 0; i < store.length; i++) {
      const key = store.key(i);
      if (!key?.startsWith(DRAFT_PREFIX)) continue;
      const raw = store.getItem(key);
      stored.set(key, raw);
      const v = parse(raw);
      if (v) held.set(key, v);
    }
  } catch { }
  adoptChatDrafts(perfPrincipal(), store);
}

export function adoptChatDrafts(who: string | null, store: Storage | null = tabStore()): void {
  if (!who) return;
  for (const o of owners.values()) o.who ??= who;
  if (!held.size) return;
  for (const [key, v] of held) {
    if (v.who === who && !drafts.has(key)) {
      drafts.set(key, v.text);
      owners.set(key, { who, at: v.at });
      if (v.rich) riches.set(key, v.rich);
      listeners.get(key)?.forEach((fn) => fn());
    } else if (v.who !== who) drop(store, key);
  }
  held.clear();
}

export function flushChatDrafts(store: Storage | null = tabStore(), leaving = false): void {
  if (!store) return;
  const keep = [...owners].filter(([key, o]) => o.who && drafts.has(key)).sort((a, b) => b[1].at - a[1].at).slice(0, KEEP);
  const kept = new Set(keep.map(([key]) => key));
  for (const key of [...stored.keys()]) if (!kept.has(key) && !held.has(key)) drop(store, key);
  for (const [key, { who, at }] of keep) {
    const rich = riches.get(key);
    const raw = JSON.stringify({ who, at, text: drafts.get(key), ...(rich ? { rich } : {}) });
    try {
      if (stored.get(key) === raw && (!leaving || store.getItem(key) === raw)) continue;
      store.setItem(key, raw);
      stored.set(key, raw);
    } catch { }
  }
}

registerChatDraftFlush(flushChatDrafts);
if (typeof window !== "undefined") {
  hydrateChatDrafts();
  onPerfIdentity(() => adoptChatDrafts(perfPrincipal()));
  window.addEventListener("pagehide", () => flushChatDrafts(tabStore(), true));
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") flushChatDrafts(); });
}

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
  if (next) {
    drafts.set(key, next);
    orphanRiches.delete(key);
    owners.set(key, { who: perfPrincipal(), at: Date.now() });
  } else {
    drafts.delete(key);
    riches.delete(key);
    orphanRiches.delete(key);
    owners.delete(key);
    if (stored.has(key)) drop(tabStore(), key);
  }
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
  clearVersion += 1;
  drafts.clear();
  riches.clear();
  orphanRiches.clear();
  owners.clear();
  held.clear();
  flushChatDrafts();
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
  if (rich) {
    riches.delete(key);
    riches.set(key, rich);
    if (drafts.has(key)) {
      orphanRiches.delete(key);
    } else {
      orphanRiches.delete(key);
      orphanRiches.add(key);
      evictOrphanRiches();
    }
  } else {
    riches.delete(key);
    orphanRiches.delete(key);
  }
  const o = owners.get(key);
  if (o) o.at = Date.now();
}

export function useChatDraft(accountId: string | null, fanId: FanId | null): [string, Dispatch<SetStateAction<string>>] {
  const key = keyFor(accountId, fanId);
  const [draft, setDraft] = useState(() => ({ key, text: readChatDraft(accountId, fanId) }));
  const text = draft.key === key ? draft.text : readChatDraft(accountId, fanId);
  if (draft.key !== key) setDraft({ key, text });
  const textRef = useRef(text);
  textRef.current = text;
  const clearVerRef = useRef(clearVersion);
  useEffect(() => {
    if (!accountId || fanId == null) return;
    return subscribeChatDraft(accountId, fanId, () => {
      if (clearVerRef.current !== clearVersion) {
        clearVerRef.current = clearVersion;
        const next = readChatDraft(accountId, fanId);
        textRef.current = next;
        setDraft({ key, text: next });
        return;
      }
      const adopted = readChatDraft(accountId, fanId);
      if (adopted) setDraft((d) => (d.key === key && !d.text ? { key, text: adopted } : d));
    });
  }, [accountId, fanId, key]);
  const set = useCallback((next: SetStateAction<string>) => {
    const value = typeof next === "function" ? next(textRef.current) : next;
    textRef.current = value;
    if (accountId && fanId != null) writeChatDraft(accountId, fanId, value);
    setDraft({ key, text: value });
  }, [accountId, fanId, key]);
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
