import { readFailure, type LacksCode, type NotBuiltCode } from "@/lib/fanvueReads";

export type ReadState<D = unknown> =
  | { kind: "loading" }
  | { kind: "empty" }
  | { kind: "ready"; data: D }
  | { kind: "failed" }
  | { kind: "lacks"; reason: LacksCode }
  | { kind: "not_wired"; reason: NotBuiltCode }
  | { kind: "reauth" };

export function fanvueReadState<D>(q: { isPending: boolean; error: unknown; data: D | undefined }, isEmpty?: (d: D) => boolean): ReadState<D> {
  if (q.isPending) return { kind: "loading" };
  if (q.error) {
    const f = readFailure(q.error);
    return f.kind === "lacks" || f.kind === "not_wired" ? f : f.kind === "relink" ? { kind: "reauth" } : { kind: "failed" };
  }
  return q.data === undefined || isEmpty?.(q.data) ? { kind: "empty" } : { kind: "ready", data: q.data };
}
