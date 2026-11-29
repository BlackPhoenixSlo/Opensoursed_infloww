import { describe, expect, it } from "vitest";

import { golden } from "@/app/creators/leaks/leakPageHarness";

import type { Leak } from "./leakView";
import type { Removal } from "./removalOffer";
import { asPreviewLeak, pickSliderLeaks, showGone, sliderText, goneTiles } from "./removalCompare";

const BASE: Leak = golden("creator_leaks").leaks[0];
const leak = (id: string, over: Partial<Leak> = {}): Leak => ({ ...BASE, leak_id: id, pill: "gone", preview: null, events: [], ...over });

describe("sliderText", () => {
  it.each([[100, "Live today"], [0, "Removed"], [50, "50% live today, 50% removed"], [30, "30% live today, 70% removed"]])("%s -> %s", (pos, want) => {
    expect(sliderText(pos)).toBe(want);
  });
});

describe("goneTiles", () => {
  it("only gone Leaks, newest gone first, dated by the gone event else last up", () => {
    const tiles = goneTiles([
      leak("a", { last_up_at: "2026-11-10T00:00:00Z" }),
      leak("live", { pill: "live" }),
      leak("b", { last_up_at: "2026-11-01T00:00:00Z", events: [
        { at: "2026-11-20T00:00:00Z", type: "status", data: { to: "gone" } },
        { at: "2026-11-22T00:00:00Z", type: "status", data: { to: "live" } },
        { at: "2026-11-25T00:00:00Z", type: "seen" },
      ] }),
      leak("c", { last_up_at: null }),
    ]);
    expect(tiles.map((x) => [x.leakId, x.at])).toEqual([["b", "2026-11-20T00:00:00Z"], ["a", "2026-11-10T00:00:00Z"], ["c", null]]);
  });

  it("caps at 4", () => {
    expect(goneTiles(Array.from({ length: 6 }, (_, i) => leak(`g${i}`)))).toHaveLength(4);
  });
});

describe("showGone", () => {
  const R: Removal = { status: "active", view: "track", notices_updated_at: null, stale: false, counts: { gone_after_notice: 3 }, offer_snoozed_until: null };
  it.each<[string, Removal | null, boolean, boolean]>([
    ["tracking with takedowns", R, false, true],
    ["past removal", { ...R, view: "past" }, false, true],
    ["offer view", { ...R, view: "offer" }, false, false],
    ["no takedowns", { ...R, counts: { gone_after_notice: 0 } }, false, false],
    ["no counts", { ...R, counts: null }, false, false],
    ["removal stale", { ...R, stale: true }, false, false],
    ["page stale", R, true, false],
    ["no removal", null, false, false],
  ])("%s", (_l, r, stale, want) => {
    expect(showGone(r, stale)).toBe(want);
  });
});

describe("asPreviewLeak", () => {
  it.each<[unknown, boolean]>([
    [{ leak_id: "lk_1", leak_site: "fapdump.example", kind: "media", title: "t", first_seen_at: "x", pill: "live", preview: null }, true],
    [{ leak_id: "lk_1" }, false],
    [null, false],
    ["x", false],
  ])("%j -> %s", (x, ok) => {
    expect(asPreviewLeak(x) !== null).toBe(ok);
  });
});

describe("pickSliderLeaks", () => {
  const P = (seen: string) => ({ vertical: "images" as const, seen_at: seen });
  const OLD = P("2026-11-01T00:00:00Z");
  const NEW = P("2026-11-20T00:00:00Z");
  it.each<[string, Leak[], string | null, string[]]>([
    ["none with a preview", [leak("a"), leak("b", { pill: "live" })], null, []],
    ["skips leaks without a preview", [leak("a", { pill: "live" }), leak("b", { pill: "live", preview: OLD })], null, ["b"]],
    ["live and not checked before cached, listed, gone", [
      leak("g", { preview: NEW }), leak("c", { pill: "cached", preview: NEW }), leak("n", { pill: "not_checked", preview: OLD }),
      leak("l", { pill: "live", preview: OLD }),
    ], null, ["n", "l"]],
    ["newest seen first, then newest found", [
      leak("a", { pill: "live", preview: OLD }), leak("b", { pill: "live", preview: NEW, first_seen_at: "2026-10-01T00:00:00Z" }),
      leak("c", { pill: "live", preview: NEW, first_seen_at: "2026-10-05T00:00:00Z" }),
    ], null, ["c", "b"]],
    ["the offer's top Leak first when it has a preview", [leak("a", { pill: "live", preview: NEW }), leak("top", { preview: OLD })], "top", ["top", "a"]],
    ["the offer's top Leak ignored without a preview", [leak("a", { pill: "live", preview: NEW }), leak("top")], "top", ["a"]],
    ["caps at 2", [leak("a", { preview: NEW }), leak("b", { preview: NEW }), leak("c", { preview: NEW })], null, ["a", "b"]],
  ])("%s", (_l, leaks, prefer, want) => {
    expect(pickSliderLeaks(leaks, prefer).map((x) => x.leakId)).toEqual(want);
  });

  it("slides carry a thumb and the Leak's site and title", () => {
    const [s] = pickSliderLeaks([leak("a", { leak_site: "mia-pics.example", title: "Mia set", preview: NEW })], null);
    expect(s).toMatchObject({ leakId: "a", site: "mia-pics.example", title: "Mia set", thumb: true });
  });
});
