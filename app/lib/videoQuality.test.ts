import { describe, expect, it } from "vitest";

import { videoSrc } from "./videoQuality";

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
