import { nowMs, perfLog, perfOpId } from "@/lib/perfLog";
import { RelayError } from "@/lib/relay";

export type FuSurface = "fu_panel" | "fm_strip" | "suggest";
export type FuOutcome = "ok" | "empty" | "error";
export type FuAction = "copied" | "inserted" | "sent" | "regenerated" | "closed";

function fuGenerated(surface: FuSurface, accountId: string, startedAt: number,
  r: { outcome: FuOutcome; status: number; options: number }): void {
  try {
    perfLog(perfOpId("fu.generate"), "fu.generate", "done", {
      accountId, surface, outcome: r.outcome, status: r.status, options: r.options,
      ms: Math.max(0, Math.round(nowMs() - startedAt)),
    });
  } catch { }
}

export async function trackFu<T>(surface: FuSurface, accountId: string, call: () => Promise<T>,
  count: (r: T) => number): Promise<T> {
  const at = nowMs();
  let r: T;
  try {
    r = await call();
  } catch (e) {
    fuGenerated(surface, accountId, at, { outcome: "error", status: e instanceof RelayError ? e.status : 0, options: 0 });
    throw e;
  }
  const n = count(r);
  fuGenerated(surface, accountId, at, { outcome: n > 0 ? "ok" : "empty", status: 200, options: n });
  return r;
}

export function fuUsed(surface: FuSurface, accountId: string, action: FuAction): void {
  try {
    perfLog(perfOpId("fu.use"), "fu.use", "done", { accountId, surface, action });
  } catch { }
}
