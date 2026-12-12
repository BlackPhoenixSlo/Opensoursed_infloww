import REGISTRY from "@/lib/perfKinds.json";
import { RelayError, type RelayContext } from "@/lib/relay";
import {
  nowMs, perfError, perfLog, perfOpId, perfPaintOnce, perfPaintPending, perfPainted,
} from "@/lib/perfLog";
import { heap } from "@/lib/chatterFacts";
import { takeNoted, type Upstream } from "@/lib/perfUpstream";

export const SEND_KIND = "chat.send";
const SCRIPTS_OPEN = "scripts.open";
const SCRIPTS_STEP = "scripts.step";
const BUDGET_MS: Record<string, number | null> = REGISTRY.budgetMs;

export type SendPerfOutcome = "cancelled" | "upload_failed" | "rejected" | "transport" | "updating";

export interface SendPerf {
  opId: string;
  accountId: string;
  hasMedia: boolean;
  startedAt: number;
  postAt: number | null;
  queueAt?: number;
  answerAt?: number;
  inputDelayMs?: number;
  handAt?: number;
  translateMs?: number;
  mediaFrom?: number;
  mediaTo?: number;
  queueOn?: "post" | "answer";
}

export function eventMs(timeStamp: number): number | undefined {
  if (!Number.isFinite(timeStamp) || timeStamp <= 0) return undefined;
  const origin = typeof performance === "undefined" ? undefined : performance.timeOrigin;
  return typeof origin === "number" ? origin + timeStamp : undefined;
}

const NOTE_KEEP = 16;
const NOTE_MAX_MS = 60_000;
type Notes = { inputDelayMs?: number; translateMs?: number };
const notes = new Map<number, Notes>();

function note(clickedAt: number, field: keyof Notes, ms: number, keepBad = false): void {
  bestEffort(() => {
    const ok = ms >= 0 && ms <= NOTE_MAX_MS;
    if (!ok && !keepBad) return;
    notes.set(clickedAt, { ...notes.get(clickedAt), [field]: ok ? ms : NaN });
    if (notes.size > NOTE_KEEP) notes.delete(notes.keys().next().value!);
  });
}

export function noteSendInput(clickedAt: number, timeStamp: number | undefined): void {
  bestEffort(() => {
    const at = timeStamp == null ? undefined : eventMs(timeStamp);
    note(clickedAt, "inputDelayMs", at == null ? NaN : clickedAt - at);
  });
}

export function noteSendTranslated(clickedAt: number | undefined, ms: number): void {
  if (clickedAt != null) note(clickedAt, "translateMs", ms, true);
}

const BUSY_KEEP = 64;
const longTasks: Array<{ at: number; end: number }> = [];
const sendEntries: Array<{ at: number; stallMs: number }> = [];
const SEND_URL = /\/api\/of\/v2\/chats\/[^/?]+\/messages(?:\?|$)/;
let watching = false;
let watchedSince: number | undefined;
let lostUntil = -Infinity;
let watchers: PerformanceObserver[] = [];
let drains: Array<() => void> = [];

const perfToDate = () => Date.now() - performance.now();

function observe(type: string, onEntry: (e: PerformanceEntry, off: number) => void): boolean {
  if (!PerformanceObserver.supportedEntryTypes?.includes(type)) return false;
  const take = (read: () => PerformanceEntryList) => bestEffort(() => {
    const off = perfToDate();
    for (const e of read()) onEntry(e, off);
  });
  const po = new PerformanceObserver((list) => take(() => list.getEntries()));
  po.observe({ type });
  watchers.push(po);
  drains.push(() => take(() => po.takeRecords()));
  return true;
}

export function watchSendPath(): void {
  if (watching) return;
  watching = true;
  bestEffort(() => {
    if (typeof PerformanceObserver !== "function") return;
    const busy = observe("longtask", (e, off) => {
      longTasks.push({ at: off + e.startTime, end: off + e.startTime + e.duration });
      if (longTasks.length > BUSY_KEEP) lostUntil = Math.max(lostUntil, longTasks.shift()!.end);
    });
    observe("resource", (e, off) => {
      const r = e as PerformanceResourceTiming;
      if (!SEND_URL.test(r.name) || r.name.includes("limit=") || !(r.requestStart > 0)) return;
      sendEntries.push({ at: off + r.startTime, stallMs: r.requestStart - r.startTime });
      if (sendEntries.length > NOTE_KEEP) sendEntries.shift();
    });
    if (busy) watchedSince = Date.now();
  });
}

export function resetSendPathWatch(): void {
  for (const po of watchers) po.disconnect();
  watchers = [];
  drains = [];
  watching = false;
  longTasks.length = 0;
  sendEntries.length = 0;
  watchedSince = undefined;
  lostUntil = -Infinity;
}

function busyMs(from: number, to: number): { busyMs?: number } {
  if (watchedSince == null || watchedSince > from || lostUntil > from || !(to >= from)) return {};
  let ms = 0;
  for (const t of longTasks) ms += Math.max(0, Math.min(t.end, to) - Math.max(t.at, from));
  return { busyMs: Math.round(ms) };
}

const STALL_MATCH_MS = 50;
function stallMs(postAt: number | null, answerAt: number | undefined): { stallMs?: number } {
  if (postAt == null || answerAt == null) return {};
  const near = sendEntries.filter((e) => Math.abs(e.at - postAt) <= STALL_MATCH_MS);
  const hit = near.sort((a, b) => Math.abs(a.at - postAt) - Math.abs(b.at - postAt))[0];
  return hit && hit.stallMs >= 0 && hit.stallMs <= answerAt - postAt ? { stallMs: Math.round(hit.stallMs) } : {};
}

function bestEffort(emit: () => void): void {
  try {
    emit();
  } catch {
    return;
  }
}

export function spanRid(kind: string, rid: string | undefined, failed: boolean, ms: number | null): { rid?: string } {
  const budget = BUDGET_MS[kind];
  return rid && (failed || (budget != null && ms != null && ms > budget)) ? { rid } : {};
}

export interface RidRead { rid?: string; ms: number; failed: boolean }
export type RidSink = (r: RidRead) => void;

export async function readWithRid<T>(sink: RidSink | undefined, ctx: RelayContext, read: () => Promise<T>): Promise<T> {
  if (!sink) return read();
  const at = nowMs();
  let failed = true;
  try {
    const value = await read();
    failed = false;
    return value;
  } finally {
    bestEffort(() => sink({ rid: ctx.rid, ms: nowMs() - at, failed }));
  }
}

export function worstRead(a: RidRead | null, b: RidRead): RidRead {
  if (!a) return b;
  if (a.failed !== b.failed) return a.failed ? a : b;
  return b.ms > a.ms ? b : a;
}

export function readRid(kind: string, r: RidRead | null): { rid?: string } {
  return r ? spanRid(kind, r.rid, r.failed, r.ms) : {};
}

const sendPaintKey = (tempId: number) => `${SEND_KIND}:${tempId}`;
export function startSendPerf(
  accountId: string, hasMedia: boolean, retry = false, tempId?: number, clickedAt?: number,
): SendPerf {
  const p: SendPerf = { opId: "", accountId, hasMedia, startedAt: Date.now(), postAt: null };
  if (clickedAt != null) {
    bestEffort(() => {
      const n = notes.get(clickedAt);
      notes.delete(clickedAt);
      p.inputDelayMs = n?.inputDelayMs;
      p.translateMs = n?.translateMs;
    });
  }
  bestEffort(() => {
    const age = clickedAt == null ? -1 : nowMs() - clickedAt;
    p.opId = perfOpId(SEND_KIND);
    if (age < 0) return perfLog(p.opId, SEND_KIND, "requested", { accountId, hasMedia, retry });
    p.handAt = p.startedAt;
    p.startedAt -= age;
    perfLog(p.opId, SEND_KIND, "requested", { accountId, hasMedia, retry }, clickedAt);
  });
  if (p.opId && tempId != null) bestEffort(() => perfPaintPending(sendPaintKey(tempId), p.opId, { accountId }));
  return p;
}

export function sendPerfPainted(tempId: number): void {
  bestEffort(() => perfPaintOnce(sendPaintKey(tempId), SEND_KIND));
}

export function markMediaWait(p: SendPerf, done: boolean): void {
  bestEffort(() => {
    if (done) p.mediaTo = Date.now();
    else p.mediaFrom = Date.now();
  });
}

export function markSendQueued(p: SendPerf): void {
  bestEffort(() => {
    p.queueAt = Date.now();
  });
}

export function markSendQueueOn(p: SendPerf, behind: "post" | "answer" | undefined): void {
  bestEffort(() => {
    p.queueOn = behind;
  });
}

export function markSendPosting(p: SendPerf): void {
  p.postAt = Date.now();
}

export function markSendAnswered(p: SendPerf): void {
  bestEffort(() => {
    if (p.postAt != null && p.answerAt == null) p.answerAt = Date.now();
  });
}

function slowHeap(totalMs: number): { heapUsedMb?: number; heapLimitMb?: number } {
  const budget = BUDGET_MS[SEND_KIND];
  return budget == null || totalMs <= budget ? {} : heap();
}

function span(name: string, from: number | null | undefined, to: number, totalMs: number): Record<string, number> {
  if (from == null) return {};
  const ms = to - from;
  return ms >= 0 && ms <= totalMs ? { [name]: ms } : {};
}

function preSplit(p: SendPerf, now: number, totalMs: number, added: number): Record<string, number> {
  const out: Record<string, number> = {};
  if (p.handAt != null) {
    const pre = p.handAt - p.startedAt;
    const tr = p.translateMs;
    if (tr != null && tr <= pre) out.translateMs = tr;
    if (tr == null || tr <= pre) Object.assign(out, span("checkMs", p.startedAt + (tr ?? 0), p.handAt, totalMs));
  }
  if (p.mediaFrom != null && (p.handAt == null || p.mediaFrom >= p.handAt)) {
    Object.assign(out, span("mediaWaitMs", p.mediaFrom, p.mediaTo ?? now, totalMs));
  }
  const handFrom = p.mediaFrom != null ? p.mediaTo : p.handAt;
  if (p.handAt != null && p.queueAt != null && handFrom != null && handFrom >= p.handAt) {
    Object.assign(out, span("handoffMs", handFrom, p.queueAt, totalMs));
  }
  const sum = Object.values(out).reduce((a, b) => a + b, added);
  return sum <= totalMs ? out : {};
}

function timings(p: SendPerf, now = Date.now(), done = false) {
  for (const drain of drains) drain();
  const totalMs = now - p.startedAt;
  const queue = span("queueMs", p.queueAt, p.postAt ?? now, totalMs);
  const net = p.postAt != null ? span("netMs", p.postAt, p.answerAt ?? now, totalMs) : {};
  return {
    accountId: p.accountId,
    hasMedia: p.hasMedia,
    uploadWaitMs: (p.postAt ?? now) - p.startedAt,
    postMs: p.postAt == null ? null : now - p.postAt,
    totalMs,
    ...queue,
    ...net,
    ...(done ? span("reconcileMs", p.answerAt, now, totalMs) : {}),
    ...(p.inputDelayMs != null ? { inputDelayMs: p.inputDelayMs } : {}),
    ...preSplit(p, now, totalMs, (queue.queueMs ?? 0) + (net.netMs ?? 0)),
    ...(p.queueOn && queue.queueMs != null ? { queueOn: p.queueOn } : {}),
    ...busyMs(p.startedAt, p.postAt ?? now),
    ...stallMs(p.postAt, p.answerAt),
    ...slowHeap(totalMs),
  };
}

function upstream(p: SendPerf): Partial<Upstream> {
  const up = p.opId ? takeNoted(p.opId) : null;
  if (up) delete up.rid;
  return up ?? {};
}

export function sendPerfDone(p: SendPerf, rid?: string): void {
  bestEffort(() => {
    const t = timings(p, Date.now(), true);
    perfLog(p.opId, SEND_KIND, "done", { ...t, ...upstream(p), confirmed: true, ...spanRid(SEND_KIND, rid, false, t.postMs) });
  });
}

export function sendPerfFailed(
  p: SendPerf, outcome: SendPerfOutcome, status?: number, extra: { rid?: string; uncertain?: boolean } = {},
): void {
  bestEffort(() => {
    const meta = {
      ...timings(p), ...upstream(p), outcome, ...(status != null ? { status } : {}), ...spanRid(SEND_KIND, extra.rid, true, null),
    };
    if (extra.uncertain) perfLog(p.opId, SEND_KIND, "done", { ...meta, confirmed: false });
    else perfError(p.opId, SEND_KIND, meta);
  });
}

export function classifySendError(err: unknown, gatewayDown: boolean): { outcome: SendPerfOutcome; status?: number } {
  if (err instanceof RelayError) {
    return { outcome: gatewayDown ? "updating" : "rejected", status: err.status };
  }
  return { outcome: "transport" };
}

export function startScriptsOpen(accountId: string): string | null {
  let id: string | null = null;
  bestEffort(() => {
    id = perfOpId(SCRIPTS_OPEN);
    perfLog(id, SCRIPTS_OPEN, "requested", { accountId });
  });
  return id;
}

export function scriptsOpenPainted(id: string, accountId: string, count: number, failed: boolean, read: RidRead | null): void {
  bestEffort(() => perfPainted(id, SCRIPTS_OPEN, { accountId, count, hadError: failed, ...readRid(SCRIPTS_OPEN, read) }));
}

export function scriptsStepPainted(accountId: string, clickedAt: number): void {
  bestEffort(() => {
    const id = perfOpId(SCRIPTS_STEP);
    perfLog(id, SCRIPTS_STEP, "requested", { accountId }, clickedAt);
    perfPainted(id, SCRIPTS_STEP, { accountId });
  });
}
