import { describe, expect, it } from "vitest";

import { lightboxBox, playbackRenditions, videoSrc } from "./videoQuality";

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

it("vault playback excludes generic source and media URLs", () => {
  expect(videoSrc({ url: F, files: { source: { url: F } } }, "low", true)).toBeNull();
});

describe("playbackRenditions", () => {
  const media = { videoSources: { "240": L, "720": M }, files: { source: { url: F } } };
  const proxy = (src: string, id?: number) => `${id ?? "chat"}:${src}`;

  it.each([
    ["chat allows the generic source", media, undefined, [
      { src: `chat:${L}`, label: "240p" }, { src: `chat:${M}`, label: "720p" }, { src: `chat:${F}`, label: "HD" },
    ]],
    ["locked chat media has no sources", { ...media, canView: false }, undefined, []],
    ["vault ignores the generic source and proxies with the media ID", { ...media, canView: false }, 42, [
      { src: `42:${L}`, label: "240p" }, { src: `42:${M}`, label: "720p" },
    ]],
    ["vault includes files.full", { files: { full: { url: F } } }, 42, [{ src: `42:${F}`, label: "HD" }]],
    ["duplicate URLs keep the first label", { ...media, videoSources: { "240": L, "720": L } }, 42, [
      { src: `42:${L}`, label: "240p" },
    ]],
  ] as const)("%s", (_name, input, id, expected) => {
    expect(playbackRenditions(input, proxy, id)).toEqual(expected);
  });
});

describe("lightboxBox", () => {
  it.each([9 / 16, 16 / 9])("sizes the box to the video's own aspect %s", (aspect) => {
    const box = lightboxBox(aspect);
    expect(box?.aspectRatio).toBeCloseTo(aspect);
    expect(box?.height).toBe("auto");
  });
  it.each([null, 0, -1, Infinity, NaN])("no metadata yet (%s) keeps the default size", (a) => {
    expect(lightboxBox(a)).toBeUndefined();
  });
});
