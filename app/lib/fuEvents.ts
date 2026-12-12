import { nowMs, perfLog, perfOpId } from "@/lib/perfLog";

export type FuSurface = "fu_panel" | "fm_strip" | "suggest";
export type FuOutcome = "ok" | "empty" | "error";
export type FuAction = "copied" | "inserted" | "sent" | "regenerated" | "closed";

export function fuStatus(e: unknown): number {
  const s = (e as { status?: unknown } | null)?.status;
  return typeof s === "number" && Number.isSafeInteger(s) ? s : 0;
}

export function fuGenerated(surface: FuSurface, accountId: string, startedAt: number,
  r: { outcome: FuOutcome; status: number; options: number }): void {
  try {
    perfLog(perfOpId("fu.generate"), "fu.generate", "done", {
      accountId, surface, outcome: r.outcome, status: r.status, options: r.options,
      ms: Math.max(0, Math.round(nowMs() - startedAt)),
    });
  } catch { }
}

export function fuUsed(surface: FuSurface, accountId: string, action: FuAction): void {
  try {
    perfLog(perfOpId("fu.use"), "fu.use", "done", { accountId, surface, action });
  } catch { }
}
