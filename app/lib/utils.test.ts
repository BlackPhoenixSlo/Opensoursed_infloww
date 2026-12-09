import { afterEach, describe, expect, it } from "vitest";

import { fmtRelTime } from "./utils";

describe("fmtRelTime", () => {
  const tz = process.env.TZ;
  afterEach(() => { process.env.TZ = tz; });
  const ago = (mins: number) => new Date(Date.now() - mins * 60_000).toISOString();

  it.each([
    ["zoned Z", ago(5), "5m ago"],
    ["zone-less relay stamp", ago(5).replace("Z", ""), "5m ago"],
    ["zone-less with space", ago(90).replace("Z", "").replace("T", " "), "1h ago"],
    ["null", null, "—"],
    ["junk", "nope", "—"],
  ])("%s reads as UTC in a non-UTC browser", (_label, iso, want) => {
    process.env.TZ = "Europe/Berlin";
    expect(fmtRelTime(iso)).toBe(want);
  });
});
