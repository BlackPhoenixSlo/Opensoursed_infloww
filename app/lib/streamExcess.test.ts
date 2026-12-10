import { describe, expect, it } from "vitest";

import { BASELINE_MS, type LagAction, type LagState, dmMeta, dmSettle, dmWatch, lagInit, lagReduce } from "./streamExcess";

const T0 = 1_800_000_000_000;

function run(actions: LagAction[], from: LagState = lagInit()) {
  let s = from;
  const out: (number | null | "replayed")[] = [];
  for (const a of actions) {
    const step = lagReduce(s, a);
    s = step.state;
    for (const m of step.marks) out.push(m.replayed ? "replayed" : m.excessMs);
  }
  return { state: s, out };
}

const ping = (st: number, at = st): LagAction => ({ type: "ping", st, at });
const frame = (st: unknown, at: number): LagAction => ({ type: "frame", sts: [st], at });
const batch = (sts: unknown[], at: number): LagAction => ({ type: "frame", sts, at });

describe("lagReduce: per-stream 5-min min of (receive − __st)", () => {
  it.each<[string, LagAction[], (number | null | "replayed")[]]>([
    ["first frame after ping is its own baseline", [ping(T0, T0 + 40), frame(T0 + 10, T0 + 50)], [0]],
    ["slower frame shows the excess over the fastest", [ping(T0, T0 + 40), frame(T0 + 10, T0 + 340)], [290]],
    ["relay clock 1 s ahead: excess still ≥ 0", [ping(T0 + 1_000, T0 + 30), frame(T0 + 1_100, T0 + 130), frame(T0 + 1_200, T0 + 450)], [0, 220]],
    ["relay clock 1 s behind: same excess", [ping(T0 - 1_000, T0 + 30), frame(T0 - 900, T0 + 130), frame(T0 - 800, T0 + 450)], [0, 220]],
    ["frame missing __st → no excessMs", [ping(T0, T0 + 40), frame(undefined, T0 + 50)], [null]],
    ["non-numeric __st → no excessMs", [ping(T0, T0 + 40), frame("x", T0 + 50)], [null]],
    ["__st older than the connection's first ping → replayed", [ping(T0, T0 + 40), frame(T0 - 5_000, T0 + 41)], ["replayed"]],
    ["frame before any ping → replayed", [frame(T0, T0 + 40)], ["replayed"]],
    ["replayed frame is not a sample", [ping(T0, T0 + 900), frame(T0 - 1, T0), frame(T0 + 100, T0 + 1_000)], ["replayed", 0]],
    ["baseline forgets samples older than 5 min", [
      ping(T0, T0 + 20), frame(T0 + BASELINE_MS + 1_000, T0 + BASELINE_MS + 1_400),
    ], [0]],
    ["baseline keeps samples inside 5 min", [
      ping(T0, T0 + 20), frame(T0 + BASELINE_MS - 1_000, T0 + BASELINE_MS - 600),
    ], [380]],
    ["batch scores every member against the whole batch's fastest", [ping(T0, T0 + 500), batch([T0 + 100, T0 + 300], T0 + 400)], [200, 0]],
    ["batch order does not change the scores", [ping(T0, T0 + 500), batch([T0 + 300, T0 + 100], T0 + 400)], [0, 200]],
    ["batch mixes replayed, missing and live members", [ping(T0, T0 + 100), batch([T0 - 1, undefined, T0 + 10], T0 + 60)], ["replayed", null, 0]],
  ])("%s", (_, actions, want) => {
    expect(run(actions).out).toEqual(want);
  });

  it("a reconnect re-arms the replay gate but keeps the stream's baseline", () => {
    const { state } = run([ping(T0, T0 + 20), frame(T0 + 10, T0 + 30)]);
    const after = run([{ type: "open" }, frame(T0 + 50, T0 + 400), ping(T0 + 500, T0 + 520), frame(T0 + 600, T0 + 900)], state);
    expect(after.out).toEqual(["replayed", 280]);
  });

  it("thousands of frames keep the window small (monotone deque)", () => {
    const actions: LagAction[] = [ping(T0, T0 + 20)];
    for (let i = 1; i <= 5_000; i++) actions.push(frame(T0 + i * 10, T0 + i * 10 + 20 + (i % 7) * 5));
    const { state, out } = run(actions);
    expect(state.mins.length).toBeLessThan(10);
    expect(Math.min(...(out as number[]))).toBeGreaterThanOrEqual(0);
  });
});

describe("dmWatch: which spans wait for paint; the rest end na at receipt", () => {
  it.each<[string, Parameters<typeof dmWatch>[0], ReturnType<typeof dmWatch>]>([
    ["closed thread, row moved", { visible: true, rowMoved: true, bubbleAdded: false }, { row: true, bubble: false }],
    ["open thread, row not moved", { visible: true, rowMoved: false, bubbleAdded: true }, { row: false, bubble: true }],
    ["both changed", { visible: true, rowMoved: true, bubbleAdded: true }, { row: true, bubble: true }],
    ["hidden tab watches nothing", { visible: false, rowMoved: true, bubbleAdded: true }, { row: false, bubble: false }],
  ])("%s", (_, input, want) => {
    expect(dmWatch(input)).toEqual(want);
  });
});

describe("dmSettle: usable only when the element is on screen", () => {
  it.each<[string, Parameters<typeof dmSettle>[0], ReturnType<typeof dmSettle>]>([
    ["rendered", { hidden: false, rendered: true }, "usable"],
    ["cache patched but filtered out of the DOM", { hidden: false, rendered: false }, "na"],
    ["tab hid before paint", { hidden: true, rendered: true }, "na"],
  ])("%s", (_, input, want) => {
    expect(dmSettle(input)).toEqual(want);
  });
});

describe("dmMeta", () => {
  it.each<[string, Parameters<typeof dmMeta>, Record<string, unknown>]>([
    ["usable carries excess + paint", ["7", "usable", 120, 33.6], { accountId: "7", outcome: "usable", excessMs: 120, paintMs: 34 }],
    ["na has no paint time", ["7", "na", 120, 33.6], { accountId: "7", outcome: "na", excessMs: 120 }],
    ["no __st → no excessMs", ["7", "usable", null, 12], { accountId: "7", outcome: "usable", paintMs: 12 }],
  ])("%s", (_, args, want) => {
    expect(dmMeta(...args)).toEqual(want);
  });

  it("holds no fan or message id", () => {
    expect(Object.keys(dmMeta("7", "usable", 1, 1)).sort()).toEqual(["accountId", "excessMs", "outcome", "paintMs"]);
  });
});
