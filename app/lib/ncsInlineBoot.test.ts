import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { chatterAccountsQuery } from "./chatterAccounts";
import { dropInline, dropInlinePrefix, resetInline, seedInline, takeInline, type InlineAnswer } from "./inlineBoot";
import { inlinePaths } from "./inlineBoot.server";
import { forgetScreenBundles, prefetchScreen, resetScreenBundles, screenJoin } from "./screenBundle";
import type { Screen } from "./screenKey";

const ok = (body: unknown): Promise<InlineAnswer> =>
  Promise.resolve({ status: 200, body: JSON.stringify(body) });

describe("NCS inline boot guards", () => {
  beforeEach(() => { resetInline(); resetScreenBundles(); });
  afterEach(() => {
    resetInline();
    resetScreenBundles();
    vi.unstubAllGlobals();
  });

  it("serves inlined /admin/screens/chat when warm IDB drops settings from lacks", async () => {
    seedInline({
      "/admin/screens/chat?account=150&fan=600&lacks=savedReplies%2CsensitiveWords%2Csettings": ok({ answers: [] }),
    });
    const hit = takeInline("/admin/screens/chat?account=150&fan=600&lacks=savedReplies%2CsensitiveWords");
    expect(hit).not.toBeNull();
    expect(await (await hit)!.json()).toEqual({ answers: [] });
    expect(takeInline("/admin/screens/chat?account=150&fan=600&lacks=savedReplies")).toBeNull();
  });

  it("inlines /chatter/me/accounts instead of /admin/accounts for chatter sessions, and defers both when both cookies are present", () => {
    const chatterJar = (name: string) =>
      name === "chatterly_chatter_session" ? "tok" : undefined;
    const paths = inlinePaths("/messages-pro/150/600", chatterJar);
    expect(paths).toContain("/chatter/me/accounts");
    expect(paths).not.toContain("/admin/accounts");
    expect(paths).toContain("/admin/chats/recent?limit=25&account_id=150");

    const bothJar = (name: string) =>
      name === "chatterly_session" || name === "chatterly_chatter_session" ? "tok" : undefined;
    const bothPaths = inlinePaths("/messages-pro/150/600", bothJar);
    expect(bothPaths).toEqual(["/auth/me"]);
    expect(inlinePaths("/messages-pro", bothJar)).toEqual(["/auth/me"]);
  });

  it("rejects chat bundle superset match when extra or repeated query params are present", () => {
    seedInline({
      "/admin/screens/chat?account=150&fan=600&lacks=savedReplies%2CsensitiveWords%2Csettings": ok({ answers: [] }),
    });
    expect(takeInline("/admin/screens/chat?account=150&fan=600&lacks=savedReplies&refresh=1")).toBeNull();
    expect(takeInline("/admin/screens/chat?account=150&fan=600&lacks=savedReplies&deadline_ms=15000&accounts=150")).toBeNull();
    expect(takeInline("/admin/screens/chat?account=150&fan=600&lacks=savedReplies&max_age=0")).toBeNull();
    expect(takeInline("/admin/screens/chat?account=150&account=999&fan=600&lacks=savedReplies")).toBeNull();
    expect(takeInline("/admin/screens/chat?account=150&fan=600&fan=601&lacks=savedReplies")).toBeNull();
    expect(takeInline("/admin/screens/chat?account=150&fan=600&lacks=savedReplies&lacks=settings")).toBeNull();
    expect(takeInline("/admin/screens/chat?account=150&fan=600&lacks=savedReplies")).not.toBeNull();
  });

  it("chatterAccountsQuery skips and drops stale inline roster after query invalidation", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "150", nickname: "Old", platform: "onlyfans" }]);
    seedInline({
      "/chatter/me/accounts": ok([{ account_id: "150", nickname: "Stale SSR", platform: "onlyfans" }]),
    });
    const fetchMock = vi.fn(() => Promise.resolve(new Response(JSON.stringify([]), { status: 200 })));
    vi.stubGlobal("fetch", fetchMock);
    await qc.invalidateQueries({ queryKey: ["chatter"], refetchType: "none" });
    const rows = await qc.fetchQuery({ ...chatterAccountsQuery, staleTime: 5 * 60_000 });
    expect(rows).toEqual([]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(takeInline("/chatter/me/accounts")).toBeNull();
  });

  it("dropInline clears only the targeted inline boot entry", async () => {
    seedInline({
      "/chatter/me/accounts": ok([{ account_id: "150" }]),
      "/admin/settings/applied": ok({ ok: true }),
    });
    dropInline("/chatter/me/accounts");
    expect(takeInline("/chatter/me/accounts")).toBeNull();
    expect(await (await takeInline("/admin/settings/applied"))!.json()).toEqual({ ok: true });
  });

  it("chatterAccountsQuery consumes inlined /chatter/me/accounts with zero network calls", async () => {
    const fetchMock = vi.fn(() => Promise.reject(new Error("unexpected network fetch")));
    vi.stubGlobal("fetch", fetchMock);
    seedInline({
      "/chatter/me/accounts": ok([{ account_id: "150", nickname: "Model A", platform: "onlyfans" }]),
    });
    const rows = await chatterAccountsQuery.queryFn();
    expect(rows).toEqual([{ account_id: "150", nickname: "Model A", platform: "onlyfans" }]);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("screenBundle reuses AuthGate's superset chat flight when ChatSurface omits warm settings", async () => {
    const superset: Screen = {
      kind: "chat", accountId: "150", fanId: "600", lacks: ["savedReplies", "sensitiveWords", "settings"],
    };
    const subset: Screen = {
      kind: "chat", accountId: "150", fanId: "600", lacks: ["savedReplies", "sensitiveWords"],
    };
    const get = vi.fn(async () => ({
      answers: [{ accountId: null, read: "seed", body: { messages: [{ id: 1 }] } }],
    }));
    await prefetchScreen(superset, get);
    await prefetchScreen(subset, get);
    expect(get).toHaveBeenCalledTimes(1);
    const join = await screenJoin({ field: "seed", accountId: null, starter: false, bundle: subset }, get);
    expect(join).toEqual({ kind: "body", body: { messages: [{ id: 1 }] } });
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("dropInline discards an already-awaited inline chatter roster promise and falls back to network", async () => {
    let resolveInline!: (v: InlineAnswer) => void;
    seedInline({
      "/chatter/me/accounts": new Promise<InlineAnswer>((res) => { resolveInline = res; }),
    });
    const fetchMock = vi.fn(() => Promise.resolve(new Response(JSON.stringify([{ account_id: "fresh" }]), { status: 200 })));
    vi.stubGlobal("fetch", fetchMock);
    const pending = chatterAccountsQuery.queryFn();
    dropInline("/chatter/me/accounts");
    resolveInline({ status: 200, body: JSON.stringify([{ account_id: "stale" }]) });
    expect(await pending).toEqual([{ account_id: "fresh" }]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("dropInlinePrefix discards unconsumed and in-flight chat screen inline answers", async () => {
    let resolveInline!: (v: InlineAnswer) => void;
    seedInline({
      "/admin/screens/chat?account=150&fan=600&lacks=settings": new Promise<InlineAnswer>((res) => { resolveInline = res; }),
      "/admin/screens/inbox?cursor=0": ok({ answers: [] }),
    });
    const taken = takeInline("/admin/screens/chat?account=150&fan=600&lacks=settings")!;
    dropInlinePrefix("/admin/screens/");
    resolveInline({ status: 200, body: '{"answers":[]}' });
    expect(await taken).toBeNull();
    expect(takeInline("/admin/screens/inbox?cursor=0")).toBeNull();
  });

  it("forgetScreenBundles makes an already-awaiting screenJoin return miss instead of old-principal data", async () => {
    let resolveFlight!: (v: unknown) => void;
    const screen: Screen = { kind: "chat", accountId: "150", fanId: "600", lacks: ["settings"] };
    const get = vi.fn(() => new Promise((res) => { resolveFlight = res; }));
    void prefetchScreen(screen, get);
    const joining = screenJoin({ field: "seed", accountId: null, starter: false, bundle: screen }, get);
    forgetScreenBundles();
    resolveFlight({ answers: [{ accountId: null, read: "seed", body: { messages: [{ id: 99 }] } }] });
    expect(await joining).toEqual({ kind: "miss" });
  });
});
