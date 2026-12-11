"use client";

import { cellMode } from "@/lib/cellFlag";
import { currentCellMap, onCellMap } from "@/lib/cellMap";
import { onPerfIdentity, perfActor, perfPrincipal } from "@/lib/perfIdentity";
import { perfKindOk, perfMeta, perfPhaseOk } from "@/lib/perfKinds";
import { CAPPED_KINDS, createObservers, type EventEntry, rollingCap } from "@/lib/perfObservers";
import { takeReloadCause, uaFamily } from "@/lib/reloadCause";
import {
  byteLen, CHUNK_BYTES, CHUNK_EVENTS, type ChunkEnv, createPerfOutbox, eventBytes, eventId, idbStore, jitterMs, packChunks,
  type SendResult,
} from "@/lib/perfOutbox";
import { type FgState, fgInit, fgMsAt, fgReduce, slowInit, slowName, slowReduce } from "@/lib/perfSignals";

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

function emit(evt: PerfEvent, actor?: string | null): PerfEvent | null {
  if (!perfPhaseOk(evt.phase) || !perfKindOk(evt.kind)) return null;
  if (CAPPED_KINDS.has(evt.kind) && !observerCap(evt.ts)) return null;
  if (evt.tabId == null) evt.tabId = TAB_CTX.tabId;
  Object.assign(evt, envelope(evt.meta));
  delete evt.accountId;
  evt.meta = perfMeta(evt.kind, { ...evt.meta, docId: DOC_ID, seq: docSeq++ });
  if (evt.meta?.accountId != null) evt.accountId = String(evt.meta.accountId);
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
  emit({ opId, kind, phase, ts, meta });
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

function recordSlow(entries: EventEntry[]): void {
  for (const e of entries) {
    const actor = perfActor();
    if (actor !== slowActor) {
      drainSlowInteractions();
      slowActor = actor;
    }
    slow = slowReduce(slow, { type: "entry", id: e.interactionId ?? 0, name: slowName(e.target ?? null), duration: e.duration });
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
});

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
const STATS_EVERY_MS = 60_000;
const APP_VERSION = /^[0-9a-z]{8}$/;
export const LEGACY_DROPS: Record<string, readonly string[]> = {
  tab: ["reloadCause", "ua"], "chat.list": ["status"], "chat.messages": [],
  "chat.open": ["warm", "warmedBy", "inputDelayMs"],
  "chat.send": [
    "confirmed", "rid", "holdMs", "queueMs", "preIdbMs", "netMs", "postIdbMs", "reconcileMs", "path", "inputDelayMs",
    "heapUsedMb", "heapLimitMb",
  ],
  "interaction.slow": [], "vault.open": ["rid"], "vault.lists": [], "vault.media": [],
  "wall.media": [], "wait.inbox.grey": [],
};
const V2_OP_ID = /^([a-z][a-z0-9_.]{0,63}):\d{1,12}:[a-z0-9]{0,4}$/;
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
let capturing = true;
let v2FromSeq: number | null = null;
let lastStatsAt = -Infinity;
let lastPrincipal: string | null = null;
let storage: "idb" | "memory" = "memory";
let unloadSentSeq = -1;
const counts = { lost: 0, rejected: 0, droppedPrincipal: 0 };
let outbox: ReturnType<typeof createPerfOutbox> | null = null;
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

function placedCell(accountId: string | undefined): string | undefined {
  if (accountId == null) return undefined;
  const cell = currentCellMap()?.accounts.find((a) => a.account_id === accountId)?.cell;
  return cell && CELL.test(cell) ? cell : undefined;
}

function v2Event(e: PerfEvent): Record<string, unknown> {
  const meta = { ...e.meta };
  const seq = meta.seq;
  const rid = meta.rid;
  delete meta.docId;
  delete meta.seq;
  delete meta.rid;
  return {
    v: 2, kind: e.kind, opId: e.opId, phase: e.phase, ts: e.ts, seq, ...(typeof rid === "string" ? { rid } : {}),
    fgMs: e.fgMs, startMs: e.startMs, accountId: e.accountId, cell: e.cell ?? placedCell(e.accountId), trigger: e.trigger,
    ...(e.meta ? { meta } : {}),
  };
}

function pageEnv(): ChunkEnv {
  const app = process.env.NEXT_PUBLIC_BUILD_ID;
  return { parentTabId: TAB_CTX.parentTabId, ...(app && APP_VERSION.test(app) ? { appVersion: app } : {}) };
}

function v2Body(principal: string, events: readonly PerfEvent[], env: ChunkEnv = pageEnv()): string {
  const first = events[0];
  return JSON.stringify({
    tabId: first?.tabId ?? TAB_CTX.tabId,
    docId: typeof first?.meta?.docId === "string" ? first.meta.docId : DOC_ID,
    parentTabId: env.parentTabId ?? null,
    ...(env.appVersion && APP_VERSION.test(env.appVersion) ? { appVersion: env.appVersion } : {}),
    principal,
    sentAt: Date.now(),
    events: events.map(v2Event),
  });
}

function postV2(url: string, body: string, keepalive = false): Promise<SendResult> {
  return fetch(url, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body,
    keepalive,
    credentials: "same-origin",
    referrerPolicy: "no-referrer",
  }).then(async (r) => {
    const reply: SendResult = { status: r.status, body: await r.json().catch(() => undefined) };
    const after = Number(r.headers.get("Retry-After"));
    if (r.headers.has("Retry-After") && Number.isFinite(after) && after >= 0) reply.retryAfterMs = after * 1000;
    return reply;
  });
}

function noteReply(body: unknown): boolean {
  if (typeof body !== "object" || body === null || (body as { v?: unknown }).v !== 2) return false;
  const b = body as { rejected?: unknown; droppedPrincipal?: unknown; capture?: unknown };
  if (Number.isSafeInteger(b.rejected)) counts.rejected += b.rejected as number;
  if (Number.isSafeInteger(b.droppedPrincipal)) counts.droppedPrincipal += b.droppedPrincipal as number;
  setCapture(b.capture !== false);
  return true;
}

function setCapture(on: boolean): void {
  if (on === capturing) return;
  capturing = on;
  captureListeners.forEach((fn) => fn());
  if (on) {
    void outbox?.captureOn();
    if (!observersOff) observers.start();
    return;
  }
  pendingForIngest.length = 0;
  void outbox?.captureOff();
  observers.stop();
}

function sendV2(principal: string, events: PerfEvent[], env?: ChunkEnv): Promise<SendResult> {
  const url = ingestUrl();
  if (!url) heldForUrl = true;
  if (v2FromSeq === null || !url || typeof fetch !== "function") return Promise.resolve({ status: 0 });
  return postV2(url, v2Body(principal, events, env)).then((r) => {
    if (r.status === 200) noteReply(r.body);
    return r;
  });
}

function goV2(): void {
  if (v2FromSeq !== null) return;
  v2FromSeq = docSeq;
  pendingForIngest.length = 0;
  void outbox?.online();
}

function statsMeta(): Record<string, unknown> {
  const d = outbox?.state().drops;
  return {
    seqHigh: docSeq,
    drops: counts.lost + (d ? d.full + d.expired + d.principal : 0),
    rejected: counts.rejected,
    droppedPrincipal: counts.droppedPrincipal,
    ...(v2FromSeq != null ? { v2FromSeq } : {}),
    storage,
    ...observers.stats(),
  };
}

function captureStats(now: number): void {
  if (!outbox || now - lastStatsAt < STATS_EVERY_MS) return;
  const probe = v2FromSeq === null || !capturing;
  const principal = perfPrincipal();
  const url = ingestUrl();
  if (probe && (!principal || !url || typeof fetch !== "function")) return;
  lastStatsAt = now;
  const evt = emit({ opId: perfOpId("capture.stats"), kind: "capture.stats", phase: "done", ts: nowMs(), meta: statsMeta() });
  if (!probe || !evt || !principal || !url) return;
  postV2(url, v2Body(principal, [evt])).then((r) => {
    if (r.status === 200 && noteReply(r.body)) goV2();
  }, () => undefined);
}

const seqOf = (e: PerfEvent) => e.meta?.seq as number;

function sendOnUnload(url: string, principal: string, events: PerfEvent[]): void {
  if (events.length === 0) return;
  const body = v2Body(principal, events);
  const bytes = byteLen(body);
  if (keepaliveInFlight + bytes > KEEPALIVE_BUDGET_BYTES) return;
  keepaliveInFlight += bytes;
  const settle = () => { keepaliveInFlight -= bytes; };
  try {
    postV2(url, body, true).then(settle, settle);
    unloadSentSeq = Math.max(unloadSentSeq, ...events.map(seqOf));
  } catch {
    settle();
  }
}

function unloadSend(lead: [number, number] | null): void {
  const s = outbox?.state();
  const url = ingestUrl();
  if (!s || !url || s.principal === null || s.provisional || s.off || Date.now() < s.heldUntil) return;
  if (typeof fetch !== "function") return;
  const fresh = [...Object.values(s.chunks).flatMap((c) => c.events), ...s.pending]
    .filter((e) => e.meta?.docId === DOC_ID && seqOf(e) > unloadSentSeq)
    .sort((a, b) => seqOf(a) - seqOf(b));
  const first = (e: PerfEvent) => lead !== null && seqOf(e) >= lead[0] && seqOf(e) < lead[1];
  sendOnUnload(url, s.principal, fresh.filter(first));
  const room = Math.min(CHUNK_BYTES, KEEPALIVE_BUDGET_BYTES - keepaliveInFlight) - 1024;
  const [newest] = packChunks(fresh.filter((e) => !first(e)).reverse(), eventBytes, CHUNK_EVENTS, room);
  if (newest) sendOnUnload(url, s.principal, newest.reverse());
}

function onHide(lead: [number, number] | null = null): void {
  flushNow(true);
  if (!outbox) return;
  void outbox.hidden();
  if (v2FromSeq !== null && capturing) unloadSend(lead);
}

function retry(herd: boolean): void {
  if (v2FromSeq === null || !outbox) return;
  const wait = Math.max(0, outbox.state().retryAt - Date.now());
  if (!herd && wait === 0) void outbox.visible();
  else setTimeout(() => void outbox?.online(), jitterMs(Math.random(), wait));
}

function syncPrincipal(): void {
  const p = perfPrincipal();
  if (!p || p === lastPrincipal) return;
  lastPrincipal = p;
  void outbox?.setPrincipal(p, true);
}

function requeue(items: Pending[]): void {
  if (!capturing || v2FromSeq !== null) return;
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
      if (r.status === 200) outbox?.ack(c.items.map((p) => eventId(p.evt)));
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
  const legacy = v2FromSeq === null && legacyShape(evt);
  if (outbox && storable(evt, origin)) outbox.add([evt]);
  else if (outbox && !legacy) counts.lost += 1;
  if (!legacy) {
    if (v2FromSeq !== null && (outbox?.state().pending.length ?? 0) >= FLUSH_MAX) queueMicrotask(() => void outbox?.flush());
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

  if (!ingestDisabled) {
    const store = idbStore();
    storage = store ? "idb" : "memory";
    outbox = createPerfOutbox({ docId: DOC_ID, send: sendV2, store, env: pageEnv() });
  }

  emit({
    opId: TAB_CTX.tabId,
    kind: "tab",
    phase: "open",
    ts: nowMs(),
    tabId: TAB_CTX.tabId,
    meta: {
      isRootTab: TAB_CTX.isRootTab,
      route: window.location.pathname,
      ...navMeta,
      reloadCause: takeReloadCause(typeof navMeta.navType === "string" ? navMeta.navType : undefined),
      ua: uaFamily(navigator.userAgent),
    },
  });

  const vis = () => emit({
    opId: perfOpId("tab.vis"), kind: "tab.vis", phase: "done", ts: nowMs(), meta: { state: tabVisible() ? "visible" : "hidden" },
  });
  vis();

  if (flushTimer == null) {
    flushTimer = setInterval(() => {
      captureStats(Date.now());
      flushNow();
      if (v2FromSeq !== null) void outbox?.flush();
    }, FLUSH_INTERVAL_MS);
  }

  fg = fgInit(tabVisible(), nowMs());
  if (!observersOff) observers.start();
  onPerfIdentity(syncPrincipal);
  onCellMap(() => {
    if (!heldForUrl || !ingestUrl()) return;
    heldForUrl = false;
    flushNow();
    if (v2FromSeq !== null) void outbox?.online();
  });

  window.addEventListener("pagehide", () => {
    const from = docSeq;
    for (const fn of unloadHooks) {
      try { fn(); } catch { }
    }
    onHide([from, docSeq]);
  }, { capture: true });
  window.addEventListener("online", () => retry(true));
  document.addEventListener("visibilitychange", () => {
    fg = fgReduce(fg, { type: tabVisible() ? "visible" : "hidden", at: nowMs() });
    vis();
    if (document.visibilityState === "hidden") onHide();
    else retry(false);
  }, { capture: true });
}
