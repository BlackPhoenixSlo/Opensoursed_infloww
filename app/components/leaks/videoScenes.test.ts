import { describe, expect, it } from "vitest";

import type { Cue, Scenes } from "./popupOverlay";
import {
  CTA_AT, CTA_DOMS, CTA_TABS, PILL_CARD, SITES_CARD, WALL, cardView, ctaCard, ctaU, ctaView, rolled, sceneCards, sceneTexts, sitesView,
} from "./videoScenes";
import type { OfferReport } from "./videoStage";

const CUES: Cue[] = [
  { t_s: 10, kind: "google" }, { t_s: 14.81, kind: "google_images" }, { t_s: 17.96, kind: "x" },
  { t_s: 21.47, kind: "forum" }, { t_s: 24.88, kind: "mega" }, { t_s: 34.77, kind: "end" },
];
const REPORT: OfferReport = {
  links: 40, partial: false, images: 6, sites: 9,
  rows: [{ site: "www.Leaks.test", title: "ava set", pill: "live" }, { site: "dump.test", title: "ava pack", pill: "cached" }],
};
const NO_SCENES: Scenes = { google: [], google_images: [], mega: [], forum: [], x: [] };

describe("sceneCards", () => {
  it.each([
    ["google", 10, 12.36, 14.81, 10.6, true],
    ["google-images", 14.81, 16.01, 17.96, 15.26, true],
    ["x", 17.96, 19.52, 21.47, 18.56, false],
    ["reddit", 21.47, 22.88, 24.88, 22.07, false],
    ["mega", 24.88, 26.06, 28.01, 25.48, false],
  ] as const)("%s matches the page's cues", (id, live, removed, out, tap, slide) => {
    const c = sceneCards(CUES).find((x) => x.id === id)!;
    expect(c.live).toBe(live);
    expect(c.removed).toBeCloseTo(removed, 6);
    expect(c.out).toBeCloseTo(out, 6);
    expect(c.tap).toBeCloseTo(tap, 6);
    expect(c.slide).toBe(slide);
  });

  it("skips end and handles no cues", () => {
    expect(sceneCards(CUES).map((c) => c.id)).toEqual(["google", "google-images", "x", "reddit", "mega"]);
    expect(sceneCards(null)).toEqual([]);
  });
});

describe("cardView", () => {
  const [google, , x] = sceneCards(CUES);
  it.each([
    ["before live", google, 9.9, null],
    ["at live (o 0)", google, 10, null],
    ["at out", google, 14.81, null],
    ["after out", x, 22, null],
  ] as const)("%s is off", (_, c, t, want) => {
    expect(cardView(c, t)).toBe(want);
  });

  it.each([
    ["google settled", google, 11, { "--o": "1.000", "--x": "0.00", "--sc": "1.0000", "--p": "100.00", "--w": "0.000" }],
    ["x pops in", x, 18.1, { "--sc": expect.not.stringMatching(/^1\.0000$/) }],
    ["google wiped", google, 13.7, { "--p": "0.00", "--w": "1.000", "--h": "0.000" }],
    ["google mid-shake", google, 12.4, { "--f": expect.not.stringMatching(/^0\.000$/) }],
    ["google fading", google, 14.6, { "--o": expect.not.stringMatching(/^1\.000$/) }],
  ] as const)("%s", (_, c, t, want) => {
    expect(cardView(c, t)!.style).toMatchObject(want);
  });

  it("windows for sites, pill and cta", () => {
    expect(cardView(SITES_CARD, 28.1)).toBeNull();
    expect(cardView(SITES_CARD, 31)).not.toBeNull();
    expect(cardView(SITES_CARD, 34.61)).toBeNull();
    expect(cardView(PILL_CARD, 1)).not.toBeNull();
    expect(cardView(PILL_CARD, 2.01)).toBeNull();
    expect(cardView(ctaCard([], 60), 34.7)).toBeNull();
    expect(cardView(ctaCard([], 60), 60)!.style["--o"]).toBe("1.000");
    const duration = 42;
    expect(cardView(ctaCard([{ kind: "end", t_s: duration }], duration), duration)?.style["--o"]).toBe("1.000");
  });
});

describe("rolled", () => {
  it.each([
    ["About 4,120 results", 3, 0, "About 4,120 results"],
    ["About 4,120 results", 3, 1, "About 3 results"],
    ["About 4,120 results", 3, 0.5, "About 2,062 results"],
    ["52 GB · 318 videos", 0, 1, "0 GB · 0 videos"],
    ["318 files", 0, 0.25, "239 files"],
  ] as const)("%s → %s at w=%s", (src, to, w, want) => {
    expect(rolled(src, to, w)).toBe(want);
  });
});

describe("sitesView", () => {
  it.each([
    [28.2, "0"],
    [30, expect.stringMatching(/^\d{1,2},\d{3}$/)],
    [33, "10,000+"],
  ] as const)("count at %s", (t, want) => {
    expect(sitesView(t, WALL).count).toEqual(want);
  });

  it("strikes in order", () => {
    const k = sitesView(29.5, WALL).items.map((i) => Number(i.style["--k"]));
    expect(k[0]).toBe(1);
    expect(k.at(-1)).toBe(0);
  });
});

describe("cta", () => {
  it.each([
    [30, 0], [34.77, 0], [39.77, 5], [44.42, 9.65], [46.77, 9.65], [49.77, 0], [51.77, 2],
  ] as const)("ctaU(%s) = %s", (t, u) => {
    expect(ctaU(t, CTA_AT, Infinity)).toBeCloseTo(u, 6);
  });

  it("types the handle, then reports", () => {
    expect(ctaView(34.77 + 1.4, "ava", null, CTA_AT, Infinity).typed).toBe("");
    expect(ctaView(34.77 + 3.2, "ava", null, CTA_AT, Infinity).typed).toBe("ava");
    const done = ctaView(34.77 + 9.65, "ava", null, CTA_AT, Infinity);
    expect(done.status).toBe("Done: 9 of 9 steps");
    expect(done.found).toBe(CTA_TABS[0]);
    expect(done.rows.map((r) => r.site)).toEqual(CTA_DOMS);
    expect(done.rows[2].title).toBe("Search results for ava");
    expect(done.more).toBe(CTA_TABS[0] - 5);
  });

  it("uses her report when there is one", () => {
    const v = ctaView(34.77 + 9.65, "ava", REPORT, CTA_AT, Infinity);
    expect(v.tabs).toEqual([40, 6, 9]);
    expect(v.found).toBe(40);
    expect(v.rows.map((r) => [r.site, r.title])).toEqual([["www.Leaks.test", "ava set"], ["dump.test", "ava pack"]]);
    expect(v.more).toBe(38);
  });
});

describe("sceneTexts", () => {
  it("falls back to the page's generic text", () => {
    const x = sceneTexts("Ava Rae", "avarae", null, null);
    expect(x).toMatchObject({
      name: "Ava Rae", site: "onlyfans.com/avarae", rdTitle: "Ava Rae full pack, link in comments", xL1: "Ava Rae leaked",
      xL2: "Ava Rae onlyfans", megaTitle: "Ava Rae – pack", wall: WALL,
    });
    expect(x.serp.map((f) => f.site)).toEqual(["leak-mirror.example", "free-galleries.example", "pirate-tube.example", "forum-dump.example"]);
    expect(x.caps).toHaveLength(6);
  });

  it("personalises from her report and scenes", () => {
    const scenes: Scenes = {
      ...NO_SCENES,
      forum: [{ leak_id: "a", leak_site: "board.test", kind: "page", title: "ava thread", pill: "live", preview: null }],
      x: [{ leak_id: "b", leak_site: "dump.test", kind: "page", title: "ava on x", pill: "live", preview: null }],
    };
    const x = sceneTexts("", "ava.rae", scenes, REPORT);
    expect(x).toMatchObject({ name: "ava.rae", handle: "ava.rae", site: "onlyfans.com/ava.rae", rdTitle: "ava thread", xL1: "ava on x", xL2: "" });
    expect(x.serp.map((f) => f.site)).toEqual(["leaks.test", "dump.test", "board.test", "leak-mirror.example"]);
    expect(x.wall.slice(0, 3)).toEqual(["dump.test", "leaks.test", "board.test"]);
    expect(x.wall).toHaveLength(WALL.length);
  });
});
