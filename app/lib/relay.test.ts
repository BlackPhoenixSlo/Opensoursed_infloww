import { cleanup, renderHook } from "@testing-library/react";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { afterEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { resyncInvalidate } from "@/lib/resyncMark";

import {
  nextGen, API_KEY_ERROR_EVENT, ApiKeyError, RelayError, STALE_CELL_GEN_EVENT, chatListRetry, describeLoadError, isDeepRefused,
  isRateLimited, isUnknownAccount, prefetchScreenBundle, queryRetry, relay, relayFile, relayWriteIdleMs, request, resetCellGens, shownThreadError, threadRetryDelay,
  type ApiKeyErrorPayload, type RelayContext,
} from "@/lib/relay";
import { isPlatformLacks } from "@/lib/refusalDetail";
import { resetInline, seedInline } from "@/lib/inlineBoot";
import { ACTOR_RENEW_MS, resetActorRenewal } from "@/lib/actorRenew";
import { BUNDLE_TIMEOUT_MS, resetScreenBundles, useScreen } from "@/lib/screenBundle";
import { bundlePath, type Screen } from "@/lib/screenKey";
import { accountOf, routeOf } from "@/lib/cellRoute";

const INBOX: Screen = { kind: "inbox", cursor: 0 };

const err = (m: string) => new Error(m);

describe("describeLoadError", () => {
  it("reads the real 404 body a deleted fan produces", () => {
    const raw = 'upstream 404: {"error":{"code":0,"message":"User not found"}}';
    const out = describeLoadError(err(raw), { notFound: "This fan's OnlyFans account no longer exists." });
    expect(out).toBe("This fan's OnlyFans account no longer exists.");
    expect(out).not.toContain('{"error"');
    expect(out).not.toContain("upstream");
  });

  it("defaults a 404 to wording that is true ANYWHERE", () => {
    expect(describeLoadError(err("upstream 404: nope"))).toBe("OnlyFans no longer has this.");
  });

  it("separates the transient failures, because those ARE worth retrying", () => {
    expect(describeLoadError(err("upstream timeout: ..."))).toContain("timed out");
    expect(describeLoadError(err("upstream proxy_unreachable: ..."))).toContain("Can't reach");
    expect(describeLoadError(err("upstream network: ..."))).toContain("Can't reach");
    expect(describeLoadError(err("upstream 401: Access denied"))).toContain("session expired");
    expect(describeLoadError(err("upstream 403: Access denied"))).toContain("session expired");
  });

  it("never claims a transient failure is permanent", () => {
    for (const m of ["upstream timeout: x", "upstream 401: x", "upstream network: x"]) {
      expect(describeLoadError(err(m), { notFound: "GONE" })).not.toBe("GONE");
    }
  });

  it("passes an unrecognised error through rather than swallowing it", () => {
    expect(describeLoadError(err("HTTP 500"))).toBe("Couldn't refresh: HTTP 500");
  });

  const OF_429 = 'upstream 429: {"error":{"code":0,"message":"Too many requests. Please allow 1 seconds.","payload":{"retry":1}}}';
  const rateLimit = new RelayError(502, { detail: { upstream_status: 429, upstream_body: "busy" } }, OF_429);
  it("renders structured upstream throttling without promising another retry", () => {
    expect(describeLoadError(rateLimit)).toBe("OnlyFans is busy. Try again shortly.");
  });
  it.each([
    ['upstream 500: {"error":{"code":0,"message":"Something broke"}}', "Couldn't refresh: Something broke"],
    ["upstream 4290: x", "Couldn't refresh: upstream 4290: x"],
  ])("%s -> %s (never the raw JSON)", (raw, want) => {
    const out = describeLoadError(err(raw), { notFound: "GONE" });
    expect(out).toBe(want);
    expect(out).not.toContain("{");
  });

  it.each([
    [err(OF_429), false],
    [new RelayError(429, null), true],
    [rateLimit, true],
    [err("upstream 404: x"), false],
    [err("HTTP 500"), false],
    [null, false],
    [undefined, false],
  ])("isRateLimited(%s) = %s", (e, want) => {
    expect(isRateLimited(e)).toBe(want);
  });

  it("survives a null/blank error without rendering 'undefined'", () => {
    expect(describeLoadError(null)).toBe("Couldn't refresh: unknown error");
    expect(describeLoadError(undefined)).toBe("Couldn't refresh: unknown error");
    expect(describeLoadError({})).toBe("Couldn't refresh: unknown error");
  });
});


const KEY_PAYLOAD: ApiKeyErrorPayload = {
  error: "api_key_invalid", feature: "Vault describe", provider: "deepinfra",
  fix_url: "/settings/ai-keys",
  message: "Vault describe stopped: DeepInfra rejected the API key (wrong or revoked).",
  fix: "Paste the right key in Settings › AI keys.",
};

function answer(status: number, body: unknown) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body), { status })));
}

describe("parseResponse › API-key errors", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("maps a 424 api_key_* body to ApiKeyError carrying the relay's payload", async () => {
    answer(424, { detail: KEY_PAYLOAD });
    const seen: unknown[] = [];
    const on = (e: Event) => seen.push((e as CustomEvent).detail);
    window.addEventListener(API_KEY_ERROR_EVENT, on);
    const err = (await relay.post("/admin/vault-ai/describe", { account_id: "a", media_id: 1 })
      .catch((e: unknown) => e)) as ApiKeyError;
    window.removeEventListener(API_KEY_ERROR_EVENT, on);

    expect(err).toBeInstanceOf(ApiKeyError);
    expect(err).toBeInstanceOf(RelayError);
    expect(err.status).toBe(424);
    expect(err.payload).toEqual(KEY_PAYLOAD);
    expect(err.message).toBe(KEY_PAYLOAD.message);
    expect(seen).toEqual([KEY_PAYLOAD]);
  });

  it("reads a Fanvue dead grant's reauth_required as the server's message, else Reconnect {Platform}", async () => {
    answer(502, { detail: { error: "reauth_required", message: "Reconnect Fanvue" } });
    const err = await relay.get("/api/of/v2/chats?limit=10").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(RelayError);
    expect(describeLoadError(err as RelayError, { platformLabel: "Fanvue" })).toBe("Reconnect Fanvue");
    expect(describeLoadError(err as RelayError)).toBe("Reconnect Fanvue");
    answer(502, { detail: { error: "reauth_required" } });
    const bare = await relay.get("/api/of/v2/chats?limit=10").catch((e: unknown) => e);
    expect(describeLoadError(bare as RelayError, { notFound: "GONE", platformLabel: "Fanvue" })).toBe("Reconnect Fanvue");
    expect(describeLoadError(bare as RelayError)).toBe("Reconnect OnlyFans");
  });

  it("reads the relay's 502-wrapped OF 429 on a thread head as rate limited: named, retried once after 5 s", async () => {
    const of429 = '{"error": {"code": 429, "message": "Too many requests."}}';
    answer(502, { detail: { upstream_status: 429, upstream_body: of429 } });
    const e = await relay.get("/api/of/v2/chats/77/messages?limit=30&order=desc&peek=1").catch((x: unknown) => x) as RelayError;
    expect([e.status, e.upstreamStatus, isRateLimited(e)]).toEqual([502, 429, true]);
    expect(describeLoadError(e)).toBe("OnlyFans is busy. Try again shortly.");
    expect(threadRetryDelay(0, e)).toBe(5_000);
    expect(queryRetry(0, e)).toBe(true);
    expect(queryRetry(1, e)).toBe(false);
  });

  it("names the Platform in the load errors, OnlyFans when none is given", async () => {
    answer(503, { detail: { upstream_status: 429, upstream_body: "rate_limited" } });
    const busy = await relay.get("/api/of/v2/chats?limit=10").catch((e: unknown) => e) as RelayError;
    expect(describeLoadError(busy, { platformLabel: "Fanvue" })).toBe("Fanvue is busy. Try again shortly.");
    expect(describeLoadError(busy)).toBe("OnlyFans is busy. Try again shortly.");
    answer(404, { detail: { upstream_status: 404, upstream_body: "unknown_alias" } });
    const gone = await relay.get("/api/of/v2/chats/1/messages").catch((e: unknown) => e) as RelayError;
    expect(describeLoadError(gone, { platformLabel: "Fanvue" })).toBe("Fanvue no longer has this.");
    expect(describeLoadError(gone)).toBe("OnlyFans no longer has this.");
    expect(describeLoadError(err("upstream 401: x"), { platformLabel: "Fanvue" })).toBe("This account's Fanvue session expired.");
    expect(describeLoadError(err("upstream timeout: x"), { platformLabel: "Fanvue" })).toBe("Fanvue timed out.");
    expect(describeLoadError(err("upstream 401: x"), { platform: "fanvue" })).toBe("This account's Fanvue session expired.");
    expect(describeLoadError(err("upstream timeout: x"), { platform: "fansly" })).toBe("Fansly timed out.");
  });

  it("reads a 501 as the refusal text for the Creator's Platform, in both body forms", async () => {
    answer(501, { detail: "platform_lacks:pin_message" });
    const lacks = await relay.get("/api/of/v2/chats/1/pinned").catch((e: unknown) => e) as RelayError;
    expect(describeLoadError(lacks, { platform: "fanvue" })).toBe("Fanvue has no message pinning");
    expect(describeLoadError(lacks)).toBe("Couldn't refresh: platform_lacks:pin_message");
    expect(describeLoadError(lacks, { platform: "onlyfans" })).toBe("Couldn't refresh: platform_lacks:pin_message");
    answer(501, { ok: false, error: "fanvue", detail: "platform_lacks:made_up_method" });
    const shim = await relay.get("/api/of/v2/chats?limit=10").catch((e: unknown) => e) as RelayError;
    expect(describeLoadError(shim, { platform: "fanvue" })).toBe("made up method: not on Fanvue");
    answer(501, { detail: "chat search: not on this platform" });
    const prose = await relay.get("/api/of/v2/chats/1/search").catch((e: unknown) => e) as RelayError;
    expect(describeLoadError(prose, { platform: "fanvue", notFound: "GONE" })).toBe("chat search: not on Fanvue");
    expect(describeLoadError(prose)).toBe("Couldn't refresh: chat search: not on this platform");
    answer(501, { detail: { blocked_reason: "Fanvue has no message pinning", error: "platform_lacks" } });
    const blocked = await relay.get("/api/of/v2/chats/1/pinned").catch((e: unknown) => e) as RelayError;
    expect(describeLoadError(blocked, { platform: "fanvue" })).toBe("Fanvue has no message pinning");
    answer(501, null);
    const bare = await relay.get("/api/of/v2/chats/1/pinned").catch((e: unknown) => e) as RelayError;
    expect(describeLoadError(bare, { platform: "fanvue" })).toMatch(/^Couldn't refresh: /);
  });

  it("names the Platform on a generic upstream 5xx for non-OnlyFans Creators; OnlyFans copy unchanged", () => {
    expect(describeLoadError(err("upstream 500: upstream_error"), { platform: "fanvue" })).toBe("Fanvue had a problem loading this. Try again shortly.");
    expect(describeLoadError(err("upstream 503: unavailable"), { platform: "fansly" })).toBe("Fansly had a problem loading this. Try again shortly.");
    expect(describeLoadError(err("upstream 500: upstream_error"))).toBe("Couldn't refresh: upstream 500: upstream_error");
    expect(describeLoadError(err("upstream 500: upstream_error"), { platform: "onlyfans" })).toBe("Couldn't refresh: upstream 500: upstream_error");
  });

  it("reads Fanvue's Insufficient scopes prose as Reconnect {Platform}, never a session expiry", () => {
    expect(describeLoadError(err("upstream 403: Insufficient scopes"), { platform: "fanvue" })).toBe("Reconnect Fanvue");
    expect(describeLoadError(err("upstream 403: Insufficient scopes"))).toBe("This account's OnlyFans session expired.");
    expect(describeLoadError(err("upstream 403: Insufficient scopes"), { platform: "onlyfans" })).toBe("This account's OnlyFans session expired.");
    expect(describeLoadError(err("upstream 403: Access denied"))).toBe("This account's OnlyFans session expired.");
  });

  it.each<[string, unknown, boolean]>([
    ["501 refusal", new RelayError(501, { detail: "platform_lacks:search_chat" }, "platform_lacks:search_chat"), true],
    ["501 prose", new RelayError(501, { detail: "x: not on this platform" }, "x: not on this platform"), true],
    ["platform_lacks detail on a 4xx", new RelayError(422, { detail: "platform_lacks:locked_text" }, "platform_lacks:locked_text"), true],
    ["other 502", new RelayError(502, {}), false],
    ["plain Error", err("platform_lacks:x"), false],
  ])("isPlatformLacks: %s → %s", (_n, e, want) => {
    expect(isPlatformLacks(e)).toBe(want);
  });

  it("leaves every other error a plain RelayError, with no toast", async () => {
    answer(429, { detail: { error: "daily_cap_reached" } });
    const on = vi.fn();
    window.addEventListener(API_KEY_ERROR_EVENT, on);
    const err = await relay.get("/x").catch((e: unknown) => e);
    window.removeEventListener(API_KEY_ERROR_EVENT, on);
    expect(err).toBeInstanceOf(RelayError);
    expect(err).not.toBeInstanceOf(ApiKeyError);
    expect(on).not.toHaveBeenCalled();
  });
});


describe("request › send order support", () => {
  afterEach(() => vi.unstubAllGlobals());
  const answer = async (headers: Record<string, string>, status = 200, ctx: RelayContext = { opId: "a", ordered: undefined }) => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status, headers })));
    await request("/api/of/v2/chats/1/messages", { method: "POST", body: "{}" }, ctx).catch(() => {});
    return ctx.ordered;
  };

  it("reports each send's own answer onto its context, a refusal included", async () => {
    expect(await answer({ "X-After-Op": "1" })).toBe(true);
    expect(await answer({ "X-After-Op": "1" }, 200, { opId: "b" })).toBeUndefined();
    expect(await answer({})).toBe(false);
    expect(await answer({ "X-After-Op": "1" }, 409)).toBe(true);
    expect(await answer({}, 502)).toBe(false);
  });
});


describe("request › write activity", () => {
  afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });
  it("a non-GET in flight reads as busy, then idle time counts from when it finished; GETs never count", async () => {
    vi.useFakeTimers();
    let answer: (r: Response) => void = () => {};
    vi.stubGlobal("fetch", vi.fn((_u: string, init?: RequestInit) => init?.method === "POST"
      ? new Promise<Response>((r) => { answer = r; }) : Promise.resolve(new Response("{}"))));
    vi.advanceTimersByTime(120_000);
    const before = relayWriteIdleMs();
    await request("/admin/x", { method: "GET" }).catch(() => {});
    expect(relayWriteIdleMs()).toBeGreaterThanOrEqual(before);
    const post = request("/api/of/v2/chats/1/messages", { method: "POST", body: "{}" }).catch(() => {});
    await vi.advanceTimersByTimeAsync(0);
    expect(relayWriteIdleMs()).toBe(0);
    vi.advanceTimersByTime(5_000);
    expect(relayWriteIdleMs()).toBe(0);
    answer(new Response("{}"));
    await post;
    vi.advanceTimersByTime(61_000);
    expect(relayWriteIdleMs()).toBe(61_000);
  });
});

describe("request › cache mode", () => {
  afterEach(() => vi.unstubAllGlobals());
  const modeOf = async (ctx?: Parameters<typeof relay.get>[1], init: RequestInit = { method: "GET" }) => {
    const f = vi.fn(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", f);
    await request("/api/of/v2/users/me", init, ctx);
    return (f.mock.calls[0] as unknown as [string, RequestInit])[1].cache;
  };

  it("sends a Creator-scoped call with cache: no-store, so N Creators' calls run in parallel", async () => {
    expect(await modeOf({ accountId: "123" })).toBe("no-store");
  });

  it("reads the scope from the sent headers, so a caller's own X-Account-Id skips the cache too", async () => {
    expect(await modeOf(undefined, { method: "GET", headers: { "X-Account-Id": "123" } })).toBe("no-store");
  });

  it("lets a caller's own init.cache win", async () => {
    expect(await modeOf({ accountId: "123" }, { method: "GET", cache: "default" })).toBe("default");
  });

  it("leaves an unscoped call on the browser's default cache", async () => {
    expect(await modeOf()).toBeUndefined();
  });
});

describe("request › maxAge", () => {
  afterEach(() => vi.unstubAllGlobals());
  it.each<[string, string, number | undefined, string]>([
    ["appended", "/api/of/v2/users/me", 1800, "/api/of/v2/users/me?max_age=1800"],
    ["absent", "/api/of/v2/users/me", undefined, "/api/of/v2/users/me"],
    ["a caller's own wins", "/api/of/v2/users/me?max_age=60", 1800, "/api/of/v2/users/me?max_age=60"],
  ])("%s", async (_name, path, maxAge, want) => {
    const f = vi.fn(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", f);
    await request(path, { method: "GET" }, { accountId: "123", maxAge });
    expect((f.mock.calls[0] as unknown as [string])[0]).toMatch(new RegExp(`${want.replace("?", "\\?")}$`));
  });
});

describe("request › a failed screen bundle's reads keep a slot (slop fan-list-chips 2026-11-07)", () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); resetScreenBundles(); });

  it("two hung rail feeds of a Creator never hold back its chat list once the bundle failed", async () => {
    const sent: string[] = [];
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      sent.push(url.split("?")[0]);
      if (url.startsWith("/admin/screens/")) return Promise.resolve(new Response("{}", { status: 404 }));
      if (url.startsWith("/api/of/v2/chats")) return Promise.resolve(new Response('{"list":[],"hasMore":false}'));
      return new Promise<Response>(() => {});
    }));
    renderHook(() => useScreen(INBOX));
    await prefetchScreenBundle(INBOX);
    const bg = { accountId: "a", priority: "background" as const };
    void relay.get("/api/of/v2/users/notifications?limit=10", bg);
    void relay.get("/api/of/v2/users/notifications?limit=10&type=tip", bg);
    await expect(relay.get("/api/of/v2/chats?limit=25&offset=0&order=recent", bg))
      .resolves.toEqual({ list: [], hasMore: false });
    expect(sent).toEqual(["/admin/screens/inbox", "/api/of/v2/users/notifications", "/api/of/v2/chats"]);
  });

  it("a stalled inline bundle answer times out at BUNDLE_TIMEOUT_MS too: a miss, the read goes out per Creator", async () => {
    const timer = new AbortController();
    vi.spyOn(AbortSignal, "timeout").mockReturnValue(timer.signal);
    const sent: string[] = [];
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      if (!url.includes("/notifications")) sent.push(url.split("?")[0]);
      return Promise.resolve(new Response('{"list":[],"hasMore":false}'));
    }));
    try {
      seedInline({ [bundlePath(INBOX)]: new Promise(() => {}) });
      renderHook(() => useScreen(INBOX));
      const page = relay.get("/api/of/v2/chats?limit=25&offset=0&order=recent", { accountId: "a" });
      await new Promise((r) => setTimeout(r, 0));
      expect(sent).toEqual([]);
      timer.abort(new DOMException("timed out", "TimeoutError"));
      await expect(page).resolves.toEqual({ list: [], hasMore: false });
      expect(sent).toEqual(["/api/of/v2/chats"]);
    } finally {
      resetInline();
    }
  });

  it.each([
    { name: "a slow bundle (5 s, past the old 3 s) still answers: no per-Creator read", answerMs: 5_000 as number | null },
    { name: "a true hang is a miss at BUNDLE_TIMEOUT_MS: the read goes out per Creator", answerMs: null },
  ])("$name", async ({ answerMs }) => {
    vi.useFakeTimers();
    try {
      vi.spyOn(AbortSignal, "timeout").mockImplementation((ms) => {
        const c = new AbortController();
        setTimeout(() => c.abort(new DOMException("timed out", "TimeoutError")), ms);
        return c.signal;
      });
      const bundle = { answers: [{ accountId: "a", read: "chats", body: { list: ["b"], hasMore: false } }] };
      const sent: string[] = [];
      vi.stubGlobal("fetch", vi.fn((url: string, init: RequestInit) => {
        if (!url.includes("/notifications")) sent.push(url.split("?")[0]);
        if (!url.startsWith("/admin/screens/")) return Promise.resolve(new Response('{"list":[],"hasMore":false}'));
        return new Promise<Response>((res, rej) => {
          init.signal!.addEventListener("abort", () => rej(init.signal!.reason));
          if (answerMs != null) setTimeout(() => res(new Response(JSON.stringify(bundle))), answerMs);
        });
      }));
      renderHook(() => useScreen(INBOX));
      const page = relay.get("/api/of/v2/chats?limit=25&offset=0&order=recent", { accountId: "a" });
      await vi.advanceTimersByTimeAsync(answerMs ?? BUNDLE_TIMEOUT_MS - 1);
      if (answerMs == null) {
        expect(sent).toEqual(["/admin/screens/inbox"]);
        await vi.advanceTimersByTimeAsync(1);
      }
      await expect(page).resolves.toEqual(answerMs != null ? bundle.answers[0].body : { list: [], hasMore: false });
      expect(sent).toEqual(answerMs != null ? ["/admin/screens/inbox"] : ["/admin/screens/inbox", "/api/of/v2/chats"]);
    } finally {
      vi.useRealTimers();
    }
  });
});


describe("chat-list caller and intent", () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); resetScreenBundles(); });
  const CHATS = "/api/of/v2/chats?limit=25&offset=100&order=recent";
  const sentWith = () => {
    const sent: Array<{ path: string; caller: string | null; intent: string | null }> = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
      const h = new Headers(init.headers);
      sent.push({ path: url.split("?")[0], caller: h.get("X-List-Caller"), intent: h.get("X-List-Intent") });
      return new Response(url.startsWith("/admin/screens/") ? '{"answers":[]}' : '{"list":[],"hasMore":false}');
    }));
    return sent;
  };

  it.each<[string, Parameters<typeof relay.get>[1], string | null, string | null]>([
    ["untagged", { accountId: "a" }, null, null],
    ["caller only", { accountId: "a", caller: "autofill" }, "autofill", null],
    ["caller and explicit intent", { accountId: "a", caller: "loadmore", intent: "explicit" }, "loadmore", "explicit"],
  ])("headers: %s", async (_n, ctx, caller, intent) => {
    const sent = sentWith();
    await relay.get(CHATS, ctx);
    expect(sent).toEqual([{ path: "/api/of/v2/chats", caller, intent }]);
  });

  it("an explicit read skips the screen bundle; an automatic one starts it, and the bundle carries its caller", async () => {
    const sent = sentWith();
    renderHook(() => useScreen(INBOX));
    await relay.get(CHATS, { accountId: "a", caller: "scroll", intent: "explicit" });
    expect(sent).toEqual([{ path: "/api/of/v2/chats", caller: "scroll", intent: "explicit" }]);
    sent.length = 0;
    await relay.get(CHATS, { accountId: "a", caller: "replay" });
    expect(sent[0]).toEqual({ path: "/admin/screens/inbox", caller: "replay", intent: null });
  });

  const refused = new RelayError(428, { detail: "Reload the page to load older chats." });
  const busy = new RelayError(502, { detail: { upstream_status: 429, upstream_body: "busy" } });
  it.each<[string, unknown, number, boolean, boolean]>([
    ["428 refused", refused, 0, true, false],
    ["429 busy", busy, 0, false, false],
    ["other error, first failure", new RelayError(502, {}), 0, false, true],
    ["other error, second failure", new RelayError(502, {}), 1, false, false],
    ["unknown account", new RelayError(404, { detail: { error: "unknown_account", message: "Unknown account_id '1'" } }), 0, false, false],
    ["other 404", new RelayError(404, { detail: "Not Found" }), 0, false, true],
    ["501 platform refusal, first failure", new RelayError(501, { detail: "platform_lacks:x" }, "platform_lacks:x"), 0, false, false],
    ["body-less 501, first failure", new RelayError(501, null), 0, false, false],
  ])("%s: deep refused %s, retried %s", (name, e, failures, deep, retried) => {
    expect(isDeepRefused(e)).toBe(deep);
    expect(isUnknownAccount(e)).toBe(name === "unknown account");
    expect(chatListRetry(failures, e)).toBe(retried);
  });

  it.each<[string, unknown, number, boolean]>([
    ["Fanvue not_built 501 (users/list)", new RelayError(501, { detail: "not_built:list_users" }, "not_built:list_users"), 0, false],
    ["platform_lacks refusal", new RelayError(400, { detail: "platform_lacks:x" }, "platform_lacks:x"), 0, false],
    ["503 bad_session, first failure", new RelayError(503, { detail: { error: "bad_session" } }), 0, true],
    ["503 bad_session, second failure", new RelayError(503, { detail: { error: "bad_session" } }), 1, false],
    ["network error, first failure", new Error("network"), 0, true],
    ["429 busy, first failure", busy, 0, true],
    ["429 busy, second failure", busy, 1, false],
  ])("default query retry: %s -> retried %s", (_name, e, failures, retried) => {
    expect(queryRetry(failures, e)).toBe(retried);
  });

  it.each<[string, unknown, number, number]>([
    ["429 busy", busy, 0, 5000],
    ["bare 429", new RelayError(429, {}), 0, 5000],
    ["other error, first failure", new RelayError(502, {}), 0, 1000],
    ["other error, second failure", new RelayError(502, {}), 1, 2000],
  ])("thread head retry delay: %s -> %s ms", (_name, e, failures, delay) => {
    expect(threadRetryDelay(failures, e)).toBe(delay);
  });

  const other = new RelayError(502, {});
  it.each<[string, boolean, { isError: boolean; error: unknown; failureReason: unknown }, unknown]>([
    ["429 retry waits, saved rows only", true, { isError: false, error: null, failureReason: busy }, busy],
    ["429 retry waits, live thread", false, { isError: false, error: null, failureReason: busy }, null],
    ["429 retry spent, saved rows only", true, { isError: true, error: busy, failureReason: busy }, busy],
    ["429 retry spent, live thread", false, { isError: true, error: busy, failureReason: busy }, null],
    ["other failure retry waits", true, { isError: false, error: null, failureReason: other }, null],
    ["other failure spent, saved rows only", true, { isError: true, error: other, failureReason: other }, other],
    ["other failure spent, live thread", false, { isError: true, error: other, failureReason: other }, other],
    ["first load", true, { isError: false, error: null, failureReason: null }, null],
    ["retry succeeded", false, { isError: false, error: null, failureReason: null }, null],
  ])("thread error shown: %s", (_name, savedOnly, q, shown) => {
    expect(shownThreadError(q, savedOnly)).toBe(shown);
  });
});

describe("request › background queue", () => {
  afterEach(() => vi.unstubAllGlobals());

  it.each([
    { name: "an unqueued read goes out at once, still X-Priority: background", unqueued: true, sent: true },
    { name: "a normal background read waits for a slot", unqueued: false, sent: false },
  ])("$name", async ({ unqueued, sent }) => {
    const ac = new AbortController();
    const f = vi.fn((_url: string, init: RequestInit) => new Promise<Response>((_, reject) => {
      if (init.signal?.aborted) reject(init.signal.reason);
      init.signal?.addEventListener("abort", () => reject(init.signal!.reason), { once: true });
    }));
    vi.stubGlobal("fetch", f);
    const bg = { accountId: "q1", priority: "background" } as const;
    const calls = [
      request("/api/of/v2/payouts/transactions", { signal: ac.signal }, bg),
      request("/api/of/v2/payouts/tips", { signal: ac.signal }, bg),
      request("/api/of/v2/payouts/chargebacks", { signal: ac.signal }, bg),
      request("/api/of/v2/lists", { signal: ac.signal }, { ...bg, unqueued }),
    ].map((p) => p.catch(() => null));
    try {
      await vi.waitFor(() => expect(f.mock.calls.length).toBeGreaterThanOrEqual(1));
      for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0));
      const payouts = f.mock.calls.filter((c) => c[0].includes("/payouts/")).length;
      expect(payouts).toBeGreaterThanOrEqual(1);
      expect(payouts).toBeLessThan(3);
      const q = f.mock.calls.find((c) => c[0] === "/api/of/v2/lists");
      expect(!!q).toBe(sent);
      if (q) expect(new Headers(q[1].headers).get("X-Priority")).toBe("background");
    } finally {
      ac.abort();
      await Promise.all(calls);
    }
  });
});

describe("cell mode", () => {
  const meta = () => {
    const m = document.createElement("meta");
    m.name = "oi-cells";
    document.head.append(m);
    resetCellFlagForTests();
  };
  const answer = (gen: string | null, status = 200, body: unknown = {}) =>
    vi.fn(async (_u: string, _i: RequestInit) => new Response(JSON.stringify(body), {
      status, headers: gen ? { "X-Cell-Gen": gen } : {},
    }));
  const relayCalls = (f: ReturnType<typeof answer>) => f.mock.calls.filter((c) => !c[0].startsWith("/auth/actor") && !c[0].startsWith("/auth/cells"));
  afterEach(() => {
    document.head.querySelectorAll('meta[name="oi-cells"]').forEach((m) => m.remove());
    resetCellFlagForTests();
    vi.unstubAllGlobals();
    vi.useRealTimers();
    resetCellGens();
    resetActorRenewal();
  });

  const byUrl = (routes: Record<string, number[]>) => vi.fn(async (u: string, _i: RequestInit) => {
    const key = Object.keys(routes).find((k) => u.startsWith(k))!;
    const status = routes[key].length > 1 ? routes[key].shift()! : routes[key][0];
    return new Response(JSON.stringify(status === 200 ? {} : { detail: { error: "actor_stale" } }), { status });
  });
  const urls = (f: ReturnType<typeof byUrl>) => f.mock.calls.map((c) => c[0].split("?")[0]);

  it("a 401 renews oi_actor on control once, then retries the call", async () => {
    meta();
    const f = byUrl({ "/auth/actor": [200], "/admin/chats/recent": [200, 401, 200] });
    vi.stubGlobal("fetch", f);
    await relay.get("/admin/chats/recent?account_id=1");
    await relay.get("/admin/chats/recent?account_id=900539700124344320");
    expect(urls(f)).toEqual(["/auth/actor", "/admin/chats/recent", "/admin/chats/recent", "/auth/actor", "/admin/chats/recent"]);
    expect(f.mock.calls[3][1]).toMatchObject({ method: "POST", credentials: "same-origin" });
  });

  it("a 401 sent while the page's first mint is in flight waits for that mint, no second POST", async () => {
    meta();
    const f = byUrl({ "/auth/actor": [200], "/admin/chats/recent": [401, 200] });
    vi.stubGlobal("fetch", f);
    await relay.get("/admin/chats/recent?account_id=900539700124344320");
    expect(urls(f)).toEqual(["/auth/actor", "/admin/chats/recent", "/admin/chats/recent"]);
  });

  it("parallel 401s share one renewal; a failed renewal returns the 401 without a retry", async () => {
    meta();
    const f = byUrl({ "/auth/actor": [200], "/admin/chats/recent": [401, 401, 200] });
    vi.stubGlobal("fetch", f);
    await Promise.all([relay.get("/admin/chats/recent?account_id=1"), relay.get("/admin/chats/recent?account_id=2")]);
    expect(urls(f).filter((u) => u === "/auth/actor")).toHaveLength(1);
    const g = byUrl({ "/auth/actor": [401], "/admin/chats/recent": [401] });
    vi.stubGlobal("fetch", g);
    const heard = vi.fn();
    window.addEventListener(STALE_CELL_GEN_EVENT, heard, { once: true });
    await expect(relay.get("/admin/chats/recent?account_id=1")).rejects.toMatchObject({ status: 401 });
    expect(urls(g)).toEqual(["/admin/chats/recent", "/auth/actor"]);
    expect(heard.mock.calls[0]?.[0].detail).toMatchObject({ reason: "actor_stale" });
    const h = byUrl({ "/auth/me": [401] });
    vi.stubGlobal("fetch", h);
    await expect(relay.get("/auth/me")).rejects.toMatchObject({ status: 401 });
    expect(urls(h)).toEqual(["/auth/me"]);
  });

  it("mints before the first cell-mode call of a page, then renews every hour", async () => {
    vi.useFakeTimers();
    vi.spyOn(Math, "random").mockReturnValue(0.5);
    meta();
    const f = byUrl({ "/auth/actor": [200], "/admin/chats/recent": [200] });
    vi.stubGlobal("fetch", f);
    await relay.get("/admin/chats/recent?account_id=1");
    await relay.get("/admin/chats/recent?account_id=2");
    await vi.advanceTimersByTimeAsync(ACTOR_RENEW_MS - 1);
    expect(urls(f)).toEqual(["/auth/actor", "/admin/chats/recent", "/admin/chats/recent"]);
    await vi.advanceTimersByTimeAsync(1);
    await vi.advanceTimersByTimeAsync(ACTOR_RENEW_MS);
    expect(urls(f)).toEqual(["/auth/actor", "/admin/chats/recent", "/admin/chats/recent", "/auth/actor", "/auth/actor"]);
    vi.mocked(Math.random).mockRestore();
  });

  it("env unset: a 401 is returned as is, no renewal, no timer", async () => {
    vi.useFakeTimers();
    const f = byUrl({ "/auth/actor": [200], "/admin/chats/recent": [401] });
    vi.stubGlobal("fetch", f);
    await expect(relay.get("/admin/chats/recent?account_id=1")).rejects.toMatchObject({ status: 401 });
    await vi.advanceTimersByTimeAsync(ACTOR_RENEW_MS * 2);
    expect(urls(f)).toEqual(["/admin/chats/recent"]);
  });

  it("refuses an unclassified call that names no Creator, before any fetch", async () => {
    meta();
    const f = answer(null);
    vi.stubGlobal("fetch", f);
    await expect(relay.post("/admin/mass-messages/1/cancel")).rejects.toMatchObject({
      status: 400, body: { detail: { error: "account_required" } },
    });
    await expect(relay.get("/api/of/v2/users/me")).rejects.toMatchObject({ status: 400 });
    await expect(relayFile("/admin/reports/run", undefined, {})).rejects.toMatchObject({ status: 400 });
    expect(f).not.toHaveBeenCalled();
  });

  it("lets control, account-named, cell-named and app calls through", async () => {
    meta();
    const f = answer(null);
    vi.stubGlobal("fetch", f);
    await relay.get("/auth/me");
    await relay.post("/admin/mass-messages/1/cancel", undefined, { accountId: "900539700124344321" });
    await relay.get("/admin/screens/inbox", { cellId: "s02" });
    await relay.get("/api/assistant");
    expect(relayCalls(f)).toHaveLength(4);
    expect(new Headers(relayCalls(f)[2][1].headers).get("X-Cell-Id")).toBe("s02");
  });

  it("echoes the Creator's X-Cell-Gen on writes only, per Creator", async () => {
    meta();
    const f = answer("3");
    vi.stubGlobal("fetch", f);
    await relay.get("/api/of/v2/users/me", { accountId: "900539700124344320" });
    await relay.post("/admin/messages/900539700124344320/x", {});
    await relay.get("/api/of/v2/users/me", { accountId: "900539700124344320" });
    await relay.post("/admin/messages/900539700124344321/x", {});
    const sent = relayCalls(f).map((c) => new Headers(c[1].headers).get("X-Cell-Gen"));
    expect(sent).toEqual([null, "3", null, null]);
  });

  it("keeps the generation of the read that supplied mutation ids", async () => {
    meta();
    vi.stubGlobal("fetch", answer("1"));
    await relay.get("/admin/accounts/42");
    vi.stubGlobal("fetch", answer("2"));
    await relay.get("/admin/accounts/42");
    const write = answer("2");
    vi.stubGlobal("fetch", write);
    await relay.post("/admin/accounts/42/x", {});
    expect(new Headers(relayCalls(write)[0][1].headers).get("X-Cell-Gen")).toBe("1");
  });

  it("409 stale_cell_gen asks the view to refetch and adopts the Cell's generation", async () => {
    meta();
    vi.stubGlobal("fetch", answer("3"));
    await relay.get("/admin/accounts/42");
    vi.stubGlobal("fetch", answer("2", 409, { detail: { error: "stale_cell_gen", cell_gen: 2 } }));
    const old = Promise.withResolvers<Response>();
    const stale = vi.mocked(fetch);
    stale.mockReturnValueOnce(old.promise);
    const beforeFence = relay.get("/admin/accounts/42");
    const heard = vi.fn();
    window.addEventListener(STALE_CELL_GEN_EVENT, heard);
    await expect(relay.post("/admin/accounts/42/x", {})).rejects.toMatchObject({ status: 409 });
    window.removeEventListener(STALE_CELL_GEN_EVENT, heard);
    expect(heard).toHaveBeenCalledTimes(1);
    expect((heard.mock.calls[0][0] as CustomEvent).detail).toEqual({ accountId: "42", reason: "stale" });
    const f = answer("2");
    vi.stubGlobal("fetch", f);
    old.resolve(await answer("3")("", {}));
    await beforeFence;
    await expect(relay.post("/admin/accounts/42/x", {})).rejects.toMatchObject({ status: 409, body: { detail: { error: "stale_cell_gen" } } });
    expect(f).not.toHaveBeenCalled();
    await relay.get("/admin/accounts/43");
    await expect(relay.post("/admin/accounts/42/x", {})).rejects.toMatchObject({ status: 409 });
    await relay.get("/admin/accounts/42");
    await relay.post("/admin/accounts/42/x", {});
    expect(new Headers(relayCalls(f).at(-1)![1].headers).get("X-Cell-Gen")).toBe("2");
  });

  it("cellAccountId names the Creator only in cell mode", async () => {
    const f = answer(null);
    vi.stubGlobal("fetch", f);
    await relay.post("/admin/promotions/7", {}, { cellAccountId: "900539700124344321" });
    meta();
    await relay.post("/admin/promotions/7", {}, { cellAccountId: "900539700124344321" });
    expect(relayCalls(f).map((c) => new Headers(c[1].headers).get("X-Account-Id"))).toEqual([null, "900539700124344321"]);
  });

  it("resolves the Cell flag once across single-box requests", async () => {
    vi.stubGlobal("fetch", answer(null));
    const lookup = vi.spyOn(document, "querySelector");
    try {
      await relay.get("/admin/accounts/42");
      await relay.get("/admin/accounts/42");
      expect(lookup.mock.calls.filter(([selector]) => selector === 'meta[name="oi-cells"]')).toHaveLength(1);
    } finally {
      lookup.mockRestore();
    }
  });

  describe("chat screen bundle", () => {
    const CHAT: Screen = { kind: "chat", accountId: "101", fanId: "42", lacks: ["settings"] };
    const BUNDLE = { answers: [
      { accountId: null, read: "fan", body: { fan_id: 42 } },
      { accountId: "101", read: "settings", body: { from: "bundle" } },
    ] };
    const net = (f: ReturnType<typeof answer>) => relayCalls(f).map((c) => c[0]);
    afterEach(() => { cleanup(); resetScreenBundles(); resetInline(); });

    it("a chat read joins the in-flight bundle, which goes to the Creator's Cell", async () => {
      meta();
      const f = answer(null, 200, BUNDLE);
      vi.stubGlobal("fetch", f);
      renderHook(() => useScreen(CHAT));
      const bundle = prefetchScreenBundle(CHAT);
      await expect(relay.get("/admin/fans/101/42")).resolves.toEqual({ fan_id: 42 });
      await expect(bundle).resolves.toEqual(BUNDLE);
      expect(net(f)).toEqual(["/admin/screens/chat?account=101&fan=42&lacks=settings"]);
      const [u, init] = relayCalls(f)[0];
      const h = new Headers(init.headers);
      expect([routeOf(u, h), accountOf(u, h)]).toEqual(["account", "101"]);
    });

    it("the Creator's settings read joins on Cells: cellRoute sends it to the Creator's Cell too", async () => {
      meta();
      const f = answer(null, 200, BUNDLE);
      vi.stubGlobal("fetch", f);
      renderHook(() => useScreen(CHAT));
      const bundle = prefetchScreenBundle(CHAT);
      await expect(relay.get("/admin/settings/applied", { accountId: "101" })).resolves.toEqual({ from: "bundle" });
      await bundle;
      expect(net(f)).toEqual(["/admin/screens/chat?account=101&fan=42&lacks=settings"]);
      const h = new Headers({ "X-Account-Id": "101" });
      expect(routeOf("/admin/settings/applied", h)).toBe(routeOf(bundlePath(CHAT), new Headers()));
    });

    it("the agency settings GET takes its inline answer while a Creator settings read waits on the bundle", async () => {
      meta();
      const held = Promise.withResolvers<Response>();
      const f = answer(null, 200, BUNDLE);
      f.mockReturnValueOnce(held.promise);
      vi.stubGlobal("fetch", f);
      seedInline({ "/admin/settings/applied": Promise.resolve({ status: 200, body: '{"from":"inline"}' }) });
      renderHook(() => useScreen(CHAT));
      const bundle = prefetchScreenBundle(CHAT);
      const creator = relay.get("/admin/settings/applied", { accountId: "101" });
      await expect(relay.get("/admin/settings/applied", { cellId: "c0" })).resolves.toEqual({ from: "inline" });
      held.resolve(new Response(JSON.stringify(BUNDLE)));
      await expect(creator).resolves.toEqual({ from: "bundle" });
      await bundle;
      expect(net(f)).toEqual(["/admin/screens/chat?account=101&fan=42&lacks=settings"]);
    });

    it("a fenced Creator's chat read skips the landed bundle, so its answer lifts the fence", async () => {
      meta();
      const f = answer("2", 200, BUNDLE);
      vi.stubGlobal("fetch", f);
      renderHook(() => useScreen(CHAT));
      await prefetchScreenBundle(CHAT);
      f.mockResolvedValueOnce(new Response(JSON.stringify({ detail: { error: "stale_cell_gen" } }), { status: 409, headers: { "X-Cell-Gen": "2" } }));
      await expect(relay.post("/admin/accounts/101/x", {})).rejects.toMatchObject({ status: 409 });
      await relay.get("/admin/fans/101/42");
      await relay.post("/admin/accounts/101/x", {});
      expect(net(f)).toEqual([
        "/admin/screens/chat?account=101&fan=42&lacks=settings", "/admin/accounts/101/x", "/admin/fans/101/42", "/admin/accounts/101/x",
      ]);
    });

    it("an inbox screen read skips the bundle on Cells", async () => {
      meta();
      const f = answer(null, 200, { list: [], hasMore: false });
      vi.stubGlobal("fetch", f);
      renderHook(() => useScreen(INBOX));
      await relay.get("/api/of/v2/chats?limit=25&offset=0&order=recent", { accountId: "a" });
      expect(net(f).map((u) => u.split("?")[0])).toEqual(["/api/of/v2/chats"]);
    });
  });

  it("env unset: no refusal, no echo (as main)", async () => {
    const f = answer(null);
    vi.stubGlobal("fetch", f);
    await relay.post("/admin/mass-messages/1/cancel");
    await relay.post("/admin/accounts/42/x", {});
    expect(f).toHaveBeenCalledTimes(2);
    expect(f.mock.calls.every((c) => !new Headers(c[1].headers).has("X-Cell-Gen"))).toBe(true);
  });
});

it.each([
  [undefined, "3", "ok", "3"],
  ["3", "4", "ok", "3"],
  ["3", "3", "stale", "3"],
  ["3", "2", "stale", "2"],
  ["3", null, "stale", undefined],
] as const)("nextGen(%s, %s, %s) returns %s", (known, header, phase, expected) => {
  expect(nextGen(known, header, phase)).toBe(expected);
});

describe("a resync's refetch reads as background", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("a GET started inside the resync's invalidate sends X-Priority background; one after it, or a write, does not", async () => {
    const sent: Record<string, string | null> = {};
    vi.stubGlobal("fetch", vi.fn(async (u: string, init: RequestInit) => {
      sent[`${init.method ?? "GET"} ${u.split("?")[0]}`] = new Headers(init.headers).get("X-Priority");
      return new Response("{}", { status: 200, headers: { "x-request-id": `r${Object.keys(sent).length}` } });
    }));
    const qc = new QueryClient();
    const ctx: RelayContext = { accountId: "a1", rid: undefined };
    const off = new QueryObserver(qc, { queryKey: ["pinned"], staleTime: Infinity, queryFn: () => Promise.all([
      relay.get("/api/of/v2/chats/1/pinned", ctx),
      request("/api/of/v2/chats/1/x", { method: "POST" }, { accountId: "a1" }),
    ]) }).subscribe(() => {});
    await vi.waitFor(() => expect(qc.isFetching()).toBe(0));
    ctx.rid = undefined;
    resyncInvalidate(qc);
    await relay.get("/api/of/v2/chats/1/folders", { accountId: "a1" });
    await vi.waitFor(() => expect(qc.isFetching()).toBe(0));
    off();
    expect(ctx.rid).toMatch(/^r\d/);
    expect(sent).toEqual({
      "GET /api/of/v2/chats/1/pinned": "background", "POST /api/of/v2/chats/1/x": null, "GET /api/of/v2/chats/1/folders": null,
    });
  });
});

describe("NDC: no etagCache mirror on scoped GETs", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    sessionStorage.clear();
  });

  it("refetches fresh JSON across calls and reload with cache: no-store and no If-None-Match mirror while a never-lose chat draft survives", async () => {
    const { clearChatDrafts, hydrateChatDrafts, readChatDraft, writeChatDraft } = await import("./chatDrafts");
    const { setPerfIdentity } = await import("./perfIdentity");
    setPerfIdentity("chatter", "7");
    writeChatDraft("a1", 42, "keep across reload");
    window.dispatchEvent(new Event("pagehide"));

    const seen: { cache: RequestCache | undefined; ifNoneMatch: string | null }[] = [];
    let n = 0;
    vi.stubGlobal("fetch", vi.fn(async (_u: string, init: RequestInit) => {
      n += 1;
      seen.push({ cache: init.cache, ifNoneMatch: new Headers(init.headers).get("If-None-Match") });
      return new Response(JSON.stringify({ rev: n }), {
        status: 200,
        headers: { "content-type": "application/json", etag: `"v${n}"` },
      });
    }));

    expect(await relay.get<{ rev: number }>("/api/of/v2/chats", { accountId: "a1" })).toEqual({ rev: 1 });
    expect(await relay.get<{ rev: number }>("/api/of/v2/chats", { accountId: "a1" })).toEqual({ rev: 2 });
    const kept = Object.entries({ ...sessionStorage });
    clearChatDrafts();
    for (const [k, v] of kept) sessionStorage.setItem(k, v);
    hydrateChatDrafts();
    expect(readChatDraft("a1", 42)).toBe("keep across reload");
    expect(await relay.get<{ rev: number }>("/api/of/v2/chats", { accountId: "a1" })).toEqual({ rev: 3 });
    expect(seen).toEqual([
      { cache: "no-store", ifNoneMatch: null },
      { cache: "no-store", ifNoneMatch: null },
      { cache: "no-store", ifNoneMatch: null },
    ]);
    clearChatDrafts();
    setPerfIdentity("chatter", null);
  });
});
