"use client";

import { useEffect, useLayoutEffect, useState, useSyncExternalStore } from "react";

import type { FanId } from "@/lib/fanId";
import { perfErrName } from "@/lib/perfKinds";
import { perfFgNow, perfIngestOff, perfLog, perfOpId } from "@/lib/perfLog";
import {
  CHAT_OPEN_KEY, chatOpenOf, nextCheckpointIn, spansInit, spansReduce, type OpenStart, type SpanAction, type SpanRow,
  type ThreadState,
} from "@/lib/perfSpans";

let spans = spansInit();
let checkpointTimer: ReturnType<typeof setTimeout> | null = null;
let owners = 0;
const listeners = new Set<() => void>();
const NONE: readonly string[] = [];

function emit(r: SpanRow): void {
  if (r.kind === "chat.open") perfLog(r.opId, "chat.open", r.phase, r.meta);
  else perfLog(r.opId, "wait.inbox.grey", r.phase, r.meta);
}

function armCheckpoint(): void {
  if (checkpointTimer != null) clearTimeout(checkpointTimer);
  checkpointTimer = null;
  const ms = nextCheckpointIn(spans, perfFgNow());
  if (ms != null && Number.isFinite(ms)) checkpointTimer = setTimeout(() => dispatch({ type: "tick", fg: perfFgNow() }), ms);
}

function dispatch(action: SpanAction): void {
  if (perfIngestOff()) return;
  const chatOpen = spans.open[CHAT_OPEN_KEY];
  spans = spansReduce(spans, action);
  for (const r of spans.out) emit(r);
  armCheckpoint();
  if (spans.open[CHAT_OPEN_KEY] !== chatOpen) for (const l of listeners) l();
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  return () => { listeners.delete(l); };
}

export function resetVisibleWaitForTests(): void {
  spans = spansInit();
  if (checkpointTimer != null) clearTimeout(checkpointTimer);
  checkpointTimer = null;
}

const chatView = (accountId: string, fanId: FanId) => `${accountId}:${String(fanId)}`;

export function chatOpenStart(accountId: string, fanId: FanId, start: OpenStart = "click"): void {
  dispatch({
    type: "start", key: CHAT_OPEN_KEY, kind: "chat.open", view: chatView(accountId, fanId),
    opId: perfOpId("chat.open"), accountId, fg: perfFgNow(), start,
  });
}

export function chatOpenAbandon(): void {
  dispatch({ type: "abandon", kind: "chat.open", fg: perfFgNow() });
}

export function afterPaint(fn: () => void): () => void {
  let inner = 0;
  const outer = requestAnimationFrame(() => { inner = requestAnimationFrame(fn); });
  return () => { cancelAnimationFrame(outer); cancelAnimationFrame(inner); };
}

export function useChatOpenSettle(accountId: string | null, fanId: FanId | null | undefined, state: ThreadState, error?: Error | null): void {
  const view = accountId && fanId != null ? chatView(accountId, fanId) : null;
  const gen = useSyncExternalStore(subscribe, () => view && chatOpenOf(spans, view), () => null);
  useEffect(() => {
    if (!gen || state === "loading") return;
    return afterPaint(() => dispatch({
      type: "end", key: CHAT_OPEN_KEY, opId: gen, fg: perfFgNow(),
      ...(state === "error" ? { errName: perfErrName(error?.message) } : { empty: state === "empty" }),
    }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gen, state]);
}

export function useVisibleWait(ids: readonly string[] | null, lost: readonly string[] = NONE): string {
  const [owner] = useState(() => `inbox:${++owners}`);
  const key = ids && ids.join(",");
  const lostKey = lost.join(",");
  useLayoutEffect(() => {
    if (key === null) {
      dispatch({ type: "abandon", kind: "wait.inbox.grey", owner, fg: perfFgNow() });
      return;
    }
    const list = key ? key.split(",") : [];
    dispatch({
      type: "visible", owner, ids: list, lost: lostKey ? lostKey.split(",") : [],
      opIds: list.map(() => perfOpId("wait.inbox.grey")), fg: perfFgNow(),
    });
  }, [key, lostKey, owner]);
  useEffect(() => () => dispatch({ type: "abandon", kind: "wait.inbox.grey", owner, fg: perfFgNow() }), [owner]);
  return owner;
}

export function useFalseEmptyTripwire(owner: string | undefined): void {
  useEffect(() => {
    if (owner) dispatch({ type: "falseEmpty", owner, fg: perfFgNow() });
  });
}
