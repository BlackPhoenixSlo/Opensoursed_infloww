import { afterEach, describe, expect, it, vi } from "vitest";

import { runIdentityResets } from "./identityReset";
import { IMG_BLOBS_MAX, cachedImg, imgBlobCount, imgIdentity, preloadImg, rememberImg, resetImgBlobs } from "./imgBlobs";

afterEach(() => {
  resetImgBlobs();
  vi.unstubAllGlobals();
});

const img = (u: string, a = "A1", extra: Record<string, string> = {}) =>
  `/img?${new URLSearchParams({ u, account_id: a, ...extra })}`;

describe("imgIdentity", () => {
  it.each<[string, string, string | null]>([
    ["signature dropped", img("https://cdn2.onlyfans.com/files/a/b/300x300_x.jpg?Policy=p1&Signature=s1"), "A1|cdn2.onlyfans.com/files/a/b/300x300_x.jpg"],
    ["re-signed: the same", img("https://cdn2.onlyfans.com/files/a/b/300x300_x.jpg?Policy=p2&Signature=s2"), "A1|cdn2.onlyfans.com/files/a/b/300x300_x.jpg"],
    ["gallery cover variant", img("https://cdn2.onlyfans.com/files/a/b/300x300_x.jpg?Policy=p1", "A1", { w: "240", fit: "cover" }), "A1|cdn2.onlyfans.com/files/a/b/300x300_x.jpg|w=240|fit=cover"],
    ["gallery cover re-signed: same", img("https://cdn2.onlyfans.com/files/a/b/300x300_x.jpg?Policy=p2", "A1", { w: "240", fit: "cover" }), "A1|cdn2.onlyfans.com/files/a/b/300x300_x.jpg|w=240|fit=cover"],
    ["chat contain variant distinct from cover", img("https://cdn2.onlyfans.com/files/a/b/300x300_x.jpg?Policy=p1", "A1", { w: "320", fit: "contain" }), "A1|cdn2.onlyfans.com/files/a/b/300x300_x.jpg|w=320|fit=contain"],
    ["compact width variant distinct", img("https://cdn2.onlyfans.com/files/a/b/300x300_x.jpg?Policy=p1", "A1", { w: "160", fit: "contain" }), "A1|cdn2.onlyfans.com/files/a/b/300x300_x.jpg|w=160|fit=contain"],
    ["another Creator", img("https://cdn2.onlyfans.com/files/a/b/300x300_x.jpg?Policy=p1", "B"), "B|cdn2.onlyfans.com/files/a/b/300x300_x.jpg"],
    ["by-hash", "/img/by-hash/abc?account_id=A1", null],
    ["blob", "blob:http://x/1", null],
    ["no u", "/img?account_id=A1", null],
    ["bad u", img("not a url"), null],
  ])("%s", (_n, proxied, want) => {
    expect(imgIdentity(proxied)).toBe(want);
  });
});

describe("cache", () => {
  it("a load is shared; a failed one is forgotten", async () => {
    const blob = new Blob(["ok"], { type: "image/jpeg" });
    const ok = rememberImg("k1", Promise.resolve(blob));
    expect(cachedImg("k1")).toBe(ok);
    expect(await cachedImg("k1")).toBe(blob);
    await rememberImg("k2", Promise.reject(new Error("abort")));
    await Promise.resolve();
    expect(cachedImg("k2")).toBeUndefined();
  });

  it("preloadImg caches Blobs without creating unrevoked blob: URLs, stays capped, and clears on identity reset", async () => {
    const blob = new Blob(["img"], { type: "image/webp" });
    const createUrl = vi.fn(() => "blob:should-not-create");
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, blob: async () => blob })));
    const origCreate = URL.createObjectURL;
    URL.createObjectURL = createUrl;
    try {
      preloadImg(img("https://cdn2.onlyfans.com/files/a/b/p1.jpg?Policy=1"));
      await new Promise((r) => setTimeout(r, 0));
      expect(createUrl).not.toHaveBeenCalled();
      expect(imgBlobCount()).toBe(1);

      for (let i = 0; i < IMG_BLOBS_MAX + 25; i++) {
        rememberImg(`k-${i}`, Promise.resolve(blob));
      }
      expect(imgBlobCount()).toBe(IMG_BLOBS_MAX);

      runIdentityResets();
      expect(imgBlobCount()).toBe(0);
    } finally {
      URL.createObjectURL = origCreate;
    }
  });

  it("NMP guard: preloadImg sends Accept: image/webp,*/* and refuses to cache no-store fallbacks", async () => {
    const blob = new Blob(["orig"], { type: "image/jpeg" });
    const fetchSpy = vi.fn(async () => ({
      ok: true,
      headers: { get: (k: string) => (k.toLowerCase() === "cache-control" ? "no-store" : null) },
      blob: async () => blob,
    }));
    vi.stubGlobal("fetch", fetchSpy);
    const url = img("https://cdn2.onlyfans.com/files/a/b/p2.jpg?Policy=1", "A1", { w: "240", fit: "contain" });
    preloadImg(url);
    await new Promise((r) => setTimeout(r, 0));
    expect(fetchSpy).toHaveBeenCalledWith(url, expect.objectContaining({
      headers: { Accept: "image/webp,*/*" },
    }));
    expect(cachedImg(imgIdentity(url)!)).toBeUndefined();
    expect(imgBlobCount()).toBe(0);
  });
});
