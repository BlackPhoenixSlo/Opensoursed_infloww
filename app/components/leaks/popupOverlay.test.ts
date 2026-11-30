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
      thumb: true, at: null, vertical: "site", fill: false });
    expect(sceneSlide({ ...leak("c"), kind: "media", preview: { vertical: "images", seen_at: SEEN } })?.kind).toBe("Image set");
  });
});

describe("scenePics", () => {
  it("cycles own images and preserves server fill provenance", () => {
    const marked = scenes({
      google: [leak("own"), { ...leak("borrowed"), fill: true }, leak("imageless", "x.com", false)],
      x: [leak("cross")],
    });
    expect(scenePics(marked, "google", 3)).toMatchObject([
      { leakId: "own", fill: false }, { leakId: "borrowed", fill: true }, { leakId: "own", fill: false },
    ]);
    expect(scenePics(marked, "forum", 2)).toEqual([]);
  });

  it("no images anywhere: no pics, the prefab keeps its drawn placeholder", () => {
    expect(scenePics(scenes({ x: [leak("x1", "x.com", false)] }), "x", 2)).toEqual([]);
    expect(scenePics(null, "google", 3)).toEqual([]);
  });
});
