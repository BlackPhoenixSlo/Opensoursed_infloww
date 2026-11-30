import { describe, expect, it } from "vitest";

import type { SlideLeak } from "./removalCompare";
import { buildMock, MIXED_NOTE, MOCK_NOTE, pickImages, pickSite, SITE_IMAGES, SITE_NOTE, sourceHost, type MockSite } from "./siteMock";

const slide = (id: string, site = "s.com", vertical: SlideLeak["vertical"] = "images"): SlideLeak =>
  ({ key: id, leakId: id, site, title: id, kind: "Image set", thumb: true, at: null, vertical });
const LEAKS = ["a", "b", "c", "d", "e", "f", "g"].map((id) => slide(id));

describe("pickSite weights fapello 3 : x 1 : reddit 1", () => {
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
    const f = buildMock({ seed: 0.1, name: "Mia Vale", handle: "mia.vale", leaks: LEAKS });
    expect(f).toMatchObject({ host: "fapello.com", name: "Mia Vale", aka: "mia.vale, miavale", media: 7 });
    const x = buildMock({ seed: 0.7, name: "Mia Vale", handle: "mia.vale", leaks: LEAKS });
    expect(x).toMatchObject({ host: "x.com", lines: ["Mia Vale full set", "Mia Vale new photos"] });
    const r = buildMock({ seed: 0.9, name: "Mia Vale", handle: "mia.vale", leaks: LEAKS });
    expect(r).toMatchObject({ host: "reddit.com", sub: "r/miavale_leaks", title: "Mia Vale full pack, link in comments" });
  });

  it("uses the creator handle when there are no images", () => {
    expect(buildMock({ seed: 0.9, name: "Mia Vale", handle: "miavale", leaks: [] })).toMatchObject({ sub: "r/miavale_leaks", images: [] });
    expect(buildMock({ seed: 0.1, name: "Mia Vale", handle: "miavale", leaks: [] })).toMatchObject({ aka: "miavale", media: 0 });
  });
});

describe("buildMock copies the real leak site its images come from", () => {
  const FAP = ["f1", "f2", "f3"].map((id) => slide(id, "www.thefap.net", "site"));
  const X = [slide("x1", "x.com", "site")];
  const RD = [slide("r1", "old.reddit.com", "site")];
  const G = ["g1", "g2", "g3", "g4"].map((id) => slide(id));

  it("Google-only Leaks keep the random fapello / x / reddit pick and the Google note", () => {
    expect(sourceHost(G, 0.1)).toBeNull();
    expect(buildMock({ seed: 0.1, name: "Mia", handle: "mia", leaks: G })).toMatchObject({ site: "fapello", host: "fapello.com", brand: "Fapello", note: MOCK_NOTE });
  });

  it.each([0.01, 0.4, 0.9])("seed %s picks a host weighted by its site image count", (seed) => {
    const hosts = new Set([0.01, 0.3, 0.5, 0.7, 0.9, 0.99].map((s) => sourceHost([...FAP, ...X], s)));
    expect(hosts).toEqual(new Set(["www.thefap.net", "x.com"]));
    expect(["www.thefap.net", "x.com"]).toContain(sourceHost([...FAP, ...X], seed));
  });

  it("gallery host: its own wordmark, its own images first padded with the rest, Media = its count", () => {
    const m = buildMock({ seed: 0.1, name: "Mia", handle: "mia", leaks: [...FAP, ...G] });
    expect(m).toMatchObject({ site: "fapello", host: "www.thefap.net", brand: "Thefap", media: SITE_IMAGES.fapello, note: MIXED_NOTE });
    expect(m.images).toHaveLength(SITE_IMAGES.fapello);
    expect(m.images.slice(0, 3).every((l) => l.site === "www.thefap.net")).toBe(true);
  });

  it("x.com and reddit hosts use their own mock; all-site images get the site note", () => {
    expect(buildMock({ seed: 0.5, name: "Mia", handle: "mia", leaks: X })).toMatchObject({ site: "x", host: "x.com", note: SITE_NOTE, images: X });
    expect(buildMock({ seed: 0.5, name: "Mia", handle: "mia", leaks: RD })).toMatchObject({ site: "reddit", host: "old.reddit.com", note: SITE_NOTE });
  });

  it.each(["www.x.com", "mobile.twitter.com"])("uses the X mock for %s", (host) => {
    expect(buildMock({ seed: 0.1, name: "Mia", handle: "mia", leaks: [slide("x", host, "site")] }))
      .toMatchObject({ site: "x", host });
  });

  it("never blank when the Creator has any image", () => {
    const one = buildMock({ seed: 0.2, name: "Mia", handle: "mia", leaks: [slide("only", "nudostar.tv", "site")] });
    expect(one).toMatchObject({ host: "nudostar.tv", brand: "Nudostar", media: 1 });
    expect(one.images).toHaveLength(1);
  });
});
