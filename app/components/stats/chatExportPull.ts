import type { ChatExportRow, ChatPullResult, ChatPullStatus, ChatThreadMsg, ChatThreadPage } from "@/hooks/useStats";
import { fanLabel, type ExportThread, type SkippedChat } from "@/components/stats/chatExportFormat";
import type { FanId } from "@/lib/fanId";

import { RelayError } from "@/lib/relay";
import { abortable } from "@/lib/screenBundle";

export const PULL_TIMEOUT_MS = 30 * 60 * 1000;
export const MAX_POLL_ERRORS = 5;

export const SKIP_REASON = {
  gone: "deleted OnlyFans account",
  error: "could not pull the full chat",
  rate_limited: "OnlyFans is busy, try again later",
  missing: "chat no longer found",
  lost: "pull lost, retry",
  timeout: "still pulling — export again later",
  queue_full: "queue full, try again later",
  not_found: "not found",
  empty: "no messages in the transcript",
  session_expired: "OnlyFans session expired, reconnect the Creator",
  read: "could not read the stored chat",
} as const;

export const PULL_NOTE: Record<Exclude<ChatPullResult, "complete" | "gone">, string> = {
  stalled: "Full chat could not be pulled within the limit. Showing what we have.",
  empty: "No messages in the transcript.",
  session_expired: SKIP_REASON.session_expired + ".",
  rate_limited: "OnlyFans is busy, try again later. Showing what we have.",
  error: "Could not pull the full chat. Showing what we have.",
};

export const RETRYABLE = new Set<ChatPullResult | null>(["rate_limited", "error"]);

export interface ExportDeps {
  start: (fanIds: FanId[], signal: AbortSignal) => Promise<unknown>;
  statuses: (fanIds: FanId[], signal: AbortSignal) => Promise<{ statuses: ChatPullStatus[] }>;
  page: (row: ChatExportRow, after: string | null, signal?: AbortSignal) => Promise<ChatThreadPage>;
  wait: (signal: AbortSignal) => Promise<void>;
  pulling: (settled: number, current: string) => void;
  step: (done: number, row: ChatExportRow) => void;
}

export type ExportResult = { threads: ExportThread[]; skipped: SkippedChat[] };

const key = (id: FanId) => String(id);

function skipReason(status: ChatPullStatus | undefined): string | null {
  switch (status?.pull_result) {
    case "gone": return SKIP_REASON.gone;
    case "empty": return SKIP_REASON.empty;
    case "rate_limited": return SKIP_REASON.rate_limited;
    case "session_expired": return SKIP_REASON.session_expired;
    case "complete": case "stalled": return null;
    case "error": return SKIP_REASON.error;
    default: return status ? SKIP_REASON.lost : SKIP_REASON.missing;
  }
}

export function fansNeedingPull(rows: ChatExportRow[]): FanId[] {
  return rows.filter((row) => !row.history_complete).map((row) => row.fan_id);
}

async function pullReasons(
  picks: { rank: number; row: ChatExportRow }[], deps: ExportDeps,
  need: FanId[], timeoutMs: number, signal?: AbortSignal,
): Promise<Map<string, string | null>> {
  const reasons = new Map<string, string | null>();
  const timeout = new AbortController();
  const timer = setTimeout(() => timeout.abort(), timeoutMs);
  const pollSignal = signal ? AbortSignal.any([signal, timeout.signal]) : timeout.signal;
  let waiting = need;
  try {
    try {
      await abortable(deps.start(need, pollSignal), pollSignal);
    } catch (error) {
      signal?.throwIfAborted();
      const status = error instanceof RelayError ? error.status : undefined;
      const reason = timeout.signal.aborted ? SKIP_REASON.timeout
        : status === 409 ? SKIP_REASON.queue_full
        : status === 404 ? SKIP_REASON.not_found
        : SKIP_REASON.error;
      for (const id of need) reasons.set(key(id), reason);
      return reasons;
    }
    try {
      for (let errors = 0; waiting.length && errors < MAX_POLL_ERRORS;) {
        let statuses: ChatPullStatus[] | undefined;
        try {
          ({ statuses } = await abortable(deps.statuses(waiting, pollSignal), pollSignal));
          errors = 0;
        } catch {
          pollSignal.throwIfAborted();
          errors++;
        }
        if (statuses) {
          const byId = new Map(statuses.map((status) => [key(status.fan_id), status]));
          waiting = waiting.filter((id) => {
            const status = byId.get(key(id));
            if (status?.pull && status.pull_result !== "gone") return true;
            reasons.set(key(id), skipReason(status));
            return false;
          });
          const busy = waiting.find((id) => byId.get(key(id))?.pull === "running");
          const current = busy === undefined ? undefined : picks.find(({ row }) => key(row.fan_id) === key(busy));
          deps.pulling(need.length - waiting.length, current ? fanLabel(current.row) : "");
        }
        if (waiting.length && errors < MAX_POLL_ERRORS) await abortable(deps.wait(pollSignal), pollSignal);
      }
    } catch {
      signal?.throwIfAborted();
    }
    const reason = timeout.signal.aborted ? SKIP_REASON.timeout : SKIP_REASON.error;
    for (const id of waiting) reasons.set(key(id), reason);
    return reasons;
  } finally {
    clearTimeout(timer);
  }
}

export async function gatherThreads(
  picks: { rank: number; row: ChatExportRow }[], deps: ExportDeps,
  options: { need: FanId[]; signal?: AbortSignal; timeoutMs?: number },
): Promise<ExportResult> {
  const { signal, need, timeoutMs = PULL_TIMEOUT_MS } = options;
  signal?.throwIfAborted();
  const reasons = need.length ? await pullReasons(picks, deps, need, timeoutMs, signal) : undefined;

  const threads: ExportThread[] = [];
  const skipped: SkippedChat[] = [];
  for (const { rank, row } of picks) {
    signal?.throwIfAborted();
    const reason = reasons?.get(key(row.fan_id));
    if (reason) {
      skipped.push({ rank, row, reason });
      continue;
    }
    deps.step(threads.length + skipped.length, row);
    try {
      const messages: ChatThreadMsg[] = [];
      let after: string | null = null;
      let complete = false;
      do {
        const p: ChatThreadPage = await abortable(deps.page(row, after, signal), signal);
        messages.push(...p.messages);
        complete = p.history_complete;
        after = p.next;
      } while (after);
      if (messages.length) {
        const first_at = messages[0].at;
        const last_at = messages[messages.length - 1].at;
        threads.push({ rank, row: { ...row, msgs: messages.length, first_at, last_at }, messages, complete });
      } else {
        skipped.push({ rank, row, reason: SKIP_REASON.empty });
      }
    } catch {
      signal?.throwIfAborted();
      skipped.push({ rank, row, reason: SKIP_REASON.read });
    }
  }
  return { threads, skipped };
}
