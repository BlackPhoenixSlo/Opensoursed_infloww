import { describe, expect, it } from "vitest";

import { lightboxBox, videoSrc } from "./videoQuality";

const L = "https://cdn/240.mp4", M = "https://cdn/720.mp4", F = "https://cdn/full.mp4";

describe("videoSrc", () => {
  it.each([
    ["all three, low", { videoSources: { "240": L, "720": M }, files: { full: { url: F } } }, "low", L],
    ["all three, hd", { videoSources: { "240": L, "720": M }, files: { full: { url: F } } }, "hd", F],
    ["no 240, low → 720", { videoSources: { "240": null, "720": M }, files: { full: { url: F } } }, "low", M],
    ["no full, hd → 720", { videoSources: { "240": L, "720": M } }, "hd", M],
    ["only full, low → full", { files: { full: { url: F } } }, "low", F],
    ["only 240, hd → 240", { videoSources: { "240": L } }, "hd", L],
    ["files.source fallback", { files: { source: { url: F } } }, "low", F],
    ["nothing", {}, "low", null],
  ] as const)("%s", (_n, m, q, want) => {
    expect(videoSrc(m, q)).toBe(want);
  });
});

describe("lightboxBox", () => {
  it.each([
    [9 / 16, "min(95vw, calc(88dvh * 0.5625))"],
    [16 / 9, `min(95vw, calc(88dvh * ${16 / 9}))`],
  ])("sizes the box to the video's own aspect %s", (a, width) => {
    expect(lightboxBox(a)).toEqual({ width, height: "auto", aspectRatio: a });
  });
  it.each([null, 0, -1, Infinity, NaN])("no metadata yet (%s) keeps the default size", (a) => {
    expect(lightboxBox(a)).toBeUndefined();
  });
});
