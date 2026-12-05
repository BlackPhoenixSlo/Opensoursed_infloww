import type { ChatExportRow, ChatPullResult, ChatThreadMsg, ChatThreadPage } from "@/hooks/useStats";
import { fanLabel, type ExportThread, type SkippedChat } from "@/components/stats/chatExportFormat";
import type { FanId } from "@/lib/fanId";

export const MAX_POLL_ERRORS = 5;

export const SKIP_REASON = {
  gone: "deleted OnlyFans account",
  error: "could not pull the full chat",
  rate_limited: "OnlyFans is busy, try again later",
  read: "could not read the stored chat",
} as const;

export const PULL_NOTE: Record<Exclude<ChatPullResult, "complete" | "gone">, string> = {
  stalled: "OnlyFans gave no older messages; showing what we have.",
  rate_limited: "OnlyFans is busy, try again later. Showing what we have.",
  error: "Could not pull the full chat. Showing what we have.",
};

export interface ExportDeps {
  start: (fanIds: FanId[]) => Promise<unknown>;
  rows: (fanIds: FanId[]) => Promise<{ rows: ChatExportRow[]; gone: FanId[] }>;
  page: (row: ChatExportRow, after: string | null) => Promise<ChatThreadPage>;
  wait: () => Promise<void>;
  pulling: (settled: number, current: string) => void;
  step: (done: number, row: ChatExportRow) => void;
}

export type ExportResult = { threads: ExportThread[]; skipped: SkippedChat[] };

const key = (id: FanId) => String(id);

function skipReason(row: ChatExportRow, pulled: boolean, startFailed: boolean): string | null {
  if (!pulled) return null;
  if (startFailed) return SKIP_REASON.error;
  switch (row.pull_result) {
    case "gone": return SKIP_REASON.gone;
    case "rate_limited": return SKIP_REASON.rate_limited;
    case "complete": case "stalled": return null;
    default: return SKIP_REASON.error;
  }
}

export async function gatherThreads(picks: { rank: number; row: ChatExportRow }[], deps: ExportDeps): Promise<ExportResult> {
  const ids = picks.map((p) => p.row.fan_id);
  const need = new Set(picks.filter((p) => !p.row.history_complete).map((p) => key(p.row.fan_id)));
  const fresh = new Map<string, ChatExportRow>();
  const gone = new Set<string>();
  let startFailed = false;
  if (need.size) {
    try {
      await deps.start(picks.filter((p) => need.has(key(p.row.fan_id))).map((p) => p.row.fan_id));
    } catch {
      startFailed = true;
    }
    for (let errors = 0, polled = false; !startFailed && errors < MAX_POLL_ERRORS;) {
      try {
        const r = await deps.rows(ids);
        errors = 0;
        polled = true;
        for (const row of r.rows) fresh.set(key(row.fan_id), row);
        for (const id of r.gone) gone.add(key(id));
      } catch {
        errors++;
      }
      const waiting = [...need].filter((id) => !gone.has(id) && !!fresh.get(id)?.pull);
      const busy = waiting.map((id) => fresh.get(id)!).find((r) => r.pull === "running");
      deps.pulling(need.size - waiting.length, busy ? fanLabel(busy) : "");
      if (polled && !waiting.length) break;
      await deps.wait();
    }
  }

  const threads: ExportThread[] = [];
  const skipped: SkippedChat[] = [];
  for (const { rank, row: picked } of picks) {
    const id = key(picked.fan_id);
    const row = fresh.get(id) ?? picked;
    const reason = gone.has(id) ? SKIP_REASON.gone : skipReason(row, need.has(id), startFailed);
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
        const p = await deps.page(row, after);
        messages.push(...p.messages);
        complete = p.history_complete;
        after = p.next;
      } while (after);
      threads.push({ rank, row, messages, complete });
    } catch {
      skipped.push({ rank, row, reason: SKIP_REASON.read });
    }
  }
  return { threads, skipped };
}
