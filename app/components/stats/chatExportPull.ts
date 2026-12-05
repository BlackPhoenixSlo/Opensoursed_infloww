import type { ChatExportRow, ChatThreadMsg, ChatThreadPage, RescrapeResp } from "@/hooks/useStats";
import { fanLabel, type ExportThread } from "@/components/stats/chatExportFormat";
import { RelayError } from "@/lib/relay";

export const MAX_PULLS = 6;

export type PullOutcome = { kind: "complete" } | { kind: "stalled" } | { kind: "error"; reason: string };

function reasonOf(e: unknown): string {
  if (e instanceof RelayError && e.status === 429) return "rate limited, try again later";
  if (e instanceof Error) return e.message || "request failed";
  return String(e);
}

// Re-join a pending pull at once: the relay forgets a finished pull, so after a pause the next call starts a new OF walk.
export async function pullFullHistory(
  post: () => Promise<RescrapeResp>, alive: () => boolean = () => true,
): Promise<PullOutcome> {
  for (let n = 0; n < MAX_PULLS && alive(); n++) {
    let r: RescrapeResp;
    try {
      r = await post();
    } catch (e) {
      return { kind: "error", reason: reasonOf(e) };
    }
    if (r.status === "complete") return { kind: "complete" };
    if (r.error) return { kind: "error", reason: /429|rate/i.test(r.error) ? "rate limited, try again later" : r.error };
    if (r.status === "partial" && !r.inserted) return { kind: "stalled" };
  }
  return { kind: "stalled" };
}

export interface ExportDeps {
  pull: (row: ChatExportRow) => Promise<PullOutcome>;
  refresh: (row: ChatExportRow) => Promise<ChatExportRow | null>;
  page: (row: ChatExportRow, after: string | null) => Promise<ChatThreadPage>;
  step: (done: number, row: ChatExportRow) => void;
}

export type ExportResult = { threads: ExportThread[]; stopped: string | null };

export async function gatherThreads(rows: { rank: number; row: ChatExportRow }[], deps: ExportDeps): Promise<ExportResult> {
  const threads: ExportThread[] = [];
  for (const { rank, row: picked } of rows) {
    let row = picked;
    deps.step(threads.length, row);
    try {
      if (!row.history_complete) {
        const out = await deps.pull(row);
        if (out.kind === "error") return { threads, stopped: `pulling ${fanLabel(row)}'s chat failed (${out.reason})` };
        row = (await deps.refresh(row)) ?? row;
      }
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
    } catch (e) {
      return { threads, stopped: reasonOf(e) };
    }
  }
  return { threads, stopped: null };
}
