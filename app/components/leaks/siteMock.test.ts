import { describe, expect, it } from "vitest";

import type { SlideLeak } from "./removalCompare";
import { buildMock, pickImages, pickSite, SITE_IMAGES, SITE_WEIGHTS, type MockSite } from "./siteMock";

const slide = (id: string): SlideLeak => ({ key: id, leakId: id, site: "s.com", title: id, kind: "Image set", thumb: true, at: null });
const LEAKS = ["a", "b", "c", "d", "e", "f", "g"].map(slide);

describe("pickSite weights fapello 3 : x 1 : reddit 1", () => {
  it("weights table", () => {
    expect(SITE_WEIGHTS).toEqual({ fapello: 3, x: 1, reddit: 1 });
  });

  it.each<[number, MockSite]>([
    [0, "fapello"], [0.3, "fapello"], [0.5999, "fapello"],
    [0.6, "x"], [0.7999, "x"],
    [0.8, "reddit"], [0.9999, "reddit"],
  ])("r=%s -> %s", (r, want) => {
    expect(pickSite(r)).toBe(want);
  });

  it("other weights", () => {
    expect(pickSite(0.1, { fapello: 0, x: 1, reddit: 0 })).toBe("x");
  });
});

describe("pickImages", () => {
  it("no duplicates, capped at n and at pool size", () => {
    const got = pickImages(LEAKS, 5, 0.1);
    expect(got).toHaveLength(5);
    expect(new Set(got.map((l) => l.key)).size).toBe(5);
    expect(pickImages(LEAKS.slice(0, 2), 5, 0.1)).toHaveLength(2);
    expect(pickImages([], 3, 0.1)).toEqual([]);
  });

  it("a later page only swaps in a lower-ranked Leak; the first pick stays put otherwise", () => {
    const first = pickImages(LEAKS.slice(0, 4), 2, 0.5).map((l) => l.key);
    const grown = pickImages(LEAKS, 2, 0.5).map((l) => l.key);
    expect(pickImages([...LEAKS.slice(0, 4)].reverse(), 2, 0.5).map((l) => l.key)).toEqual(first);
    expect(grown.filter((k) => !first.includes(k)).every((k) => !LEAKS.slice(0, 4).some((l) => l.key === k))).toBe(true);
  });

  it("random: different seeds pick different sets", () => {
    const sets = new Set([0.01, 0.2, 0.33, 0.5, 0.77].map((s) => pickImages(LEAKS, 2, s).map((l) => l.key).join()));
    expect(sets.size).toBeGreaterThan(1);
  });
});

describe("buildMock", () => {
  it.each<[number, MockSite]>([[0.1, "fapello"], [0.7, "x"], [0.9, "reddit"]])("seed %s -> %s with its image count", (seed, site) => {
    const m = buildMock({ seed, name: "Mia Vale", handle: "miavale", leaks: LEAKS });
    expect(m.site).toBe(site);
    expect(m.images).toHaveLength(SITE_IMAGES[site]);
  });

  it("stable for one seed (re-render keeps the same pick)", () => {
    const a = buildMock({ seed: 0.3, name: "Mia Vale", handle: "miavale", leaks: LEAKS });
    expect(buildMock({ seed: 0.3, name: "Mia Vale", handle: "miavale", leaks: LEAKS })).toEqual(a);
  });

  it("Creator name + handle in each site's copy", () => {
    const f = buildMock({ seed: 0.1, name: "Mia Vale", handle: "@mia.vale", leaks: LEAKS });
    expect(f).toMatchObject({ host: "fapello.com", name: "Mia Vale", aka: "mia.vale, miavale", media: 7 });
    const x = buildMock({ seed: 0.7, name: "Mia Vale", handle: "mia.vale", leaks: LEAKS });
    expect(x).toMatchObject({ host: "x.com", lines: ["Mia Vale full set", "Mia Vale new photos"] });
    const r = buildMock({ seed: 0.9, name: "Mia Vale", handle: "mia.vale", leaks: LEAKS });
    expect(r).toMatchObject({ host: "reddit.com", sub: "r/miavale_leaks", title: "Mia Vale full pack, link in comments" });
  });

  it("no handle falls back to the name", () => {
    expect(buildMock({ seed: 0.9, name: "Mia Vale", handle: null, leaks: [] })).toMatchObject({ sub: "r/miavale_leaks", images: [] });
    expect(buildMock({ seed: 0.1, name: "Mia Vale", handle: null, leaks: [] })).toMatchObject({ aka: "miavale", media: 0 });
  });
});
