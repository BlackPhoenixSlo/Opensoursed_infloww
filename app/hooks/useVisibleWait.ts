"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type RefObject } from "react";

import { currentCellMap } from "@/lib/cellMap";
import type { FanId } from "@/lib/fanId";
import { perfErrName } from "@/lib/perfKinds";
import { perfFgNow, perfIngestOff, perfLog, perfOpId } from "@/lib/perfLog";
import { chatUpKey, takeUpstream } from "@/lib/perfUpstream";
import {
  CHAT_OPEN_KEY, chatOpenOf, type InboxCreator, type InboxLoad, inboxLoadStep, MODEL_SWITCH_KEY, nextCheckpointIn, spansInit,
  spansReduce, type OpenStart, type SpanAction, type SpanRow, type SwitchState, type ThreadState, type UpdateKind, WAIT_KINDS,
  type WaitCause, type WaitKind, type WarmTrigger,
} from "@/lib/perfSpans";

let spans = spansInit();
let checkpointTimer: ReturnType<typeof setTimeout> | null = null;
let owners = 0;
const listeners = new Set<() => void>();
const NONE: readonly string[] = [];
const openUpKeys = new Map<string, string>();

function openMeta(r: SpanRow): Record<string, unknown> | undefined {
  if (r.phase !== "done" && r.phase !== "error") return r.meta;
  const key = openUpKeys.get(r.opId);
  openUpKeys.delete(r.opId);
  return { ...takeUpstream(key), ...r.meta };
}

function emit(r: SpanRow): void {
  switch (r.kind) {
    case "chat.open": return perfLog(r.opId, "chat.open", r.phase, openMeta(r));
    case "chat.warm": return perfLog(r.opId, "chat.warm", r.phase, r.meta);
    case "model.switch": return perfLog(r.opId, "model.switch", r.phase, r.meta);
    case "wait.update.modal": return perfLog(r.opId, "wait.update.modal", r.phase, r.meta);
    case "wait.update.banner": return perfLog(r.opId, "wait.update.banner", r.phase, r.meta);
    case "wait.update.unreachable": return perfLog(r.opId, "wait.update.unreachable", r.phase, r.meta);
    case "wait.update.done": return perfLog(r.opId, "wait.update.done", r.phase, r.meta);
    case "wait.inbox.grey": return perfLog(r.opId, "wait.inbox.grey", r.phase, r.meta);
    case "wait.inbox.loading": return perfLog(r.opId, "wait.inbox.loading", r.phase, r.meta);
    case "wait.inbox.down": return perfLog(r.opId, "wait.inbox.down", r.phase, r.meta);
    case "wait.inbox.cached": return perfLog(r.opId, "wait.inbox.cached", r.phase, r.meta);
    case "wait.inbox.empty": return perfLog(r.opId, "wait.inbox.empty", r.phase, r.meta);
  }
}

function armCheckpoint(): void {
  if (checkpointTimer != null) clearTimeout(checkpointTimer);
  checkpointTimer = null;
  const ms = nextCheckpointIn(spans, perfFgNow());
  if (ms != null && Number.isFinite(ms)) checkpointTimer = setTimeout(() => dispatch({ type: "tick", fg: perfFgNow() }), ms);
}

function dispatch(action: SpanAction): void {
  if (perfIngestOff()) return;
  const { open } = spans;
  spans = spansReduce(spans, action);
  for (const r of spans.out) emit(r);
  armCheckpoint();
  if ([CHAT_OPEN_KEY, MODEL_SWITCH_KEY].some((k) => spans.open[k] !== open[k])) for (const l of listeners) l();
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  return () => { listeners.delete(l); };
}

export function resetVisibleWaitForTests(): void {
  spans = spansInit();
  openUpKeys.clear();
  if (checkpointTimer != null) clearTimeout(checkpointTimer);
  checkpointTimer = null;
}

const chatView = (accountId: string, fanId: FanId) => `${accountId}:${String(fanId)}`;

export function chatOpenStart(accountId: string, fanId: FanId, start: OpenStart = "click", cached = false): void {
  const opId = perfOpId("chat.open");
  const upKey = chatUpKey(accountId, fanId);
  takeUpstream(upKey);
  if (openUpKeys.size >= 20) openUpKeys.delete(openUpKeys.keys().next().value!);
  openUpKeys.set(opId, upKey);
  dispatch({
    type: "start", key: CHAT_OPEN_KEY, kind: "chat.open", view: chatView(accountId, fanId),
    opId, accountId, fg: perfFgNow(), start, cached, at: Date.now(),
  });
}

export function chatWarm(accountId: string, fanId: FanId, trigger: WarmTrigger): void {
  dispatch({ type: "warm", view: chatView(accountId, fanId), trigger, opId: perfOpId("chat.warm"), accountId, at: Date.now() });
}

export function modelSwitchStart(accountId: string, fg = perfFgNow()): void {
  dispatch({
    type: "start", key: MODEL_SWITCH_KEY, kind: "model.switch", view: accountId, opId: perfOpId("model.switch"), accountId, fg,
  });
}

function modelSwitchAbandon(): void {
  dispatch({ type: "abandon", kind: "model.switch", fg: perfFgNow() });
}

export function useModelSwitchSettle(accountId: string | null, state: SwitchState, hidden: boolean, error?: Error | null): void {
  const span = useSyncExternalStore(subscribe, () => spans.open[MODEL_SWITCH_KEY] ?? null, () => null);
  const left = !!span && (hidden || span.view !== accountId);
  const leftOp = left ? span.opId : null;
  const gen = span && !left ? span.opId : null;
  useEffect(() => {
    if (leftOp && spans.open[MODEL_SWITCH_KEY]?.opId === leftOp) modelSwitchAbandon();
  }, [leftOp]);
  useEffect(() => modelSwitchAbandon, []);
  useEffect(() => {
    if (!gen || state === "loading") return;
    return afterPaint(() => dispatch({
      type: "end", key: MODEL_SWITCH_KEY, opId: gen, fg: perfFgNow(), ...(state === "error" && { errName: perfErrName(error?.message) }),
    }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gen, state]);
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

export interface InboxWaits {
  loading?: readonly string[];
  down?: readonly string[];
  cached?: readonly string[];
  causes?: Readonly<Record<string, WaitCause>>;
}
const NO_WAITS: InboxWaits = {};

function abandonWaits(owner: string): void {
  for (const kind of WAIT_KINDS) dispatch({ type: "abandon", kind, owner, fg: perfFgNow() });
}

export function useVisibleWait(ids: readonly string[] | null, lost: readonly string[] = NONE, waits: InboxWaits = NO_WAITS): string {
  const [owner] = useState(() => `inbox:${++owners}`);
  const { loading = NONE, down = NONE, cached = NONE, causes } = waits;
  useLayoutEffect(() => {
    if (ids === null) return abandonWaits(owner);
    const sets: [WaitKind, readonly string[], readonly string[]][] = [
      ["wait.inbox.grey", ids, lost], ["wait.inbox.loading", loading, lost], ["wait.inbox.cached", cached, lost], ["wait.inbox.down", down, NONE],
    ];
    for (const [kind, list, gone] of sets) {
      dispatch({ type: "visible", kind, owner, ids: list, lost: gone, causes, opIds: list.map(() => perfOpId(kind)), fg: perfFgNow() });
    }
  }, [ids, lost, loading, down, cached, causes, owner]);
  useEffect(() => () => abandonWaits(owner), [owner]);
  return owner;
}

export function useFalseEmptyTripwire(owner: string | undefined, unanswered = false): void {
  useEffect(() => {
    if (owner) dispatch({ type: "falseEmpty", owner, unanswered, fg: perfFgNow() });
  });
  useLayoutEffect(() => {
    if (!owner) return;
    dispatch({ type: "empty", owner, shown: true, unanswered, opId: perfOpId("wait.inbox.empty"), fg: perfFgNow() });
    return () => dispatch({ type: "empty", owner, shown: false, opId: "", fg: perfFgNow() });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [owner]);
}

export function useInboxCreatorOutcomes(key: string, creators: readonly InboxCreator[] | null, fetching: boolean): void {
  const load = useRef<InboxLoad | null>(null);
  useEffect(() => {
    if (perfIngestOff()) return;
    const next = inboxLoadStep(load.current, key, creators, fetching, perfFgNow());
    load.current = next.load;
    for (const r of next.out) perfLog(perfOpId("inbox.creator"), "inbox.creator", "done", { ...r });
  }, [key, creators, fetching]);
}

const VISIBLE_OPTS = { opacityProperty: true, visibilityProperty: true, checkOpacity: true, checkVisibilityCSS: true };

function shown(el: HTMLElement): boolean {
  if (typeof el.checkVisibility === "function") return el.checkVisibility(VISIBLE_OPTS);
  for (let e: HTMLElement | null = el; e; e = e.parentElement) {
    const css = getComputedStyle(e);
    if (e.hidden || css.display === "none" || css.visibility === "hidden" || css.opacity === "0") return false;
  }
  return true;
}

function cellOf(accountId: string | null): string | null {
  if (accountId == null) return null;
  return currentCellMap()?.accounts.find((a) => a.account_id === accountId)?.cell ?? null;
}

const NOOP = () => {};

export function useUpdateWait(kind: UpdateKind | null, ref: RefObject<HTMLElement | null>, accountId: string | null): () => void {
  const leave = useRef(NOOP);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!kind || !el) return;
    let open: { key: string; opId: string } | null = null;
    let left = false;
    const end = () => {
      if (open) dispatch({ type: "end", key: open.key, opId: open.opId, fg: perfFgNow() });
      open = null;
    };
    const check = () => {
      if (left) return;
      if (!shown(el)) return end();
      if (open) return;
      open = { key: `update:${++owners}`, opId: perfOpId(kind) };
      dispatch({ type: "start", key: open.key, kind, view: kind, opId: open.opId, accountId, cell: cellOf(accountId), fg: perfFgNow() });
    };
    check();
    const mo = new MutationObserver(check);
    for (let e: Element | null = el; e; e = e.parentElement) mo.observe(e, { attributes: true, attributeFilter: ["hidden", "style", "class"] });
    const io = typeof IntersectionObserver === "function" ? new IntersectionObserver(check) : null;
    io?.observe(el);
    const stop = () => { left = true; mo.disconnect(); io?.disconnect(); end(); };
    leave.current = stop;
    return () => { stop(); leave.current = NOOP; };
  }, [kind, accountId, ref]);
  return useCallback(() => leave.current(), []);
}
