// @vitest-environment node
import { readFileSync } from "node:fs";
import { join } from "node:path";
import vm from "node:vm";

import { describe, expect, it, vi } from "vitest";

const SRC = readFileSync(join(__dirname, "sw-images.js"), "utf8");
const ORIGIN = "https://app.test";
const MAX_ENTRIES = Number(/const MAX_ENTRIES = (\d+);/.exec(SRC)?.[1]);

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
  let cache = new FakeCache();
  let onFetch: (event: unknown) => void = () => {};
  let onMessage: (event: unknown) => void = () => {};
  const self = {
    location: { origin: ORIGIN },
    addEventListener: (type: string, fn: (e: unknown) => void) => {
      if (type === "fetch") onFetch = fn;
      if (type === "message") onMessage = fn;
    },
    skipWaiting: () => {},
  };
  const fetch = vi.fn(network);
  const caches = {
    open: vi.fn(async () => cache),
    keys: vi.fn(async () => []),
    delete: vi.fn(async () => {
      cache = new FakeCache();
      return true;
    }),
  };
  vm.runInContext(SRC, vm.createContext({ self, importScripts: () => {}, fetch, caches, Request, Response, Headers, URL, console }));
  const request = (path: string): Promise<Response> | undefined => {
    let out: Promise<Response> | undefined;
    onFetch({ request: new Request(ORIGIN + path), respondWith: (p: Promise<Response>) => { out = p; } });
    return out;
  };
  const clearCache = async () => {
    let p: Promise<unknown> = Promise.resolve();
    onMessage({ data: { type: "clear-cache" }, waitUntil: (w: Promise<unknown>) => { p = w; } });
    await p;
  };
  return { getCache: () => cache, fetch, caches, request, clearCache };
}

const settle = () => new Promise((r) => setTimeout(r, 15));

describe("NLW sw-images cache open & trim guards", () => {
  it("reuses caches.open handle and avoids per-put cache.keys scans during cold burst", async () => {
    const sw = load(async () => new Response("img", { status: 200 }));
    await Promise.all(
      Array.from({ length: 100 }, (_, i) => sw.request(`/img/by-hash/h${i}?account_id=A`)!),
    );
    await settle();
    for (let i = 0; i < 50; i++) {
      expect(await (await sw.request(`/img/by-hash/h${i}?account_id=A`))!.text()).toBe("img");
    }
    await settle();

    expect(sw.caches.open).toHaveBeenCalledTimes(1);
    expect(sw.getCache().put).toHaveBeenCalledTimes(100);
    expect(sw.getCache().keys.mock.calls.length).toBeLessThanOrEqual(2);
  });

  it("reopens cache after clear-cache and throttles trims at MAX_ENTRIES", async () => {
    const sw = load(async () => new Response("img", { status: 200 }));
    await sw.request("/img/by-hash/a?account_id=A");
    await settle();
    expect(sw.caches.open).toHaveBeenCalledTimes(1);

    await sw.clearCache();
    await sw.request("/img/by-hash/b?account_id=A");
    await settle();
    expect(sw.caches.open).toHaveBeenCalledTimes(2);

    const cache = sw.getCache();
    for (let i = 0; i < MAX_ENTRIES; i++) {
      cache.entries.set(`${ORIGIN}/img-cache-key?k=h&id=seed${i}&a=A`, new Response("x", { status: 200 }));
    }
    cache.keys.mockClear();
    await sw.clearCache();
    const fresh = sw.getCache();
    for (let i = 0; i < MAX_ENTRIES; i++) {
      fresh.entries.set(`${ORIGIN}/img-cache-key?k=h&id=seed${i}&a=A`, new Response("x", { status: 200 }));
    }
    for (let i = 0; i < 64; i++) {
      await sw.request(`/img/by-hash/over${i}?account_id=A`);
      await settle();
    }
    expect(fresh.keys.mock.calls.length).toBeLessThanOrEqual(3);
    expect(fresh.entries.size).toBeLessThanOrEqual(MAX_ENTRIES + 32);
  });
});
