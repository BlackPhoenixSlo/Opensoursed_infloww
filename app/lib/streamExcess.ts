export const BASELINE_MS = 300_000;

type Sample = readonly [at: number, lag: number];

export interface LagState {
  firstPing: number | null;
  mins: readonly Sample[];
}

export type LagAction =
  | { type: "open" }
  | { type: "ping"; st: unknown; at: number }
  | { type: "frame"; sts: readonly unknown[]; at: number };

export interface Mark { replayed: boolean; excessMs: number | null }

export interface LagStep {
  state: LagState;
  marks: Mark[];
}

export type DmOutcome = "usable" | "na";

export interface Arrival { at: number; excessMs: number | null }

export function recvNow(): number {
  return performance.timeOrigin + performance.now();
}

const arrivals = new WeakMap<object, Arrival>();

export function setArrival(e: object, a: Arrival): void {
  arrivals.set(e, a);
}

export function arrivalOf(e: object): Arrival | undefined {
  return arrivals.get(e);
}

export function lagInit(): LagState {
  return { firstPing: null, mins: [] };
}

const stOf = (st: unknown): number | null => (typeof st === "number" && Number.isFinite(st) ? st : null);

function pushMonotoneMin(mins: readonly Sample[], at: number, lag: number): Sample[] {
  const floor = at - BASELINE_MS;
  const kept = mins.filter(([t]) => t >= floor);
  while (kept.length && kept[kept.length - 1][1] >= lag) kept.pop();
  kept.push([at, lag]);
  return kept;
}

export function lagReduce(state: LagState, action: LagAction): LagStep {
  if (action.type === "open") return { state: { ...state, firstPing: null }, marks: [] };
  if (action.type === "ping") {
    const st = stOf(action.st);
    if (st === null) return { state, marks: [] };
    return { state: { firstPing: state.firstPing ?? st, mins: pushMonotoneMin(state.mins, action.at, action.at - st) }, marks: [] };
  }
  const sts = action.sts.map(stOf);
  const live = (st: number | null): st is number => st !== null && state.firstPing !== null && st >= state.firstPing;
  const lags = sts.filter(live).map((st) => action.at - st);
  const mins = lags.length ? pushMonotoneMin(state.mins, action.at, Math.min(...lags)) : state.mins;
  const marks = sts.map((st): Mark => {
    if (st === null) return { replayed: false, excessMs: null };
    if (!live(st)) return { replayed: true, excessMs: null };
    return { replayed: false, excessMs: Math.round(action.at - st - mins[0][1]) };
  });
  return { state: { ...state, mins }, marks };
}

export function dmWatch(p: { visible: boolean; rowMoved: boolean; bubbleAdded: boolean }): { row: boolean; bubble: boolean } {
  return { row: p.visible && p.rowMoved, bubble: p.visible && p.bubbleAdded };
}

export function dmSettle(p: { hidden: boolean; rendered: boolean }): DmOutcome {
  return !p.hidden && p.rendered ? "usable" : "na";
}

export function dmMeta(accountId: string, outcome: DmOutcome, excessMs: number | null, paintMs: number): Record<string, unknown> {
  return {
    accountId, outcome,
    ...(excessMs !== null && { excessMs }),
    ...(outcome === "usable" && { paintMs: Math.round(paintMs) }),
  };
}
