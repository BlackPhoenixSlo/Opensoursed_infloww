import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { inlineKey, INLINE_KEEP_MS, INLINE_THREAD_WAIT_MS, resetInline, seedInline, takeInline, type InlineAnswer } from "./inlineBoot";
import { inlinePaths, INLINE_TIMEOUT_MS, startInline } from "./inlineBoot.server";
import { threadHeadPath } from "./bootPaths";
import { resetCellFlagForTests } from "./cellFlag";
import { forgetCellMap, refreshCellMap } from "./cellMap";
import { relay } from "./relay";

const jar = (entry?: string, scope?: string, actor?: string) => (n: string) =>
  ({ chatterly_entry: entry, chatterly_scope: scope, oi_actor: actor })[n];
const STALE_ENTRY = JSON.stringify({ tz: "Asia/Tokyo", weekStart: "sunday", grid: true });
const SHELL = ["/admin/settings/applied", "/admin/shifts/clock-status", "/admin/employees?include_disabled=true"];
const DASH_ONLY = ["/auth/me", "/chatter/me", ...SHELL];
const CELLS_BOOT = ["/auth/me", "/chatter/me", "/auth/cells", ...SHELL];

const HEAD_KEY = "/api/of/v2/chats/604/messages?limit=30&order=desc&inline_account=193";

const INBOX_LOCAL = ["/auth/me", "/chatter/me", "/admin/accounts", ...SHELL, "/admin/accounts/roster-counts"];

describe("inlinePaths: what the browser would fetch first, per document", () => {
  it.each<[string, string | null, string | undefined, string[]]>([
    ["no tag (not a document load): none", null, undefined, []],
    ["another page: none", "/creators", undefined, []],
    ["Messages Pro: the probes, local seed/roster and the inbox bundle", "/messages-pro", undefined,
      [...INBOX_LOCAL, "/admin/chats/recent?limit=25", "/admin/screens/inbox?cursor=0"]],
    ["Chat deep link: probes, accounts, shell, roster, split-inbox, recent seed, chat bundle and thread head", "/messages-pro/193/604", undefined,
      [...INBOX_LOCAL, "/admin/split-inbox?account_id=193", "/admin/chats/recent?limit=25&account_id=193",
        "/admin/screens/chat?account=193&fan=604&lacks=savedReplies%2CsensitiveWords%2Csettings", HEAD_KEY]],
    ["Chat deep link with share token: probes only", "/messages-pro/193/604?t=tok", undefined,
      ["/auth/me", "/chatter/me"]],
    ["Dashboard, no cookie: no bundle", "/", undefined, DASH_ONLY],
    ["Dashboard, a stale grid:true entry: no bundle", "/?window=month", STALE_ENTRY, DASH_ONLY],
    ["Dashboard, a junk entry: no bundle, no throw", "/", "{oops", DASH_ONLY],
  ])("%s", (_n, path, entry, want) => {
    expect(inlinePaths(path, jar(entry))).toEqual(want);
  });

  it.each<[string, string[]]>([
    ["/messages-pro", CELLS_BOOT],
    ["/messages-pro/193/604", CELLS_BOOT],
    ["/", CELLS_BOOT],
    ["/messages-pro/193/604?t=tok", ["/auth/me", "/chatter/me", "/auth/cells"]],
    ["/creators", []],
  ])("cell mode %s: control's probes, the Cell map and agency applied settings only, never a bundle or a fan-in seed", (path, want) => {
    vi.stubEnv("OI_CELL_MAP", "/cells/placement.json");
    try {
      const got = inlinePaths(path, jar(undefined, "all", "tok"));
      expect(got).toEqual(want);
      expect(inlinePaths(path, jar(undefined, "all")), "a Cell answers empty before the first oi_actor").toEqual(
        want.filter((p) => p !== "/auth/cells"));
      expect(got.filter((p) => p.startsWith("/admin/screens/") || p.startsWith("/admin/accounts") || p.startsWith("/admin/chats/"))).toEqual([]);
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it("Messages Pro, one Creator saved in scope (its cookie): local boot only, no agency-wide inbox bundle", () => {
    expect(inlinePaths("/messages-pro", jar(undefined, "model"))).toEqual(INBOX_LOCAL);
    expect(inlinePaths("/messages-pro", jar(undefined, "all"))).toEqual([
      ...INBOX_LOCAL, "/admin/chats/recent?limit=25", "/admin/screens/inbox?cursor=0",
    ]);
  });

  it("chatter-only sessions inline clock-status and skip owner-only employees", () => {
    const chatterJar = (n: string) => (n === "chatterly_chatter_session" ? "tok" : undefined);
    const paths = inlinePaths("/messages-pro/193/604", chatterJar);
    expect(paths).toContain("/admin/shifts/clock-status");
    expect(paths).toContain("/admin/accounts/roster-counts");
    expect(paths).toContain("/admin/split-inbox?account_id=193");
    expect(paths).not.toContain("/admin/employees?include_disabled=true");
  });
});

describe("startInline: this request's GETs on the relay", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("each path once, to the relay only, with this request's cookie, never cached; an answer per path", async () => {
    const fetchMock = vi.fn((url: string) => Promise.resolve(new Response(`{"u":"${url}"}`, { status: 200 })));
    vi.stubGlobal("fetch", fetchMock);
    const d = startInline(["/auth/me", "/admin/screens/inbox?cursor=0"], "chatterly_session=A", "http://relay:8787/")!;
    expect(await d["/auth/me"]).toEqual({ status: 200, body: '{"u":"http://relay:8787/auth/me"}' });
    expect(await d["/admin/screens/inbox?cursor=0"]).toMatchObject({ status: 200 });
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual(["http://relay:8787/auth/me", "http://relay:8787/admin/screens/inbox?cursor=0"]);
    for (const [, init] of fetchMock.mock.calls as unknown as [string, RequestInit][]) {
      expect(init.headers).toEqual({ cookie: "chatterly_session=A", accept: "application/json" });
      expect(init.cache).toBe("no-store");
    }
    const e = startInline(["/auth/me"], "chatterly_session=B", "http://relay:8787")!;
    await e["/auth/me"];
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect((fetchMock.mock.calls[2] as unknown as [string, RequestInit])[1].headers).toMatchObject({ cookie: "chatterly_session=B" });
  });

  it("no cookie or nothing to start: null; a 5xx, a redirect, a network error: null (the browser fetches)", async () => {
    expect(startInline(["/auth/me"], null, "http://r")).toBeNull();
    expect(startInline([], "c=1", "http://r")).toBeNull();
    const answers = [new Response("x", { status: 502 }), new Response(null, { status: 302 }), null];
    vi.stubGlobal("fetch", vi.fn(() => {
      const r = answers.shift();
      return r ? Promise.resolve(r) : Promise.reject(new TypeError("refused"));
    }));
    const d = startInline(["/a", "/b", "/c"], "c=1", "http://r")!;
    expect(await Promise.all([d["/a"], d["/b"], d["/c"]])).toEqual([null, null, null]);
  });

  it("a 401 (a stale cookie) is an answer: the browser shows the sign-in as if it had asked", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response('{"detail":"no"}', { status: 401 }))));
    expect(await startInline(["/admin/settings/applied"], "c=1", "http://r")!["/admin/settings/applied"])
      .toEqual({ status: 401, body: '{"detail":"no"}' });
  });

  it("cell mode: the agency extra keeps only a 200 (a Control 401/403/409 is fetched live); probes keep their 401", async () => {
    vi.stubEnv("OI_CELL_MAP", "/cells/placement.json");
    try {
      for (const status of [401, 403, 409]) {
        vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response('{"detail":"x"}', { status }))));
        const d = startInline(["/auth/me", "/auth/cells", "/admin/settings/applied"], "c=1", "http://r")!;
        expect(await d["/admin/settings/applied"]).toBeNull();
        expect(await d["/auth/cells"]).toBeNull();
        expect(await d["/auth/me"]).toEqual({ status, body: '{"detail":"x"}' });
      }
      vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response('{"ok":1}', { status: 200 }))));
      expect(await startInline(["/admin/settings/applied"], "c=1", "http://r")!["/admin/settings/applied"])
        .toEqual({ status: 200, body: '{"ok":1}' });
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it("the thread head: one peek read as its Creator; anything but a 200 is left to the browser", async () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response('{"list":[]}', { status: 200 })));
    vi.stubGlobal("fetch", fetchMock);
    expect(await startInline([HEAD_KEY], "c=1", "http://r")![HEAD_KEY]).toEqual({ status: 200, body: '{"list":[]}' });
    expect(fetchMock.mock.calls).toEqual([["http://r/api/of/v2/chats/604/messages?limit=30&order=desc&peek=1", expect.objectContaining({
      headers: { cookie: "c=1", accept: "application/json", "x-account-id": "193" },
    })]]);
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response("{}", { status: 403 }))));
    expect(await startInline([HEAD_KEY], "c=1", "http://r")![HEAD_KEY]).toBeNull();
  });

  it("a blank 200 is no answer: the browser reads as usual", async () => {
    for (const body of ["", " \n"]) {
      vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(body, { status: 200 }))));
      const d = startInline([HEAD_KEY, "/auth/me"], "c=1", "http://r")!;
      expect(await Promise.all([d[HEAD_KEY], d["/auth/me"]])).toEqual([null, null]);
    }
  });

  it("past INLINE_TIMEOUT_MS: null", async () => {
    vi.useFakeTimers();
    try {
      vi.stubGlobal("fetch", vi.fn((_u: string, init: RequestInit) => new Promise((_res, rej) => {
        init.signal!.addEventListener("abort", () => rej(init.signal!.reason));
      })));
      const d = startInline(["/a", HEAD_KEY], "c=1", "http://r")!;
      await vi.advanceTimersByTimeAsync(INLINE_TIMEOUT_MS + 1);
      expect(await Promise.all([d["/a"], d[HEAD_KEY]])).toEqual([null, null]);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("takeInline: the browser's first GET of each", () => {
  beforeEach(() => resetInline());
  afterEach(() => { resetInline(); vi.useRealTimers(); vi.unstubAllGlobals(); });

  const ok = (body: unknown): Promise<InlineAnswer> => Promise.resolve({ status: 200, body: JSON.stringify(body) });

  it("once per URL; the share token and the bundle's focus do not change the key; unseeded: nothing", async () => {
    expect(takeInline("/auth/me")).toBeNull();
    seedInline({ "/x": ok({}) });
    expect(takeInline("/auth/me")).toBeNull();
    resetInline();
    seedInline({ "/auth/me": ok({ user_id: "u1" }), "/admin/screens/dashboard?from=a&to=b": ok({ creators: [] }) });
    expect(await (await takeInline("/auth/me"))!.json()).toEqual({ user_id: "u1" });
    expect(await takeInline("/auth/me")).toBeNull();
    expect(inlineKey("/admin/screens/dashboard?from=a&to=b&focus=7&t=s")).toBe("/admin/screens/dashboard?from=a&to=b");
    expect(await takeInline("/admin/screens/dashboard?from=a&to=b&focus=7")).not.toBeNull();
  });

  it("a second seed (a refresh's render) is ignored; past INLINE_KEEP_MS nothing is taken", async () => {
    vi.useFakeTimers({ now: 1_000_000 });
    seedInline({ "/a": ok(1) });
    seedInline({ "/b": ok(2) });
    expect(await takeInline("/b")).toBeNull();
    vi.setSystemTime(1_000_000 + INLINE_KEEP_MS + 1);
    expect(await takeInline("/a")).toBeNull();
  });

  it("a null answer (server gave up): null, the caller fetches; a 401 keeps its status", async () => {
    seedInline({ "/a": Promise.resolve(null), "/b": Promise.resolve({ status: 401, body: '{"detail":"x"}' }) });
    expect(await takeInline("/a")).toBeNull();
    expect((await takeInline("/b"))!.status).toBe(401);
  });

  it("relay.get takes it instead of the network, once; a Creator-scoped GET never does", async () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response('{"net":true}', { status: 200 })));
    vi.stubGlobal("fetch", fetchMock);
    seedInline({ "/admin/settings/applied": ok({ inline: true }), "/admin/accounts": ok({ inline: true }) });
    expect(await relay.get("/admin/settings/applied")).toEqual({ inline: true });
    expect(fetchMock).not.toHaveBeenCalled();
    expect(await relay.get("/admin/settings/applied")).toEqual({ net: true });
    expect(await relay.get("/admin/accounts", { accountId: "9" })).toEqual({ net: true });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("the thread's first read, marking or peeking, takes the head inlined for its Creator, once; another Creator's never", async () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response('{"net":true}', { status: 200 })));
    vi.stubGlobal("fetch", fetchMock);
    for (const peek of [false, true]) {
      resetInline();
      fetchMock.mockClear();
      seedInline({ [HEAD_KEY]: ok({ inline: true }) });
      const url = threadHeadPath("604", peek);
      expect(await relay.get(url, { accountId: "194" })).toEqual({ net: true });
      expect(await relay.get(`${url}&before_id=9`, { accountId: "193" })).toEqual({ net: true });
      expect(await relay.get(url, { accountId: "193" })).toEqual({ inline: true });
      expect(fetchMock).toHaveBeenCalledTimes(2);
      expect(await relay.get(url, { accountId: "193" })).toEqual({ net: true });
    }
  });

  it("a document cut before the thread head arrived: the browser reads it itself after INLINE_THREAD_WAIT_MS", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(() => Promise.resolve(new Response('{"net":true}', { status: 200 })));
    vi.stubGlobal("fetch", fetchMock);
    seedInline({ [HEAD_KEY]: new Promise<InlineAnswer>(() => {}) });
    const read = relay.get(threadHeadPath("604", false), { accountId: "193" });
    await vi.advanceTimersByTimeAsync(INLINE_THREAD_WAIT_MS - 1);
    expect(fetchMock).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(await read).toEqual({ net: true });
    expect(INLINE_THREAD_WAIT_MS).toBeGreaterThan(INLINE_TIMEOUT_MS);
  });

  it("cell mode: the first Cell map read takes the inlined answer, the next one asks Control", async () => {
    document.head.innerHTML = '<meta name="oi-cells" content="1">';
    resetCellFlagForTests();
    const map = { actor: "user:1", grant_gen: 1, placement_gen: 1, control: "s01", cells: ["s02"],
      accounts: [{ platform: "onlyfans", account_id: "9", cell: "s02" }] };
    const fetchMock = vi.fn((_url: string) => Promise.resolve(new Response(JSON.stringify({ ...map, grant_gen: 2 }), { status: 200 })));
    vi.stubGlobal("fetch", fetchMock);
    try {
      seedInline({ "/auth/cells": ok(map) });
      expect((await refreshCellMap()).grant_gen).toBe(1);
      expect(fetchMock.mock.calls.filter(([u]) => u.startsWith("/auth/cells"))).toEqual([]);
      forgetCellMap();
      expect((await refreshCellMap()).grant_gen).toBe(2);
    } finally {
      forgetCellMap();
      document.head.innerHTML = "";
      resetCellFlagForTests();
    }
  });

  it("a chat bundle asked with a subset of inlined lacks reuses the inline superset; missing lacks or other fan go to the network", async () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response('{"net":true}', { status: 200 })));
    vi.stubGlobal("fetch", fetchMock);
    seedInline({ "/admin/screens/chat?account=193&fan=604&lacks=savedReplies%2CsensitiveWords%2Csettings": ok({ inline: true }) });
    expect(await relay.get("/admin/screens/chat?account=193&fan=604&lacks=savedReplies%2CsensitiveWords", { intent: "explicit" })).toEqual({ inline: true });
    expect(fetchMock).not.toHaveBeenCalled();

    resetInline();
    seedInline({ "/admin/screens/chat?account=193&fan=604&lacks=savedReplies": ok({ inline: true }) });
    expect(await relay.get("/admin/screens/chat?account=193&fan=604&lacks=savedReplies%2Csettings", { intent: "explicit" })).toEqual({ net: true });
    expect(await relay.get("/admin/screens/chat?account=193&fan=999&lacks=savedReplies", { intent: "explicit" })).toEqual({ net: true });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe("takeInline with React's client-side promise props", () => {
  afterEach(() => resetInline());

  function chunk(value: InlineAnswer | Error, later = true): Promise<InlineAnswer> {
        // react-server-dom's Chunk: inherits Promise.prototype, then(resolve, reject) returns undefined
    const c = Object.create(Promise.prototype) as { then: (ok: (v: InlineAnswer) => void, bad: (e: unknown) => void) => void };
    c.then = (ok, bad) => {
      const go = () => (value instanceof Error ? bad(value) : ok(value));
      if (later) setTimeout(go, 0); else go();
    };
    return c as unknown as Promise<InlineAnswer>;
  }

  it("takes a chunk's answer, and a rejected chunk is a miss", async () => {
    seedInline({ "/auth/me": chunk({ status: 200, body: '{"user_id":"u1"}' }), "/chatter/me": chunk(new Error("x"), false) });
    expect(await (await takeInline("/auth/me"))!.json()).toEqual({ user_id: "u1" });
    expect(await takeInline("/chatter/me")).toBeNull();
  });
});
