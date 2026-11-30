import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { slug } from "./creatorIdentity";
import { ScanReportCard } from "./ScanReportCard";
import { TAKE } from "./offerTake";
import type { Cue } from "./popupOverlay";
import {
  captionGroups, captionView, frame, introView, introWindow, takeMatches, vttGroups,
  type CapCue, type OfferReport,
} from "./videoStage";

const CUES: Cue[] = [{ t_s: 10, kind: "google" }, { t_s: 14.8, kind: "google_images" }];
const REPORT: OfferReport = { links: 87, partial: false, images: 12, sites: 31, rows: Array.from({ length: 7 }, (_, i) => ({ site: `s${i}.test`, title: `t${i}`, pill: "live" })) };

describe("captions", () => {
  it("uses the take's word times only when the served duration is the take's", () => {
    expect(takeMatches(TAKE.duration)).toBe(true);
    expect(takeMatches(TAKE.duration + 0.05)).toBe(true);
    expect(takeMatches(42)).toBe(false);
    const vtt: CapCue[] = [{ start: 1, end: 3, text: "I REMOVE LEAKS", band: "hi" }];
    expect(captionGroups(42, vtt, false)).toEqual(vttGroups(vtt));
    expect(captionGroups(TAKE.duration, vtt, false)).toHaveLength(TAKE.chunks.length);
    expect(captionGroups(TAKE.duration, vtt, true)).toHaveLength(TAKE.lines.length);
  });

  it("each take chunk ends at the next chunk's first word or half a second after its last word", () => {
    const g = captionGroups(TAKE.duration, [], false);
    g.forEach((c, i) => {
      expect(c.end).toBeGreaterThan(c.start);
      if (g[i + 1]) expect(c.end).toBeLessThanOrEqual(g[i + 1].start);
    });
  });

  it.each([
    ["before the first word", 0.5, null],
    ["the first word", 1.0, { on: 0, words: ["I", "REMOVE", "LEAKS"] }],
    ["the last word", 2.3, { on: 2, words: ["I", "REMOVE", "LEAKS"] }],
    ["after the hold", 3.2, null],
  ])("a VTT chunk at %s", (_, t, want) => {
    const g = vttGroups([{ start: 1, end: 3, text: "I REMOVE LEAKS", band: "hi" }]);
    const v = captionView(g, t, false);
    if (!want) expect(v).toBeNull();
    else expect(v).toMatchObject({ ...want, band: "hi", plain: false });
  });

  it("reduced motion: plain line, no highlight, no pop", () => {
    const g = vttGroups([{ start: 1, end: 3, text: "I REMOVE LEAKS", band: "lo" }]);
    expect(captionView(g, 2, true)).toEqual({ words: ["I", "REMOVE", "LEAKS"], on: -1, scale: 1, wordScale: 1, band: "lo", plain: true });
  });
});

describe("intro", () => {
  it("runs from 0.3 s to the first cue minus 0.2 s, none without cues or room", () => {
    expect(introWindow(CUES)).toEqual([0.3, 9.8]);
    expect(introWindow(null)).toBeNull();
    expect(introWindow([{ t_s: 0.5, kind: "google" }])).toBeNull();
    expect(introView(CUES, 0.2, REPORT, false)).toBeNull();
    expect(introView(CUES, 9.8, REPORT, false)).toBeNull();
  });

  it.each([
    ["chip before the roll", 0.9, { found: 0, more: 82 }],
    ["chip rolled", 2.5, { found: 87, more: 82 }],
  ])("%s", (_, t, want) => {
    expect(introView(CUES, t, REPORT, false)).toMatchObject(want);
  });

  it("shows at most 5 rows, fading in after the count lands; the build beat from 6.5 s", () => {
    const early = introView(CUES, 1.5, REPORT, false)!;
    expect(early.rows).toEqual([0, 0, 0, 0, 0]);
    const late = introView(CUES, 4, REPORT, false)!;
    expect(late.rows).toEqual([1, 1, 1, 1, 1]);
    expect(late.build.opacity).toBe(0);
    const build = introView(CUES, 9, REPORT, false)!;
    expect(build.build.opacity).toBe(1);
    expect(build.build.bar).toBeCloseTo((9 - 0.3 - 6.5) / 2.3, 5);
  });

  it("reduced motion: no slide or pop, the count already landed", () => {
    expect(introView(CUES, 0.4, REPORT, true)).toMatchObject({ x: 0, y: 0, scale: 1, found: 87, chipPop: 1, rows: [1, 1, 1, 1, 1] });
  });

  it("renders an unavailable link total without a zero count", () => {
    const view = introView(CUES, 4, { ...REPORT, links: null, partial: true }, false)!;
    const markup = renderToStaticMarkup(createElement(ScanReportCard, {
      ...view, handle: "mia", rows: [], chipRef: null,
    }));
    expect(markup).toContain("Link total unavailable");
    expect(markup).not.toContain("<b>0</b>");
  });

  it("handles a report with no rows", () => {
    expect(introView(CUES, 5, { links: 3, partial: false, images: 0, sites: 1, rows: [] }, false)).toMatchObject({ rows: [], more: 3 });
  });
});

describe("camera", () => {
  it("a page narrower than the screen is centred; a tall one is clamped to its edges", () => {
    expect(frame([195, 0, 0.8], 354, 454, 390, 900).x).toBeCloseTo((354 - 312) / 2, 5);
    expect(frame([0, 0, 2], 354, 454, 390, 900)).toEqual({ x: 0, y: 0, z: 2 });
    expect(frame([390, 900, 2], 354, 454, 390, 900)).toEqual({ x: 354 - 780, y: 454 - 1800, z: 2 });
  });

});

it("slug keeps letters, digits, dot and underscore", () => {
  expect(slug("Mia Vale")).toBe("miavale");
  expect(slug("mia.vale_x!")).toBe("mia.vale_x");
  expect(slug("!!!")).toBe("creator");
});
