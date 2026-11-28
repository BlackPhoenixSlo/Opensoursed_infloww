import { describe, expect, it } from "vitest";

import { firstName, foundLine, inactiveTitle, popupTitle, removalSummary, trackTiles, type RemovalStatus } from "./removalOffer";

const ZERO = { live: 0, cached: 0, gone: 0, listed: 0, not_checked: 0 };

describe("trackTiles", () => {
  it.each<[string, Record<string, number> | null, [string, number][]]>([
    ["no counts", null, []],
    ["the service's track counts in card order", { noticed: 18, gone_after_notice: 14, gone_no_notice: 2, delisted: 1, live_after_notice: 4 },
      [["Notices sent", 18], ["Gone after notice", 14], ["Still up after notice", 4]]],
    ["came back when served", { noticed: 1, gone_after_notice: 0, live_after_notice: 1, came_back_30d: 1 },
      [["Notices sent", 1], ["Gone after notice", 0], ["Still up after notice", 1], ["Came back", 1]]],
    ["only known keys", { delisted: 3 }, []],
  ])("%s", (_label, counts, want) => {
    expect(trackTiles(counts)).toEqual(want);
  });
});

describe("removalSummary", () => {
  it.each<[string, { name: string; service_status: RemovalStatus | null }[], string | null]>([
    ["no row carries a status", [{ name: "Mia Vale", service_status: null }, { name: "Rowan Ash", service_status: null }], null],
    ["unknown is left out, not read as off", [{ name: "Mia Vale", service_status: "unknown" }], null],
    ["some active", [{ name: "Mia Vale", service_status: "none" }, { name: "Rowan Ash", service_status: "active" },
      { name: "Juno Hart", service_status: "active" }, { name: "Tess Quill", service_status: null }],
      "Active for 2 of 3 Creators (Rowan, Juno), managed by the Removal team. Removal for Mia starts only after you contact them."],
    ["pending reads starting, never asked to contact again", [{ name: "Mia Vale", service_status: "none" },
      { name: "Rowan Ash", service_status: "pending" }, { name: "Juno Hart", service_status: "unknown" }],
      "Active for 0 of 2 Creators, managed by the Removal team. Removal starting for Rowan. Removal for Mia starts only after you contact them."],
    ["former must contact again", [{ name: "Mia Vale", service_status: "former" }, { name: "Rowan Ash", service_status: "pending" }],
      "Active for 0 of 2 Creators, managed by the Removal team. Removal starting for Rowan. Removal for Mia starts only after you contact them."],
    ["only pending", [{ name: "Rowan Ash", service_status: "pending" }],
      "Active for 0 of 1 Creator, managed by the Removal team. Removal starting for Rowan."],
    ["all active", [{ name: "Mia Vale", service_status: "active" }], "Active for 1 of 1 Creator (Mia), managed by the Removal team."],
  ])("%s", (_label, rows, want) => {
    expect(removalSummary(rows)).toBe(want);
  });
});

describe("popup and card copy", () => {
  it.each<[string, typeof ZERO, [string, string]]>([
    ["sums every pill, live apart", { live: 14, cached: 5, gone: 3, listed: 4, not_checked: 0 }, ["26 Leaks found", "14 live"]],
    ["one Leak", { ...ZERO, listed: 1 }, ["1 Leak found", "0 live"]],
    ["none", ZERO, ["0 Leaks found", "0 live"]],
  ])("foundLine %s", (_label, counts, want) => {
    expect(foundLine(counts)).toEqual(want);
  });

  it.each([["Mia Vale", "Mia"], ["  Rowan  ", "Rowan"], ["miavale", "miavale"]])("first name of %j", (name, want) => {
    expect(firstName(name)).toBe(want);
  });

  it("titles name the Creator, never a brand", () => {
    expect(inactiveTitle("Mia Vale")).toBe("Removal is not active for Mia");
    expect(popupTitle("Mia Vale")).toBe("Start removal for Mia Vale");
  });
});
