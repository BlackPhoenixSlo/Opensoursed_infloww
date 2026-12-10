"use client";

import { cellMode } from "@/lib/cellFlag";
import { currentCellMap, onCellMap } from "@/lib/cellMap";
import { perfActor } from "@/lib/perfIdentity";
import { perfKindOk, perfMeta, perfPhaseOk } from "@/lib/perfKinds";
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
}

export interface PerfTabContext {
  tabId: string;
  parentTabId: string | null;
  tabOpenedAt: number;
  isRootTab: boolean;
}

const BUFFER_MAX = 500;
const buffer: PerfEvent[] = [];
const subs = new Set<(e: PerfEvent) => void>();
const firstSeenByOp = new Map<string, number>();
const lastSeenByOp = new Map<string, number>();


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

function consoleOn(): boolean {
  try { return window.localStorage.getItem(CONSOLE_KEY) != null; } catch { return false; }
}


function emit(evt: PerfEvent, actor?: string | null): void {
  if (!perfPhaseOk(evt.phase) || !perfKindOk(evt.kind)) return;
  if (evt.tabId == null) evt.tabId = TAB_CTX.tabId;
  evt.meta = perfMeta(evt.kind, { ...evt.meta, docId: DOC_ID, seq: docSeq++ });
  queueForIngest({ ...evt, meta: evt.meta && { ...evt.meta } }, actor);
  buffer.push(evt);
  if (buffer.length > BUFFER_MAX) buffer.splice(0, buffer.length - BUFFER_MAX);

  const first = firstSeenByOp.get(evt.opId);
  const last = lastSeenByOp.get(evt.opId);
  if (first == null) firstSeenByOp.set(evt.opId, evt.ts);
  lastSeenByOp.set(evt.opId, evt.ts);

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
}

function nowMs(): number {
  if (typeof performance !== "undefined" && typeof performance.now === "function") {
    const origin = (performance as Performance & { timeOrigin?: number }).timeOrigin;
    if (typeof origin === "number") return origin + performance.now();
  }
  return Date.now();
}

let opCounter = 0;
export function perfOpId(scope: string): string {
  opCounter += 1;
  return `${scope}:${opCounter}:${Math.random().toString(36).slice(2, 6)}`;
}

export function perfLog(
  opId: string,
  kind: string,
  phase: PerfPhase,
  meta?: Record<string, unknown>,
): void {
  emit({ opId, kind, phase, ts: nowMs(), meta });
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
const pendingPaint = new Map<string, { opId: string; painted: boolean }>();

export function perfPaintPending(key: string, opId: string): void {
  if (pendingPaint.size >= PAINT_PENDING_MAX) {
    const oldest = pendingPaint.keys().next();
    if (!oldest.done) pendingPaint.delete(oldest.value);
  }
  pendingPaint.set(key, { opId, painted: false });
}

export function perfPaintOnce(
  key: string,
  kind: string,
  meta?: Record<string, unknown>,
): void {
  const entry = pendingPaint.get(key);
  if (!entry || entry.painted) return;
  entry.painted = true;
  perfPainted(entry.opId, kind, meta);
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

export function perfBoot(): void {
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
let slowObserver: PerformanceObserver | null = null;

type EventTiming = PerformanceEntry & { interactionId?: number; target?: Node | null };

function recordSlow(entries: EventTiming[]): void {
  for (const e of entries) {
    const actor = perfActor();
    if (actor !== slowActor) {
      drainSlowInteractions();
      slowActor = actor;
    }
    slow = slowReduce(slow, { type: "entry", id: e.interactionId ?? 0, name: slowName(e.target ?? null), duration: e.duration });
  }
}

function watchSlowInteractions(): void {
  if (typeof PerformanceObserver !== "function" || !PerformanceObserver.supportedEntryTypes?.includes("event")) return;
  try {
    slowObserver = new PerformanceObserver((list) => recordSlow(list.getEntries() as EventTiming[]));
    slowObserver.observe({ type: "event", durationThreshold: SLOW_MS, buffered: true } as PerformanceObserverInit);
  } catch { }
}

function drainSlowInteractions(): void {
  const counts = slow.counts;
  slow = slowReduce(slow, { type: "drain" });
  for (const [name, count] of Object.entries(counts)) {
    emit({
      opId: perfOpId("interaction.slow"),
      kind: "interaction.slow",
      phase: "done",
      ts: nowMs(),
      meta: name ? { name, count } : { count },
    }, slowActor);
  }
}


const INGEST_URL = "/admin/perflog/ingest";
const FLUSH_INTERVAL_MS = 10_000;
const FLUSH_MAX = 50;
const POST_MAX = 500;
const PENDING_MAX = 5000;
const KEEPALIVE_CHUNK_BYTES = 60_000;
const KEEPALIVE_BUDGET_BYTES = 65_536;
type Pending = { actor: string | null; evt: PerfEvent };
type Chunk = { actor: string | null; items: Pending[]; body: string; bytes: number };
const pendingForIngest: Pending[] = [];
let heldForUrl = false;
let failing = false;
let inFlight = 0;
let keepaliveInFlight = 0;
const OP_ACTOR_MAX = 500;
const opActor = new Map<string, string | null>();
let flushTimer: ReturnType<typeof setInterval> | null = null;
const ingestDisabled =
  typeof window !== "undefined" &&
  Boolean((window as Window & { __perfLogNoIngest?: boolean }).__perfLogNoIngest);

export function perfIngestOff(): boolean {
  return ingestDisabled;
}

function wireEvent(e: PerfEvent): string {
  return JSON.stringify({
    opId: e.opId,
    kind: e.kind,
    phase: e.phase,
    ts: e.ts,
    tabId: e.tabId ?? TAB_CTX.tabId,
    meta: perfMeta(e.kind, e.meta),
  });
}

function ingestBody(actor: string | null, parts: string[]): string {
  const head = JSON.stringify({ tabId: TAB_CTX.tabId, parentTabId: TAB_CTX.parentTabId, actor, events: [] });
  return `${head.slice(0, -2)}${parts.join(",")}]}`;
}

const utf8 = typeof TextEncoder === "function" ? new TextEncoder() : null;
function byteLen(s: string): number {
  return utf8 ? utf8.encode(s).length : s.length * 3;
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
    let items: Pending[] = [];
    let parts: string[] = [];
    let size = head;
    const close = () => {
      out.push({ actor, items, body: ingestBody(actor, parts), bytes: size });
      items = [];
      parts = [];
      size = head;
    };
    for (const p of group) {
      const part = wireEvent(p.evt);
      const n = byteLen(part);
      if (parts.length > 0 && (parts.length >= POST_MAX || size + n + 1 > maxBytes)) close();
      size += n + (parts.length > 0 ? 1 : 0);
      items.push(p);
      parts.push(part);
    }
    if (parts.length > 0) close();
  }
  return out;
}

function capPending(): void {
  if (pendingForIngest.length > PENDING_MAX) pendingForIngest.splice(0, pendingForIngest.length - PENDING_MAX);
}

function requeue(items: Pending[]): void {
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
    }, () => {
      settle();
      failing = true;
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
  if (unload && slowObserver) {
    try { recordSlow(slowObserver.takeRecords() as EventTiming[]); } catch { }
  }
  drainSlowInteractions();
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
    else if (keepaliveFits(c)) post(url, c, true);
    else if (unload) left.push(...c.items);
    else post(url, c, false);
  }
  pendingForIngest.unshift(...left);
  capPending();
}

function ingestUrl(): string | null {
  if (!cellMode()) return INGEST_URL;
  const control = currentCellMap()?.control;
  return control ? `${INGEST_URL}?cell=${encodeURIComponent(control)}` : null;
}

function actorOfFirstPhase(evt: PerfEvent): string | null {
  let actor = opActor.get(evt.opId);
  if (actor === undefined) {
    actor = perfActor();
    if (opActor.size >= OP_ACTOR_MAX) opActor.delete(opActor.keys().next().value as string);
    opActor.set(evt.opId, actor);
  }
  if (evt.phase === "painted" || evt.phase === "error" || evt.phase === "done") opActor.delete(evt.opId);
  return actor;
}

function queueForIngest(evt: PerfEvent, actor?: string | null): void {
  if (ingestDisabled) return;
  pendingForIngest.push({ actor: actor === undefined ? actorOfFirstPhase(evt) : actor, evt });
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
    ts: TAB_CTX.tabOpenedAt,
    tabId: TAB_CTX.tabId,
    meta: {
      tabId: TAB_CTX.tabId,
      parentTabId: TAB_CTX.parentTabId,
      isRootTab: TAB_CTX.isRootTab,
      route: window.location.pathname,
      ...navMeta,
    },
  });

  if (flushTimer == null) {
    flushTimer = setInterval(() => flushNow(), FLUSH_INTERVAL_MS);
  }

  fg = fgInit(tabVisible(), nowMs());
  watchSlowInteractions();
  onCellMap(() => { if (heldForUrl && ingestUrl()) flushNow(); });

  window.addEventListener("pagehide", () => flushNow(true), { capture: true });
  document.addEventListener("visibilitychange", () => {
    fg = fgReduce(fg, { type: tabVisible() ? "visible" : "hidden", at: nowMs() });
    if (document.visibilityState === "hidden") flushNow(true);
  }, { capture: true });
}
