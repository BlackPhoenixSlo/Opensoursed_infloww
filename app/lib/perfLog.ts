"use client";

import { cellMode } from "@/lib/cellFlag";
import { currentCellMap, onCellMap } from "@/lib/cellMap";
import { onIdle } from "@/lib/idle";
import { onPerfIdentity, perfActor, perfPrincipal } from "@/lib/perfIdentity";
import { perfKindOk, perfMeta, perfPhaseOk, perfRoute } from "@/lib/perfKinds";
import REGISTRY from "@/lib/perfKinds.json";
import { chatterStats, noteTick, startChatterFacts } from "@/lib/chatterFacts";
import { CAPPED_KINDS, createObservers, type EventEntry, rollingCap } from "@/lib/perfObservers";
import { takeReloadCause, uaFamily } from "@/lib/reloadCause";
import { byteLen, eventId, packChunks } from "@/lib/perfPack";
import type { PerfV2Handle } from "@/lib/perfV2Runtime";
import { takeUpstream } from "@/lib/perfUpstream";
import { type FgState, fgInit, fgMsAt, fgReduce, SLOW_MS, slowInit, slowName, slowReduce } from "@/lib/perfSignals";

export type PerfPhase =
  | "requested" | "delivered" | "painted" | "later" | "error" | "open" | "waiting" | "start" | "done";

export interface PerfEvent {
  opId: string;
  kind: string;
  phase: PerfPhase;
  ts: number;
  tabId?: string;
  meta?: Record<string, unknown>;
  fgMs?: number;
  startMs?: number;
  trigger?: string;
  cell?: string;
  accountId?: string;
}

export interface PerfTabContext {
  tabId: string;
  parentTabId: string | null;
  tabOpenedAt: number;
  isRootTab: boolean;
}

export const OP_SEEN_MAX = 500;
const BUFFER_MAX = 500;
const buffer: PerfEvent[] = [];
const subs = new Set<(e: PerfEvent) => void>();
const firstSeenByOp = new Map<string, number>();
const lastSeenByOp = new Map<string, number>();

export function perfOpSeenCount(): number {
  return firstSeenByOp.size;
}


const TAB_ID_KEY = "chatterly:perf-tab-id";
const TAB_OPENED_KEY = "chatterly:perf-tab-opened-at";
const PARENT_TAB_ID_KEY = "chatterly:perf-parent-tab-id";
const CONSOLE_KEY = "chatterly:perf-console";

function readSession(k: string): string | null {
  if (typeof window === "undefined") return null;
  try { return window.sessionStorage.getItem(k); } catch { return null; }
}

function writeSession(k: string, v: string): void {
  if (typeof window === "undefined") return;
  try { window.sessionStorage.setItem(k, v); } catch { }
}

function discoverParentTabId(): string | null {
  if (typeof window === "undefined") return null;
  try {
    const op = window.opener as (Window & { __perfTabId?: string }) | null;
    if (op && op !== window) {
      const id = op.__perfTabId;
      if (typeof id === "string" && id.length > 0) return id;
    }
  } catch { }
  return null;
}

function newId(): string {
  return typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `t-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function bootTabContext(): PerfTabContext {
  if (typeof window === "undefined") {
    return { tabId: "ssr", parentTabId: null, tabOpenedAt: 0, isRootTab: true };
  }
  let tabId = readSession(TAB_ID_KEY);
  let openedRaw = readSession(TAB_OPENED_KEY);
  if (!tabId) {
    tabId = newId();
    writeSession(TAB_ID_KEY, tabId);
  }
  if (!openedRaw) {
    openedRaw = String(Date.now());
    writeSession(TAB_OPENED_KEY, openedRaw);
  }
  let parentTabId = readSession(PARENT_TAB_ID_KEY);
  if (!parentTabId) {
    parentTabId = discoverParentTabId();
    if (parentTabId) writeSession(PARENT_TAB_ID_KEY, parentTabId);
  }
  (window as Window & { __perfTabId?: string }).__perfTabId = tabId;
  return {
    tabId,
    parentTabId,
    tabOpenedAt: Number(openedRaw) || Date.now(),
    isRootTab: !parentTabId,
  };
}

const TAB_CTX: PerfTabContext = bootTabContext();
const DOC_ID = newId();
let docSeq = 0;

function shortTab(id: string): string {
  return id === "ssr" ? "ssr" : id.slice(0, 6);
}

let consoleFlag: boolean | null = null;

function consoleOn(): boolean {
  if (consoleFlag === null) {
    try { consoleFlag = window.localStorage.getItem(CONSOLE_KEY) != null; } catch { consoleFlag = false; }
  }
  return consoleFlag;
}


const TRIGGERS = new Set(["click", "key", "hover", "focus", "press", "stream", "auto"]);
const CELL = /^[a-z0-9-]{1,32}$/;

function envelope(meta: Record<string, unknown> | undefined): Partial<PerfEvent> {
  const out: Partial<PerfEvent> = {};
  if (!meta) return out;
  const { fgMs, startMs, trigger, cell } = meta;
  if (typeof fgMs === "number" && Number.isFinite(fgMs) && fgMs >= 0) out.fgMs = fgMs;
  if (typeof startMs === "number" && Number.isFinite(startMs) && startMs >= 0) out.startMs = startMs;
  if (typeof trigger === "string" && TRIGGERS.has(trigger)) out.trigger = trigger;
  if (typeof cell === "string" && CELL.test(cell)) out.cell = cell;
  return out;
}

const observerCap = rollingCap(600, 600_000);
const AUTO_CONTEXT_KINDS = new Set(
  Object.entries(REGISTRY.kinds as Record<string, Record<string, unknown>>)
    .filter(([k, spec]) => k !== "tab" && k !== "route.change" && k !== "interaction.slow" && "route" in spec && "tabAgeS" in spec)
    .map(([k]) => k),
);

function emit(evt: PerfEvent, actor?: string | null): PerfEvent | null {
  if (!perfPhaseOk(evt.phase) || !perfKindOk(evt.kind)) return null;
  if (CAPPED_KINDS.has(evt.kind) && !observerCap(evt.ts)) return null;
  if (evt.tabId == null) evt.tabId = TAB_CTX.tabId;
  Object.assign(evt, envelope(evt.meta));
  delete evt.accountId;
  const ctx = AUTO_CONTEXT_KINDS.has(evt.kind)
    ? {
        ...(evt.meta?.route === undefined ? { route: currentRoute() } : {}),
        ...(evt.meta?.tabAgeS === undefined ? { tabAgeS: perfTabAgeS() } : {}),
      }
    : undefined;
  evt.meta = perfMeta(evt.kind, { ...ctx, ...evt.meta, docId: DOC_ID, seq: docSeq++ });
  if (evt.meta?.accountId != null) evt.accountId = String(evt.meta.accountId);
  queueForIngest({ ...evt, meta: evt.meta && { ...evt.meta } }, actor);
  buffer.push(evt);
  if (buffer.length > BUFFER_MAX) buffer.splice(0, buffer.length - BUFFER_MAX);

  const first = firstSeenByOp.get(evt.opId);
  const last = lastSeenByOp.get(evt.opId);
  if (first == null) {
    if (firstSeenByOp.size >= OP_SEEN_MAX) {
      const old = firstSeenByOp.keys().next().value;
      if (old !== undefined) {
        firstSeenByOp.delete(old);
        lastSeenByOp.delete(old);
      }
    }
    firstSeenByOp.set(evt.opId, evt.ts);
  }
  lastSeenByOp.delete(evt.opId);
  lastSeenByOp.set(evt.opId, evt.ts);
  while (lastSeenByOp.size > OP_SEEN_MAX) {
    const old = lastSeenByOp.keys().next().value;
    if (old === undefined) break;
    lastSeenByOp.delete(old);
  }

  const totalMs = first != null ? evt.ts - first : 0;
  const stepMs = last != null ? evt.ts - last : 0;

  if (typeof window !== "undefined" && consoleOn()) {
    // eslint-disable-next-line no-console
    console.info(
      `[perf] ${evt.kind} ${evt.phase} +${stepMs}ms Σ${totalMs}ms id=${evt.opId} tab=${shortTab(evt.tabId)}`,
      evt.meta ?? {},
    );
  }
  for (const s of subs) {
    try { s(evt); } catch { }
  }
  return evt;
}

export function nowMs(): number {
  if (typeof performance !== "undefined" && typeof performance.now === "function") {
    const origin = (performance as Performance & { timeOrigin?: number }).timeOrigin;
    if (typeof origin === "number") return origin + performance.now();
  }
  return Date.now();
}

let opCounter = 0;
const UP_KINDS = new Set(["chat.list", "chat.messages"]);

export function perfOpId(scope: string): string {
  opCounter += 1;
  return `${scope}:${opCounter}:${Math.random().toString(36).slice(2, 6)}`;
}

export function perfLog(
  opId: string,
  kind: string,
  phase: PerfPhase,
  meta?: Record<string, unknown>,
  ts: number = nowMs(),
): void {
  const up = UP_KINDS.has(kind) && (phase === "delivered" || phase === "error") ? takeUpstream(opId) : null;
  emit({ opId, kind, phase, ts, meta: up ? { ...up, ...meta } : meta });
}

export function perfDelivered(opId: string, kind: string, meta?: Record<string, unknown>): void {
  perfLog(opId, kind, "delivered", meta);
}

export function perfPainted(opId: string, kind: string, meta?: Record<string, unknown>): void {
  perfLog(opId, kind, "painted", meta);
}

export function perfError(opId: string, kind: string, meta?: Record<string, unknown>): void {
  perfLog(opId, kind, "error", meta);
}


const PAINT_PENDING_MAX = 200;
const pendingPaint = new Map<string, { opId: string; painted: boolean; meta?: Record<string, unknown> }>();

export function perfPaintPending(key: string, opId: string, meta?: Record<string, unknown>): void {
  if (pendingPaint.size >= PAINT_PENDING_MAX) {
    const oldest = pendingPaint.keys().next();
    if (!oldest.done) pendingPaint.delete(oldest.value);
  }
  pendingPaint.set(key, { opId, painted: false, meta });
}

export function perfPaintOnce(
  key: string,
  kind: string,
  meta?: Record<string, unknown>,
): void {
  const entry = pendingPaint.get(key);
  if (!entry || entry.painted) return;
  entry.painted = true;
  perfPainted(entry.opId, kind, entry.meta || meta ? { ...entry.meta, ...meta } : undefined);
}

export function perfSnapshot(): PerfEvent[] {
  return buffer.slice();
}

export function perfLogSubscribe(fn: (e: PerfEvent) => void): () => void {
  subs.add(fn);
  return () => { subs.delete(fn); };
}

export function perfTabContext(): PerfTabContext {
  return { ...TAB_CTX };
}

export function perfTabAgeS(at = Date.now()): number {
  return TAB_CTX.tabOpenedAt > 0 ? Math.max(0, Math.round((at - TAB_CTX.tabOpenedAt) / 1000)) : 0;
}

function currentRoute(): string | undefined {
  return typeof window !== "undefined" ? window.location.pathname : undefined;
}

export function perfRouteChange(from: string, to: string, ms: number): void {
  const nf = perfRoute(from);
  const nt = perfRoute(to);
  if (!nf || !nt || nf === nt) return;
  emit({
    opId: perfOpId("route.change"),
    kind: "route.change",
    phase: "done",
    ts: nowMs(),
    meta: { from: nf, to: nt, ms: Math.round(Math.max(0, ms)), tabAgeS: perfTabAgeS() },
  });
}

export function perfBoot(): void {
  if (!observersOff && !ingestDisabled) startChatterFacts({ perfLog, perfOpId, perfBeforeUnload });
}

let fg: FgState = fgInit(false, 0);

function tabVisible(): boolean {
  return typeof document !== "undefined" && document.visibilityState !== "hidden";
}

export function perfFgNow(): number {
  return Math.round(fgMsAt(fg, nowMs()));
}

let slow = slowInit();
let slowActor: string | null = null;

function recordSlow(entries: EventEntry[], fallbackTarget?: (e: EventEntry) => Node | null): void {
  for (const e of entries) {
    const id = e.interactionId ?? 0;
    if (e.duration < SLOW_MS || id <= 0) continue;
    const actor = perfActor();
    if (actor !== slowActor) {
      drainSlowInteractions();
      slowActor = actor;
    }
    const isRepeat = slow.seen.includes(id);
    if (isRepeat && !slow.seenBucket[id]) continue;
    const inputMs = typeof e.startTime === "number" && typeof e.processingStart === "number" && e.processingStart >= e.startTime
      ? e.processingStart - e.startTime : undefined;
    const procMs = typeof e.processingStart === "number" && typeof e.processingEnd === "number" && e.processingEnd >= e.processingStart
      ? e.processingEnd - e.processingStart : undefined;
    slow = slowReduce(slow, {
      type: "entry", id, name: isRepeat ? "" : slowName(e.target ?? fallbackTarget?.(e) ?? null), duration: e.duration, inputMs, procMs, route: isRepeat ? undefined : currentRoute(),
    });
  }
}

const observersFlag =
  typeof window !== "undefined" ? (window as Window & { __perfObserversOff?: boolean | string[] }).__perfObserversOff : undefined;
const observersOff = observersFlag === true;
const observerKindsOff = new Set(Array.isArray(observersFlag) ? observersFlag : []);

const observers = createObservers({
  sink: (kind, meta, ts) => emit({ opId: perfOpId(kind), kind, phase: "done", ts, meta }),
  onEvent: recordSlow,
  fgNow: perfFgNow,
  now: nowMs,
  actor: perfActor,
  kindOk: (kind) => perfKindOk(kind) && !observerKindsOff.has(kind),
  route: currentRoute,
  tabAgeS: perfTabAgeS,
});

function drainSlowInteractions(): void {
  const buckets = slow.buckets;
  slow = slowReduce(slow, { type: "drain" });
  const age = perfTabAgeS();
  for (const b of Object.values(buckets)) {
    const meta: Record<string, unknown> = {
      ...(b.name ? { name: b.name } : {}),
      count: b.count,
      maxMs: b.maxMs,
      ...(b.maxInputMs != null ? { maxInputMs: b.maxInputMs } : {}),
      ...(b.maxProcMs != null ? { maxProcMs: b.maxProcMs } : {}),
      ...(b.route ? { route: b.route } : {}),
      tabAgeS: age,
    };
    emit({
      opId: perfOpId("interaction.slow"),
      kind: "interaction.slow",
      phase: "done",
      ts: nowMs(),
      meta,
    }, slowActor);
  }
}


const INGEST_URL = "/admin/perflog/ingest";
const FLUSH_INTERVAL_MS = 10_000;
const FLUSH_MAX = 50;
const POST_MAX = 500;
const PENDING_MAX = 5000;
const KEEPALIVE_CHUNK_BYTES = 60_000;
export const LEGACY_DROPS: Record<string, readonly string[]> = {
  tab: ["reloadCause", "ua"], "chat.list": ["status", "upMs", "upCalls", "laneMs", "signMs", "rid"],
  "chat.messages": ["upMs", "upCalls", "laneMs", "signMs", "rid", "queueMs", "ttfbMs", "dlMs", "xferBytes", "overlap"],
  "chat.open": ["warm", "warmedBy", "inputDelayMs", "upMs", "upCalls", "laneMs", "signMs", "rid"],
  "chat.send": [
    "confirmed", "rid", "holdMs", "queueMs", "preIdbMs", "netMs", "postIdbMs", "reconcileMs", "path", "inputDelayMs",
    "heapUsedMb", "heapLimitMb", "translateMs", "checkMs", "mediaWaitMs", "handoffMs", "busyMs", "stallMs", "queueOn",
  ],
  "interaction.slow": [], "vault.open": ["rid"], "vault.lists": [], "vault.media": [],
  "wall.media": [], "wait.inbox.grey": [],
};
const V2_OP_ID = /^([a-z][a-z0-9_.]{0,63}):\d{1,12}:[a-z0-9]{0,4}$/;
const KEEPALIVE_BUDGET_BYTES = 65_536;
type Pending = { actor: string | null; evt: PerfEvent };
type Chunk = { actor: string | null; items: Pending[]; body: string; bytes: number };
const pendingForIngest: Pending[] = [];
const earlyOutbox: PerfEvent[] = [];
const earlyAcked: string[] = [];
let heldForUrl = false;
let failing = false;
let inFlight = 0;
let keepaliveInFlight = 0;
const OP_ACTOR_MAX = 500;
const opActor = new Map<string, string | null>();
let flushTimer: ReturnType<typeof setInterval> | null = null;
let capturing = true;
let lastPrincipal: string | null = null;
const counts = { lost: 0 };
let v2: PerfV2Handle | null = null;
let v2Promise: Promise<PerfV2Handle | null> | null = null;
const ingestDisabled =
  typeof window !== "undefined" &&
  Boolean((window as Window & { __perfLogNoIngest?: boolean }).__perfLogNoIngest);

export function perfIngestOff(): boolean {
  return ingestDisabled;
}

const captureListeners = new Set<() => void>();
const unloadHooks = new Set<() => void>();

export function perfBeforeUnload(fn: () => void): () => void {
  unloadHooks.add(fn);
  return () => { unloadHooks.delete(fn); };
}

export function perfCaptureOn(): boolean {
  return !ingestDisabled && capturing;
}

export function perfCaptureSubscribe(fn: () => void): () => void {
  captureListeners.add(fn);
  return () => captureListeners.delete(fn);
}

function wireEvent(e: PerfEvent): string {
  return JSON.stringify({
    opId: e.opId,
    kind: e.kind,
    phase: e.phase,
    ts: e.ts,
    tabId: e.tabId ?? TAB_CTX.tabId,
    meta: e.meta,
  });
}

function ingestBody(actor: string | null, parts: string[]): string {
  const head = JSON.stringify({ tabId: TAB_CTX.tabId, parentTabId: TAB_CTX.parentTabId, actor, events: [] });
  return `${head.slice(0, -2)}${parts.join(",")}]}`;
}

function chunk(batch: Pending[], maxBytes: number): Chunk[] {
  const byActor = new Map<string | null, Pending[]>();
  for (const p of batch) {
    const group = byActor.get(p.actor);
    if (group) group.push(p);
    else byActor.set(p.actor, [p]);
  }
  const out: Chunk[] = [];
  for (const [actor, group] of byActor) {
    const head = byteLen(ingestBody(actor, []));
    const wired = group.map((p) => {
      const part = wireEvent(p.evt);
      return { p, part, size: byteLen(part) };
    });
    for (const recs of packChunks(wired, (r) => r.size, POST_MAX, maxBytes - head)) {
      const bytes = recs.reduce((n, r, i) => n + r.size + (i > 0 ? 1 : 0), head);
      out.push({ actor, items: recs.map((r) => r.p), body: ingestBody(actor, recs.map((r) => r.part)), bytes });
    }
  }
  return out;
}

function capPending(): void {
  const over = pendingForIngest.length - PENDING_MAX;
  if (over > 0) {
    pendingForIngest.splice(0, over);
    counts.lost += over;
  }
}

function setCapture(on: boolean): void {
  if (on === capturing) return;
  capturing = on;
  captureListeners.forEach((fn) => fn());
  if (on) {
    v2?.captureOn();
    if (!observersOff) observers.start();
    return;
  }
  pendingForIngest.length = 0;
  earlyOutbox.length = 0;
  v2?.captureOff();
  observers.stop();
}

let v2IdleScheduled = false;

function scheduleV2(): void {
  if (v2 || v2Promise || v2IdleScheduled || ingestDisabled || !perfPrincipal()) return;
  v2IdleScheduled = true;
  onIdle(() => {
    v2IdleScheduled = false;
    if (!v2 && !ingestDisabled && perfPrincipal()) void ensureV2();
  }, 2_000);
}

function ensureV2(): Promise<PerfV2Handle | null> {
  if (ingestDisabled) return Promise.resolve(null);
  if (v2) return Promise.resolve(v2);
  if (!v2Promise) {
    v2Promise = import("./perfV2Runtime").then((m) => {
      const earlyEvents = earlyOutbox.splice(0);
      const handle = m.createPerfV2({
        docId: DOC_ID,
        tabCtx: TAB_CTX,
        ingestUrl,
        onHeldForUrl: () => { heldForUrl = true; },
        onCaptureChange: setCapture,
        onGoV2: () => { pendingForIngest.length = 0; },
        emitStats: (meta) => emit({ opId: perfOpId("capture.stats"), kind: "capture.stats", phase: "done", ts: nowMs(), meta: { ...meta, tabAgeS: perfTabAgeS() } }),
        observerStats: () => ({ ...observers.stats(), ...chatterStats() }),
        getDocSeq: () => docSeq,
        getLost: () => counts.lost,
        isCapturing: () => capturing,
        getPrincipal: perfPrincipal,
        keepaliveFree: () => KEEPALIVE_BUDGET_BYTES - keepaliveInFlight,
        reserveKeepalive: (bytes) => {
          if (keepaliveInFlight + bytes > KEEPALIVE_BUDGET_BYTES) return null;
          keepaliveInFlight += bytes;
          return () => { keepaliveInFlight -= bytes; };
        },
        earlyEvents,
        earlyAcked: earlyAcked.splice(0),
        initialPrincipal: lastPrincipal,
      });
      v2 = handle;
      return handle;
    }, () => {
      v2Promise = null;
      return null;
    });
  }
  return v2Promise;
}

function onHide(lead: [number, number] | null = null, isPageHide = false): void {
  flushNow(true);
  if (!v2) return;
  if (isPageHide) {
    v2.hidden();
    if (v2.v2Active() && capturing) v2.unloadSend(lead, false);
    return;
  }
  if (v2.v2Active() && capturing) {
    if (!v2.unloadSend(lead, true)) v2.hidden();
    return;
  }
  if (!capturing) return;
  v2.hidden();
}

function syncPrincipal(): void {
  const p = perfPrincipal();
  if (!p || p === lastPrincipal) return;
  if (!v2 && lastPrincipal !== null) {
    counts.lost += earlyOutbox.length;
    earlyOutbox.length = 0;
    earlyAcked.length = 0;
  }
  lastPrincipal = p;
  if (v2) v2.setPrincipal(p);
  else scheduleV2();
}

function requeue(items: Pending[]): void {
  if (!capturing || v2?.v2Active()) return;
  failing = true;
  pendingForIngest.unshift(...items);
  capPending();
}

function keepaliveFits(c: Chunk): boolean {
  return c.bytes <= KEEPALIVE_CHUNK_BYTES && keepaliveInFlight + c.bytes <= KEEPALIVE_BUDGET_BYTES;
}

function post(url: string, c: Chunk, keepalive: boolean): void {
  const probe = failing;
  inFlight += 1;
  if (keepalive) keepaliveInFlight += c.bytes;
  const settle = () => {
    inFlight -= 1;
    if (keepalive) keepaliveInFlight -= c.bytes;
  };
  try {
    fetch(url, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: c.body,
      keepalive,
      credentials: "same-origin",
      referrerPolicy: "no-referrer",
    }).then((r) => {
      settle();
      if (r.status === 429 || r.status >= 500) requeue(c.items);
      else if (probe) failing = false;
      if (r.status === 200) {
        const ids = c.items.map((p) => eventId(p.evt));
        if (v2) v2.ack(ids);
        else if (earlyAcked.length < PENDING_MAX) earlyAcked.push(...ids.slice(0, PENDING_MAX - earlyAcked.length));
      }
    }, () => {
      settle();
      requeue(c.items);
    });
  } catch {
    settle();
    requeue(c.items);
  }
}

function flushNow(unload = false): void {
  if (ingestDisabled) {
    pendingForIngest.length = 0;
    return;
  }
  if (unload) {
    observers.takeRecords();
    observers.flush();
  }
  drainSlowInteractions();
  if (!capturing) pendingForIngest.length = 0;
  if (pendingForIngest.length === 0) return;
  const url = ingestUrl();
  heldForUrl = !url;
  if (!url || typeof fetch !== "function") return;
  if (failing && inFlight > 0) return;
  // splice, not slice: a racing unload flush must never double-send.
  const batch = pendingForIngest.splice(0);
  const left: Pending[] = [];
  for (const c of chunk(batch, unload ? KEEPALIVE_CHUNK_BYTES : Infinity)) {
    if (failing && inFlight > 0) left.push(...c.items);
    else if (!unload) post(url, c, false);
    else if (keepaliveFits(c)) post(url, c, true);
    else left.push(...c.items);
  }
  pendingForIngest.unshift(...left);
  capPending();
}

function ingestUrl(): string | null {
  if (!cellMode()) return INGEST_URL;
  const control = currentCellMap()?.control;
  return control ? `${INGEST_URL}?cell=${encodeURIComponent(control)}` : null;
}

const PAINT_BEFORE_END = new Set(["chat.send"]);

function actorOfFirstPhase(evt: PerfEvent): string | null {
  let actor = opActor.get(evt.opId);
  if (actor === undefined) {
    actor = perfActor();
    if (opActor.size >= OP_ACTOR_MAX) opActor.delete(opActor.keys().next().value as string);
    opActor.set(evt.opId, actor);
  }
  const ends = evt.phase === "error" || evt.phase === "done" || (evt.phase === "painted" && !PAINT_BEFORE_END.has(evt.kind));
  if (ends) opActor.delete(evt.opId);
  return actor;
}

function storable(evt: PerfEvent, origin: string | null): boolean {
  if (origin !== null && origin !== perfActor()) return false;
  if (evt.opId === evt.tabId) return true;
  const m = V2_OP_ID.exec(evt.opId);
  return m !== null && perfKindOk(m[1]);
}

function legacyShape(evt: PerfEvent): boolean {
  return Object.hasOwn(LEGACY_DROPS, evt.kind) && !LEGACY_DROPS[evt.kind].some((k) => evt.meta?.[k] !== undefined);
}

function queueForIngest(evt: PerfEvent, actor?: string | null): void {
  if (ingestDisabled || !capturing) return;
  const origin = actor === undefined ? actorOfFirstPhase(evt) : actor;
  const v2On = v2?.v2Active() ?? false;
  const legacy = !v2On && legacyShape(evt);
  if (storable(evt, origin)) {
    if (v2) v2.add(evt);
    else if (earlyOutbox.length < PENDING_MAX) earlyOutbox.push(evt);
    else counts.lost += 1;
  } else if (!legacy) {
    counts.lost += 1;
  }
  if (!legacy) {
    if (v2On && (v2?.pendingCount() ?? 0) >= FLUSH_MAX) queueMicrotask(() => v2?.flush());
    return;
  }
  pendingForIngest.push({ actor: origin, evt });
  capPending();
  if (pendingForIngest.length >= FLUSH_MAX && !failing) {
    queueMicrotask(() => flushNow());
  }
}


if (typeof window !== "undefined" && TAB_CTX.tabId !== "ssr") {
  Object.defineProperty(window, "__perfLog", {
    configurable: true,
    get: () => perfSnapshot(),
  });
  Object.defineProperty(window, "__perfTabCtx", {
    configurable: true,
    get: () => perfTabContext(),
  });

  let navMeta: Record<string, unknown> = {};
  try {
    const nav = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined;
    if (nav) {
      navMeta = {
        navType: nav.type,
        domContentLoadedMs: Math.round(nav.domContentLoadedEventEnd),
        loadEventEndMs: Math.round(nav.loadEventEnd),
        responseEndMs: Math.round(nav.responseEnd),
      };
    }
  } catch { }

  emit({
    opId: TAB_CTX.tabId,
    kind: "tab",
    phase: "open",
    ts: nowMs(),
    tabId: TAB_CTX.tabId,
    meta: {
      isRootTab: TAB_CTX.isRootTab,
      route: window.location.pathname,
      startMs: TAB_CTX.tabOpenedAt,
      tabAgeS: perfTabAgeS(),
      ...navMeta,
      reloadCause: takeReloadCause(typeof navMeta.navType === "string" ? navMeta.navType : undefined, Date.now(),
        (document as Document & { wasDiscarded?: boolean }).wasDiscarded === true),
      ua: uaFamily(navigator.userAgent),
    },
  });

  const vis = () => emit({
    opId: perfOpId("tab.vis"), kind: "tab.vis", phase: "done", ts: nowMs(), meta: { state: tabVisible() ? "visible" : "hidden" },
  });
  vis();

  const flushTick = () => {
    noteTick(performance.now(), tabVisible(), FLUSH_INTERVAL_MS);
    if (v2) {
      v2.captureStats(Date.now());
      flushNow();
      if (v2.v2Active()) v2.flush();
      return;
    }
    if (!ingestDisabled && perfPrincipal()) {
      void ensureV2().then(() => {
        v2?.captureStats(Date.now());
        flushNow();
        if (v2?.v2Active()) v2.flush();
      });
      return;
    }
    flushNow();
  };
  const startFlushTimer = () => {
    if (flushTimer == null) flushTimer = setInterval(flushTick, FLUSH_INTERVAL_MS);
  };
  const stopFlushTimer = () => {
    if (flushTimer == null) return;
    clearInterval(flushTimer);
    flushTimer = null;
  };
  startFlushTimer();

  fg = fgInit(tabVisible(), nowMs());
  if (!observersOff) observers.start();
  onPerfIdentity(syncPrincipal);
  syncPrincipal();
  onCellMap(() => {
    if (!heldForUrl || !ingestUrl()) return;
    heldForUrl = false;
    flushNow();
    if (v2?.v2Active()) v2.online();
  });

  let unloading = false;
  window.addEventListener("storage", (e) => {
    if (e.key === null || e.key === CONSOLE_KEY) consoleFlag = null;
  });
  window.addEventListener("pageshow", () => {
    unloading = false;
    if (tabVisible()) startFlushTimer();
  }, { capture: true });
  window.addEventListener("pagehide", () => {
    unloading = true;
    const from = docSeq;
    for (const fn of unloadHooks) {
      try { fn(); } catch { }
    }
    onHide([from, docSeq], true);
  }, { capture: true });
  window.addEventListener("online", () => {
    if (!unloading) v2?.retry(true);
  });
  document.addEventListener("visibilitychange", () => {
    if (unloading) return;
    const visNow = tabVisible();
    fg = fgReduce(fg, { type: visNow ? "visible" : "hidden", at: nowMs() });
    vis();
    if (!visNow) {
      stopFlushTimer();
      onHide(null, false);
    } else {
      startFlushTimer();
      v2?.retry(false);
    }
  }, { capture: true });
}
