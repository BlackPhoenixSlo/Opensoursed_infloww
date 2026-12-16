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
  const request = (path: string, init?: RequestInit): Promise<Response> | undefined => {
    let out: Promise<Response> | undefined;
    onFetch({ request: new Request(ORIGIN + path, init), respondWith: (p: Promise<Response>) => { out = p; } });
    return out;
  };
  return { cache, fetch, request };
}

const keyFor = (h: string, extra = "") => `${ORIGIN}/img-cache-key?k=h&id=${encodeURIComponent(h)}&a=A${extra}`;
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

  it("an actor 401 renews oi_actor once and retries; other 401s and a denied renew pass through", async () => {
    const path = (r: Request | string) => (typeof r === "string" ? r : r.url).replace(ORIGIN, "");
    let img = 0;
    const sw = load(async (req) => {
      if (path(req) === "/auth/actor") return new Response("{}", { status: 200 });
      return img++ ? new Response("net") : Response.json({ detail: { error: "actor_revoked" } }, { status: 401 });
    });
    const ok = await sw.request("/img/by-hash/r1?account_id=A");
    expect(ok!.status).toBe(200);
    expect(sw.fetch.mock.calls.map(([r]) => path(r))).toEqual(
      ["/img/by-hash/r1?account_id=A", "/auth/actor", "/img/by-hash/r1?account_id=A"]);

    const plain = load(async () => Response.json({ detail: "sign in required" }, { status: 401 }));
    expect((await plain.request("/img/by-hash/r2?account_id=A"))!.status).toBe(401);
    expect(plain.fetch).toHaveBeenCalledTimes(1);

    const denied = load(async (req) => (path(req) === "/auth/actor"
      ? new Response("{}", { status: 401 }) : Response.json({ detail: { error: "actor_revoked" } }, { status: 401 })));
    expect((await denied.request("/img/by-hash/r3?account_id=A"))!.status).toBe(401);
    expect(denied.fetch).toHaveBeenCalledTimes(2);
  });

  it("does not intercept /img/scrub", () => {
    const sw = load(async () => new Response("net"));
    expect(sw.request("/img/scrub?u=x")).toBeUndefined();
    expect(sw.request("/img/scrub/frame/1.jpg")).toBeUndefined();
  });

  it("NMP guard: separates cache entries by w and fit so thumbs never poison full-size lightbox", async () => {
    const sw = load(async (req) => {
      const u = new URL(req.url);
      return new Response(`w=${u.searchParams.get("w") || "full"}:${u.searchParams.get("fit") || "none"}`, { status: 200 });
    });
    const thumb = await (await sw.request("/img?u=https%3A%2F%2Fcdn.test%2Fa.jpg%3FPolicy%3D1&account_id=A&w=160&fit=contain"))!.text();
    const cover = await (await sw.request("/img?u=https%3A%2F%2Fcdn.test%2Fa.jpg%3FPolicy%3D2&account_id=A&w=320&fit=cover"))!.text();
    const full = await (await sw.request("/img?u=https%3A%2F%2Fcdn.test%2Fa.jpg%3FPolicy%3D3&account_id=A"))!.text();
    expect(thumb).toBe("w=160:contain");
    expect(cover).toBe("w=320:cover");
    expect(full).toBe("w=full:none");
    expect(sw.fetch).toHaveBeenCalledTimes(3);
    expect(await (await sw.request("/img?u=https%3A%2F%2Fcdn.test%2Fa.jpg%3FPolicy%3D9&account_id=A&w=160&fit=contain"))!.text()).toBe("w=160:contain");
    expect(sw.fetch).toHaveBeenCalledTimes(3);
  });

  it("NMP guard: skips caching Cache-Control: no-store responses on initial miss and stale revalidation", async () => {
    let calls = 0;
    const sw = load(async () => {
      calls += 1;
      if (calls === 1) {
        return new Response("orig-fallback", { status: 200, headers: { "cache-control": "no-store" } });
      }
      return new Response("webp-thumb", { status: 200, headers: { "cache-control": "private, max-age=86400" } });
    });
    const path = "/img?u=https%3A%2F%2Fcdn.test%2Fb.jpg%3FPolicy%3D1&account_id=A&w=240&fit=cover";
    expect(await (await sw.request(path))!.text()).toBe("orig-fallback");
    await settle();
    expect(sw.cache.put).not.toHaveBeenCalled();
    expect(sw.cache.entries.size).toBe(0);

    expect(await (await sw.request(path))!.text()).toBe("webp-thumb");
    await settle();
    expect(sw.cache.put).toHaveBeenCalledTimes(1);
    expect(sw.fetch).toHaveBeenCalledTimes(2);

    const swStale = load(async () => new Response("orig-fallback", { status: 200, headers: { "cache-control": "no-store" } }));
    swStale.cache.entries.set(keyFor("st", "&w=240&fit=cover"), stamped("stale-webp", 8 * DAY));
    expect(await (await swStale.request("/img/by-hash/st?account_id=A&w=240&fit=cover"))!.text()).toBe("stale-webp");
    await settle();
    expect(swStale.fetch).toHaveBeenCalledTimes(1);
    expect(swStale.cache.put).not.toHaveBeenCalled();
    expect(await swStale.cache.entries.get(keyFor("st", "&w=240&fit=cover"))!.clone().text()).toBe("stale-webp");
  });

  it("NMP guard: isolates cache keys against path traversal in w, fit, and account_id", async () => {
    const sw = load(async (req) => new Response(`net:${new URL(req.url).searchParams.get("account_id")}`, { status: 200 }));
    await sw.cache.put(new Request(keyFor("secret")), stamped("acct-a-secret", 1000));
    sw.cache.put.mockClear();

    expect(await (await sw.request("/img/by-hash/secret?account_id=B&w=../A"))!.text()).toBe("net:B");
    expect(await (await sw.request("/img/by-hash/secret?account_id=B&w=240&fit=../../A"))!.text()).toBe("net:B");
    expect(await (await sw.request("/img/by-hash/secret?account_id=B/../A"))!.text()).toBe("net:B/../A");
    expect(await (await sw.request("/img/by-hash/secret?account_id=A&fit=cover"))!.text()).toBe("net:A");
    expect(await (await sw.request("/img/by-hash/secret?account_id=A&account_id=B"))!.text()).toBe("net:A");
    expect(await (await sw.request("/img/by-hash/secret?account_id=A", { headers: { "x-account-id": "B" } }))!.text()).toBe("net:A");
    expect(await (await sw.request("/img/by-hash/secret"))!.text()).toBe("net:null");
    expect(sw.fetch).toHaveBeenCalledTimes(7);
  });
});
