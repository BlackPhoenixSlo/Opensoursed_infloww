// @vitest-environment node
import { readFileSync } from "node:fs";
import { join } from "node:path";
import vm from "node:vm";

import { describe, expect, it, vi } from "vitest";

const SRC = readFileSync(join(__dirname, "sw-images.js"), "utf8");
const ORIGIN = "https://app.test";
const DAY = 24 * 3600 * 1000;

class FakeCache {
  entries = new Map<string, Response>();
  put = vi.fn(async (req: Request, resp: Response) => {
    this.entries.delete(req.url);
    this.entries.set(req.url, resp);
  });
  match = vi.fn(async (req: Request) => this.entries.get(req.url)?.clone());
  keys = vi.fn(async () => [...this.entries.keys()].map((u) => new Request(u)));
  delete = vi.fn(async (req: Request) => this.entries.delete(req.url));
}

function load(network: (req: Request) => Promise<Response>) {
  const cache = new FakeCache();
  let onFetch: (event: unknown) => void = () => {};
  const self = {
    location: { origin: ORIGIN },
    addEventListener: (type: string, fn: (e: unknown) => void) => { if (type === "fetch") onFetch = fn; },
    skipWaiting: () => {},
  };
  const fetch = vi.fn(network);
  const caches = { open: async () => cache, keys: async () => [], delete: async () => true };
  vm.runInContext(SRC, vm.createContext({ self, importScripts: () => {}, fetch, caches, Request, Response, Headers, URL, console }));
  const request = (path: string): Promise<Response> | undefined => {
    let out: Promise<Response> | undefined;
    onFetch({ request: new Request(ORIGIN + path), respondWith: (p: Promise<Response>) => { out = p; } });
    return out;
  };
  return { cache, fetch, request };
}

const keyFor = (h: string) => `${ORIGIN}/img-cache-key/h/${h}/A`;
const stamped = (body: string, ageMs: number) =>
  new Response(body, { status: 200, headers: { "x-cached-at": new Date(Date.now() - ageMs).toUTCString() } });
const settle = () => new Promise((r) => setTimeout(r, 10));
const MAX_ENTRIES = Number(/const MAX_ENTRIES = (\d+);/.exec(SRC)?.[1]);

describe("sw-images", () => {
  it("serves fresh hits with zero cache writes", async () => {
    const sw = load(async () => new Response("net"));
    await sw.cache.put(new Request(keyFor("abc")), stamped("cached", 1000));
    sw.cache.put.mockClear();
    const N = 20;
    for (let i = 0; i < N; i++) {
      expect(await (await sw.request("/img/by-hash/abc?account_id=A"))!.text()).toBe("cached");
    }
    await settle();
    expect(sw.cache.put).toHaveBeenCalledTimes(0);
    expect(sw.fetch).not.toHaveBeenCalled();
  });

  it("trims oldest entries above MAX_ENTRIES on write", async () => {
    expect(MAX_ENTRIES).toBeGreaterThan(0);
    const sw = load(async () => new Response("net", { status: 200 }));
    for (let i = 0; i < MAX_ENTRIES; i++) sw.cache.entries.set(keyFor(`old${i}`), stamped("x", 1000));
    expect(await (await sw.request("/img/by-hash/new?account_id=A"))!.text()).toBe("net");
    await settle();
    expect(sw.cache.entries.size).toBe(MAX_ENTRIES);
    expect(sw.cache.entries.has(keyFor("old0"))).toBe(false);
    expect(sw.cache.entries.has(keyFor("old1"))).toBe(true);
    expect(sw.cache.entries.has(keyFor("new"))).toBe(true);
  });

  it("never trims on read", async () => {
    const sw = load(async () => new Response("net"));
    for (let i = 0; i < MAX_ENTRIES + 5; i++) sw.cache.entries.set(keyFor(`e${i}`), stamped("x", 1000));
    await sw.request("/img/by-hash/e0?account_id=A");
    await settle();
    expect(sw.cache.keys).not.toHaveBeenCalled();
    expect(sw.cache.entries.size).toBe(MAX_ENTRIES + 5);
  });

  it("stale hit serves cached and revalidates in background", async () => {
    const sw = load(async () => new Response("fresh", { status: 200 }));
    sw.cache.entries.set(keyFor("s"), stamped("stale", 8 * DAY));
    expect(await (await sw.request("/img/by-hash/s?account_id=A"))!.text()).toBe("stale");
    await settle();
    expect(sw.fetch).toHaveBeenCalledTimes(1);
    expect(await sw.cache.entries.get(keyFor("s"))!.clone().text()).toBe("fresh");
  });

  it("does not intercept /img/scrub", () => {
    const sw = load(async () => new Response("net"));
    expect(sw.request("/img/scrub?u=x")).toBeUndefined();
    expect(sw.request("/img/scrub/frame/1.jpg")).toBeUndefined();
  });
});
