import { afterEach, describe, expect, it, vi } from "vitest";

import { runIdentityResets } from "./identityReset";
import { IMG_BLOBS_MAX, IMG_BLOBS_MAX_BYTES, cachedImg, imgBlobCount, imgIdentity, preloadImg, rememberImgResult, resetImgBlobs } from "./imgBlobs";

const rememberImg = (key: string, load: Promise<Blob | null>) =>
  rememberImgResult(key, load.then((blob) => (blob ? { blob, cacheable: true } : null)));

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
    ["privacy keeps query", img("https://service.privacy.com.br/media/image/chat/view/same?roomId=r1&messageId=m1", "P1", { w: "320", fit: "contain" }), "P1|service.privacy.com.br/media/image/chat/view/same?roomId=r1&messageId=m1|w=320|fit=contain"],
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

  it("NMP guard: shares an in-flight no-store fallback with concurrent waiters then drops it on settle", async () => {
    const blob = new Blob(["orig-busy"], { type: "image/jpeg" });
    let resolveResp!: (v: unknown) => void;
    const fetchSpy = vi.fn(() => new Promise((r) => { resolveResp = r; }));
    vi.stubGlobal("fetch", fetchSpy);
    const url = img("https://cdn2.onlyfans.com/files/a/b/p3.jpg?Policy=1", "A1", { w: "240", fit: "contain" });
    preloadImg(url);
    const waiter = cachedImg(imgIdentity(url)!);
    expect(waiter).toBeDefined();
    resolveResp({
      ok: true,
      headers: { get: (k: string) => (k.toLowerCase() === "cache-control" ? "no-store" : null) },
      blob: async () => blob,
    });
    expect(await waiter).toBe(blob);
    await new Promise((r) => setTimeout(r, 0));
    expect(cachedImg(imgIdentity(url)!)).toBeUndefined();
    expect(imgBlobCount()).toBe(0);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it("NMP guard: concurrent Privacy chat images with distinct roomId/messageId never share a no-store blob", async () => {
    const b1 = new Blob(["fan-1"], { type: "image/jpeg" });
    const b2 = new Blob(["fan-2"], { type: "image/jpeg" });
    const resolvers: Array<() => void> = [];
    const fetchSpy = vi.fn((u: string) => new Promise((resolve) => {
      resolvers.push(() => resolve({
        ok: true,
        headers: { get: (k: string) => (k.toLowerCase() === "cache-control" ? "private, no-store" : null) },
        blob: async () => (u.includes("messageId%3Dm1") ? b1 : b2),
      }));
    }));
    vi.stubGlobal("fetch", fetchSpy);
    const u1 = img("https://service.privacy.com.br/media/image/chat/view/same?roomId=r1&messageId=m1", "P1", { w: "320", fit: "contain" });
    const u2 = img("https://service.privacy.com.br/media/image/chat/view/same?roomId=r2&messageId=m2", "P1", { w: "320", fit: "contain" });
    preloadImg(u1);
    preloadImg(u2);
    const p1 = cachedImg(imgIdentity(u1)!);
    const p2 = cachedImg(imgIdentity(u2)!);
    expect(p1).not.toBe(p2);
    resolvers.forEach((r) => r());
    expect(await p1).toBe(b1);
    expect(await p2).toBe(b2);
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it("returns an oversized blob (> IMG_BLOBS_MAX_BYTES) without evicting other entries or retaining it", async () => {
    const small = new Blob(["ok"], { type: "image/webp" });
    await rememberImg("small-1", Promise.resolve(small));
    await rememberImg("small-2", Promise.resolve(small));
    const huge = { size: IMG_BLOBS_MAX_BYTES + 1024 } as unknown as Blob;
    const got = await rememberImg("huge", Promise.resolve(huge));
    await Promise.resolve();
    expect(got).toBe(huge);
    expect(cachedImg("huge")).toBeUndefined();
    expect(cachedImg("small-1")).toBeDefined();
    expect(cachedImg("small-2")).toBeDefined();
    expect(imgBlobCount()).toBe(2);
  });
});
