import REGISTRY from "@/lib/perfKinds.json";
import { RelayError, type RelayContext } from "@/lib/relay";
import {
  nowMs, perfError, perfLog, perfOpId, perfPaintOnce, perfPaintPending, perfPainted,
} from "@/lib/perfLog";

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
  bestEffort(() => {
    const age = clickedAt == null ? -1 : nowMs() - clickedAt;
    p.opId = perfOpId(SEND_KIND);
    if (age < 0) return perfLog(p.opId, SEND_KIND, "requested", { accountId, hasMedia, retry });
    p.startedAt -= age;
    perfLog(p.opId, SEND_KIND, "requested", { accountId, hasMedia, retry }, clickedAt);
  });
  if (p.opId && tempId != null) bestEffort(() => perfPaintPending(sendPaintKey(tempId), p.opId, { accountId }));
  return p;
}

export function sendPerfPainted(tempId: number): void {
  bestEffort(() => perfPaintOnce(sendPaintKey(tempId), SEND_KIND));
}

export function markSendPosting(p: SendPerf): void {
  p.postAt = Date.now();
}

function timings(p: SendPerf) {
  const now = Date.now();
  return {
    accountId: p.accountId,
    hasMedia: p.hasMedia,
    uploadWaitMs: (p.postAt ?? now) - p.startedAt,
    postMs: p.postAt == null ? null : now - p.postAt,
    totalMs: now - p.startedAt,
  };
}

export function sendPerfDone(p: SendPerf, rid?: string): void {
  bestEffort(() => {
    const t = timings(p);
    perfLog(p.opId, SEND_KIND, "done", { ...t, confirmed: true, ...spanRid(SEND_KIND, rid, false, t.postMs) });
  });
}

export function sendPerfFailed(
  p: SendPerf, outcome: SendPerfOutcome, status?: number, extra: { rid?: string; uncertain?: boolean } = {},
): void {
  bestEffort(() => {
    const meta = {
      ...timings(p), outcome, ...(status != null ? { status } : {}), ...spanRid(SEND_KIND, extra.rid, true, null),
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
