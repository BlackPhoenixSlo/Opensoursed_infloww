import { describe, expect, it } from "vitest";

import { mirrorThumbSrc, proxyImage, proxyMediaThumb, proxyScrubFrame, thumbWidth, vaultTileThumb, withThumbParams } from "./mediaUrl";
import type { VaultMedia } from "@/lib/relay";

const U = "https://cdn2.onlyfans.com/files/v/ab/clip_240p.mp4?Policy=p&Signature=s&Key-Pair-Id=K";

describe("vault media urls carry the media id (the relay re-signs a stale-IP url by it)", () => {
  it.each([
    ["img with id", proxyImage(U, "acct", 42), "42"],
    ["img without id", proxyImage(U, "acct"), null],
    ["scrub with id", proxyScrubFrame(U, "acct", 3, 12, "sid", 42), "42"],
    ["scrub without id", proxyScrubFrame(U, "acct", 3, 12, "sid"), null],
  ])("%s", (_name, url, want) => {
    const q = new URLSearchParams(url.split("?")[1]);
    expect(q.get("u")).toBe(U);
    expect(q.get("media_id")).toBe(want);
  });

  it("appends w and fit when provided", () => {
    const q = new URLSearchParams(proxyImage(U, "acct", null, 120, "cover").split("?")[1]);
    expect(q.get("w")).toBe("120");
    expect(q.get("fit")).toBe("cover");
    expect(q.get("media_id")).toBeNull();
  });

  it("NMP guard: thumbWidth buckets by DPR (capped at 2x retina) and vaultTileThumb/proxyMediaThumb right-size mirror and /img thumbs", () => {
    expect(thumbWidth(20, 2)).toBe(48);
    expect(thumbWidth(20, 3)).toBe(48);
    expect(thumbWidth(26, 2)).toBe(64);
    expect(thumbWidth(36, 2)).toBe(96);
    expect(thumbWidth(36, 3)).toBe(96);
    expect(thumbWidth(64, 2)).toBe(160);
    expect(thumbWidth(64, 3)).toBe(160);
    expect(thumbWidth(120, 2)).toBe(240);
    expect(thumbWidth(120, 3)).toBe(240);
    expect(thumbWidth(160, 2)).toBe(320);
    expect(thumbWidth(160, 3)).toBe(320);
    expect(thumbWidth(160, 1)).toBe(160);
    expect(thumbWidth(180, 2)).toBe(360);
    expect(thumbWidth(180, 3)).toBe(360);

    const mirrorItem = {
      id: 99,
      type: "photo",
      _thumb: "/admin/vault-ai/thumb?account_id=acct&media_id=99",
    } as unknown as VaultMedia;
    const sizedMirror = new URL(vaultTileThumb(mirrorItem, "acct"), "http://x");
    expect(sizedMirror.pathname).toBe("/admin/vault-ai/thumb");
    expect(Number(sizedMirror.searchParams.get("w"))).toBeGreaterThan(0);
    expect(Number(sizedMirror.searchParams.get("w"))).toBeLessThanOrEqual(480);
    expect(sizedMirror.searchParams.get("fit")).toBe("cover");

    const liveItem = { files: { thumb: { url: "https://cdn2.onlyfans.com/a.jpg" } } };
    const sizedLive = new URL(proxyMediaThumb(liveItem, "acct", 12, 80, "cover"), "http://x");
    expect(sizedLive.searchParams.get("w")).toBe(String(thumbWidth(80)));
    expect(sizedLive.searchParams.get("fit")).toBe("cover");

    expect(withThumbParams("/t/1", 240, "cover")).toBe("/t/1");
    expect(mirrorThumbSrc("acct", 5, false, 320, "cover")).toContain("w=320&fit=cover");
  });
});
