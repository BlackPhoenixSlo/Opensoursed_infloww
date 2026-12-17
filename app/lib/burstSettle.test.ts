import { describe, expect, it } from "vitest";

import { BURST_IDLE, BURST_MAX_WAIT_MS, BURST_SETTLE_MS, burstSettled, burstStep, type BurstState } from "./burstSettle";

function run(times: number[], leading = 1, start: BurstState = BURST_IDLE) {
  let s = start;
  return times.map((t) => {
    const d = burstStep(s, t, leading);
    s = d.next;
    return d.kind === "defer" ? `defer:${d.wait}` : "flush";
  });
}

describe("burstStep", () => {
  it.each([
    { name: "isolated change is immediate", times: [0], leading: 1, want: ["flush"] },
    { name: "spaced changes stay immediate", times: [0, 300, 600], leading: 1, want: ["flush", "flush", "flush"] },
    { name: "second fast change defers", times: [0, 100], leading: 1, want: ["flush", `defer:${BURST_SETTLE_MS}`] },
    { name: "leading=2 lets two fast changes through", times: [0, 100, 200], leading: 2, want: ["flush", "flush", "defer:250"] },
    { name: "deferral keeps deferring and shrinks to the cap", times: [0, 100, 200, 900, 1050, 1100], leading: 1, want: ["flush", "defer:250", "defer:250", "defer:200", "defer:50", "flush"] },
    { name: "a new burst after a forced flush defers its next fast change", times: [0, 100, 1100, 1200], leading: 1, want: ["flush", "defer:250", "flush", "defer:250"] },
  ])("$name", ({ times, leading, want }) => {
    expect(run(times, leading)).toEqual(want);
  });

  it("forced flush lands at the max wait", () => {
    const d = burstStep({ lastAt: 900, count: 1, deferStartedAt: 0 }, BURST_MAX_WAIT_MS);
    expect(d.kind).toBe("flush");
    expect(d.next).toEqual({ lastAt: BURST_MAX_WAIT_MS, count: 1, deferStartedAt: null });
  });

  it.each([
    { leading: 1, times: [100, 200], want: ["flush", "defer:250"] },
    { leading: 2, times: [100, 200], want: ["flush", "defer:250"] },
    { leading: 2, times: [300, 400, 500], want: ["flush", "flush", "defer:250"] },
  ])("after a trailing flush at 0 (leading=$leading) $times -> $want", ({ leading, times, want }) => {
    expect(run(times, leading, burstSettled(0, leading))).toEqual(want);
  });
});
