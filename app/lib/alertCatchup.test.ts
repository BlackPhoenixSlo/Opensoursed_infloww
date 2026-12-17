import { describe, expect, it } from "vitest";

import { CATCHUP_MIN_GAP_MS, CATCHUP_WINDOW_MS, catchupDue, catchupToasts } from "./alertCatchup";

const NOW = Date.parse("2026-12-17T12:00:00Z");
const at = (msAgo: number) => new Date(NOW - msAgo).toISOString();

describe("catchupToasts", () => {
  it.each([
    ["fresh row kept, fan moved to fromUser", { id: 1, type: "subscribed", subType: "new_subscriber", createdAt: at(60_000), user: { id: 7 } }, true],
    ["row past the window dropped", { id: 2, type: "tip", createdAt: at(CATCHUP_WINDOW_MS + 1) }, false],
    ["row without id dropped", { type: "tip", createdAt: at(1_000) }, false],
    ["row without a time dropped", { id: 3, type: "tip" }, false],
  ] as const)("%s", (_n, row, kept) => {
    const out = catchupToasts([row], NOW);
    expect(out.length).toBe(kept ? 1 : 0);
    if (kept && "user" in row) expect(out[0].fromUser).toEqual(row.user);
  });
});

describe("catchupDue", () => {
  it("skips an account caught up within the gap, dedupes ids", () => {
    const last = new Map([["a", NOW - 1_000], ["b", NOW - CATCHUP_MIN_GAP_MS]]);
    expect(catchupDue(last, ["a", "b", "c", "c"], NOW)).toEqual(["b", "c"]);
  });
});
