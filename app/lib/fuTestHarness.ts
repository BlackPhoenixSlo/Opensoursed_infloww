import { perfLogSubscribe, type PerfEvent } from "@/lib/perfLog";

export function captureFu() {
  const rows: PerfEvent[] = [];
  const stop = perfLogSubscribe((e) => { if (e.kind.startsWith("fu.")) rows.push(e); });
  const view = () => rows.map(({ kind, meta = {} }) => {
    const { docId, seq, ms, ...rest } = meta;
    void docId; void seq;
    return { kind, ...rest, ...(kind === "fu.generate" ? { msOk: typeof ms === "number" && ms >= 0 } : {}) };
  });
  return { rows, view, stop };
}
