import { describe, expect, it } from "vitest";

import { fanName, pickFanName, type FanNameSource } from "./fanName";

type S = FanNameSource | null | undefined;

describe("fanName", () => {
  it.each<[string, S[], unknown, string]>([
    ["nickname beats the fan's OF name (Easton/Patrick)", [{ name: "Easton", customNickname: "Patrick" }], 1, "Patrick"],
    ["OF displayName beats our nickname", [{ customNickname: "Pat" }, { displayName: "Patrick" }], 1, "Patrick"],
    ["field order wins over source order", [{ name: "Easton" }, { customNickname: "Patrick" }], 1, "Patrick"],
    ["first source wins within a field", [{ name: "Cache" }, { name: "Row" }], 1, "Cache"],
    ["username when no name", [{ username: "u397401819" }], 397401819, "u397401819"],
    ["blank fields skipped", [{ displayName: "", customNickname: null, name: "Danny" }], 1, "Danny"],
    ["entities decoded", [{ name: "Tom &amp; Jerry" }], 1, "Tom & Jerry"],
    ["nothing known: fan <id>", [null, undefined, {}], 397401819, "fan 397401819"],
    ["no id either", [], undefined, "Fan"],
  ])("%s", (_l, sources, id, want) => {
    expect(fanName(sources, id)).toBe(want);
  });

  it("pickFanName leaves an unknown name undefined", () => {
    expect(pickFanName([{}, null])).toBeUndefined();
  });
});
