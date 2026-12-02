import { describe, expect, it } from "vitest";

import type { IngestHealthResp } from "@/hooks/useStats";
import { payFreshness, payFreshnessText, type CellHealth } from "./payFreshness";

const ok = (cell: string, overall: IngestHealthResp["overall_status"]): CellHealth =>
  ({ cell, ok: true, value: { overall_status: overall, as_of: "", accounts: [] } });
const down = (cell: string): CellHealth => ({ cell, ok: false, down: true });

describe("payFreshness", () => {
  it.each([
    ["every Cell green", [ok("s02", "green"), ok("s03", "green")], { healthy: true, down: [], behind: [], failed: [] },
      "These figures exclude sales from Creators on data Cells."],
    ["a stale Cell", [ok("s02", "green"), ok("s03", "yellow")], { healthy: false, down: [], behind: ["s03"], failed: [] },
      "These figures exclude sales from Creators on data Cells. s03 sales behind."],
    ["a down and a red Cell", [down("s02"), ok("s03", "red")], { healthy: false, down: ["s02"], behind: ["s03"], failed: [] },
      "These figures exclude sales from Creators on data Cells. s02 not answering; s03 sales behind."],
    ["no Cells", [], { healthy: false, down: [], behind: [], failed: [] }, "These figures exclude sales from Creators on data Cells. No Cell reported sales health."],
  ])("%s", (_n, parts, want, text) => {
    const f = payFreshness(parts);
    expect(f).toEqual(want);
    expect(payFreshnessText(f)).toBe(text);
  });
});
