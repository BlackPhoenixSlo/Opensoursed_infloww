import { describe, expect, it } from "vitest";

import type { IngestHealthResp } from "@/hooks/useStats";
import { payFreshness, payFreshnessText, type CellHealth } from "./payFreshness";

const ok = (cell: string, overall: IngestHealthResp["overall_status"]): CellHealth =>
  ({ cell, ok: true, value: { overall_status: overall, as_of: "", accounts: [] } });
const down = (cell: string): CellHealth => ({ cell, ok: false });

describe("payFreshness", () => {
  it.each([
    ["every Cell green", [ok("s02", "green"), ok("s03", "green")], { final: true, down: [], behind: [] },
      "Every Cell's sales are up to date: these figures are final."],
    ["a stale Cell", [ok("s02", "green"), ok("s03", "yellow")], { final: false, down: [], behind: ["s03"] },
      "Not final yet: s03 sales behind. Earnings can still change."],
    ["a down and a red Cell", [down("s02"), ok("s03", "red")], { final: false, down: ["s02"], behind: ["s03"] },
      "Not final yet: s02 not answering; s03 sales behind. Earnings can still change."],
    ["no Cells", [], { final: false, down: [], behind: [] }, "Not final yet: no Cell answered. Earnings can still change."],
  ])("%s", (_n, parts, want, text) => {
    const f = payFreshness(parts);
    expect(f).toEqual(want);
    expect(payFreshnessText(f)).toBe(text);
  });
});
