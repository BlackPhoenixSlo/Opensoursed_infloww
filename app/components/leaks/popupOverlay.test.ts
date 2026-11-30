import { describe, expect, it } from "vitest";

import { scenePics, sceneSlide, type SceneLeak, type Scenes } from "./popupOverlay";

const SEEN = "2026-11-28T04:00:00Z";
const leak = (id: string, site = "fapello.com", preview = true): SceneLeak => ({
  leak_id: id, leak_site: site, kind: "page", title: `t ${id}`, pill: "live", preview: preview ? { vertical: "site", seen_at: SEEN } : null,
});
const scenes = (s: Partial<Scenes>): Scenes => ({ google: [], google_images: [], mega: [], forum: [], x: [], ...s });

describe("sceneSlide", () => {
  it("only cards with an image, keyed to their own Leak and site", () => {
    expect(sceneSlide(leak("a", "x.com", false))).toBeNull();
    expect(sceneSlide(leak("b", "thefap.net"))).toEqual({ key: "b", leakId: "b", site: "thefap.net", title: "t b", kind: "Page",
      thumb: true, at: null, vertical: "site" });
    expect(sceneSlide({ ...leak("c"), kind: "media", preview: { vertical: "images", seen_at: SEEN } })?.kind).toBe("Image set");
  });
});

describe("scenePics", () => {
  const s = scenes({ google: [leak("g1")], google_images: [leak("i1"), leak("i2", "thefap.net")], forum: [leak("f1", "fapachi.com")],
    x: [leak("x1", "x.com", false)] });
  const ids = (k: keyof Scenes, n: number, skip?: number) => scenePics(s, k, n, skip).map((p) => p.leakId);

  it.each([
    ["own scene first, then the rest of the pool", "google", 3, 0, ["g1", "i1", "i2"]],
    ["fills every slot by cycling a short pool", "forum", 6, 0, ["f1", "i1", "i2", "g1", "f1", "i1"]],
    ["skip rotates the borrowed images so scenes differ", "mega", 2, 1, ["i2", "g1"]],
    ["a scene with only imageless cards borrows images", "x", 1, 0, ["i1"]],
  ] as const)("%s", (_n, k, n, skip, want) => expect(ids(k, n, skip)).toEqual(want));

  it("no images anywhere: no pics, the prefab keeps its drawn placeholder", () => {
    expect(scenePics(scenes({ x: [leak("x1", "x.com", false)] }), "x", 2)).toEqual([]);
    expect(scenePics(null, "google", 3)).toEqual([]);
  });
});
