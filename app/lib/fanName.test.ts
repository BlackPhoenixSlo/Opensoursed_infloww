import { describe, expect, it } from "vitest";

import { fanName, fanSources, pickFanName, type FanNameSource } from "./fanName";

type S = FanNameSource | null | undefined;

describe("fanName", () => {
  it.each<[string, S[], unknown, string]>([
    ["nickname beats the fan's OF name (Easton/Patrick)", [{ name: "Easton", customNickname: "Patrick" }], 1, "Patrick"],
    ["OF displayName beats our nickname", [{ customNickname: "Pat" }, { displayName: "Patrick" }], 1, "Patrick"],
    ["field order wins over source order", [{ name: "Easton" }, { customNickname: "Patrick" }], 1, "Patrick"],
    ["first source wins within a field", [{ name: "Cache" }, { name: "Row" }], 1, "Cache"],
    ["deep link with no profile: the chat list row names the fan", [{}, null, {}, { name: "QP", username: "quartz_fan" }], 1, "QP"],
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


it("shares the cleared display name and CRM fallback across name consumers", () => {
  const row = { displayName: "Stale label", name: "Fan name", notice: "Stale note" };
  const crm = { custom_nickname: "CRM", of_display_name: "Mirror" };
  expect(pickFanName(fanSources(row, {}, crm))).toBe("Stale label");
  expect(pickFanName(fanSources(row, { displayName: null }, crm))).toBe("CRM");
  expect(pickFanName(fanSources(row, { displayName: "" }))).toBe("Fan name");
});
