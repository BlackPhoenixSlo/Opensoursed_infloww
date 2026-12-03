import { RelayError } from "@/lib/relay";
import { perfDelivered, perfError, perfLog, perfOpId } from "@/lib/perfLog";

export const SEND_KIND = "chat.send";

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

export function startSendPerf(accountId: string, hasMedia: boolean, retry = false): SendPerf {
  const p: SendPerf = { opId: "", accountId, hasMedia, startedAt: Date.now(), postAt: null };
  bestEffort(() => {
    p.opId = perfOpId(SEND_KIND);
    perfLog(p.opId, SEND_KIND, "requested", { accountId, hasMedia, retry });
  });
  return p;
}

export function markSendPosting(p: SendPerf): void {
  p.postAt = Date.now();
}

function timings(p: SendPerf): Record<string, unknown> {
  const now = Date.now();
  return {
    accountId: p.accountId,
    hasMedia: p.hasMedia,
    uploadWaitMs: (p.postAt ?? now) - p.startedAt,
    postMs: p.postAt == null ? null : now - p.postAt,
    totalMs: now - p.startedAt,
  };
}

export function sendPerfDelivered(p: SendPerf): void {
  bestEffort(() => perfDelivered(p.opId, SEND_KIND, timings(p)));
}

export function sendPerfFailed(p: SendPerf, outcome: SendPerfOutcome, status?: number): void {
  bestEffort(() => perfError(p.opId, SEND_KIND, { ...timings(p), outcome, ...(status != null ? { status } : {}) }));
}

export function classifySendError(err: unknown, gatewayDown: boolean): { outcome: SendPerfOutcome; status?: number } {
  if (err instanceof RelayError) {
    return { outcome: gatewayDown ? "updating" : "rejected", status: err.status };
  }
  return { outcome: "transport" };
}
