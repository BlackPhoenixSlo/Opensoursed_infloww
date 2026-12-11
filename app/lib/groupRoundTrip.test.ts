import { describe, expect, it } from "vitest";

import { parseSlotsParam } from "@/lib/groupChannel";

describe("parseSlotsParam id fidelity", () => {
  it("preserves a Fansly snowflake exactly", () => {
    const fanId = "900604711209099264";
    const round = parseSlotsParam(`700237824869654528:${fanId}`);
    expect(round).toHaveLength(1);
    expect(String(round[0].fanId)).toBe(fanId);
    // The old behaviour, pinned so it cannot silently return.
    expect(String(Number(fanId))).toBe("900604711209099300");
  });

});
