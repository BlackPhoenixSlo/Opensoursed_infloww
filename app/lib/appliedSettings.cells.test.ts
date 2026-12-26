import { createElement, type ReactNode } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

let scopeAccount: string | null = null;
let principalId = "user:u1";
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: scopeAccount }) }));
vi.mock("@/hooks/useEmployeeKey", () => ({ usePrincipalId: () => principalId }));

import { useFlag, useFlags } from "@/components/shell/useFlags";
import { makeTestQueryClient } from "@/test-utils";
import { appliedQuery, useAppliedSettings, type AppliedSettings, type FeatureFlags } from "./appliedSettings";
import { resetCellFlagForTests } from "./cellFlag";
import { forgetCellMap } from "./cellMap";
import type { CellMap } from "./cellInbox";
import { resetInline, seedInline } from "./inlineBoot";
import { inlinePaths, startInline } from "./inlineBoot.server";
import { relay, RelayError } from "./relay";
import { withFlags } from "@/test-support/flags";

const MAP: CellMap = {
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02"], control: "s01",
  accounts: [{ platform: "onlyfans", account_id: "10", cell: "s02" }],
};

afterEach(() => {
  cleanup();
  scopeAccount = null;
  principalId = "user:u1";
  document.head.querySelector('meta[name="oi-cells"]')?.remove();
  resetCellFlagForTests();
  forgetCellMap();
  resetInline();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

function cellsOn() {
  const meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.appendChild(meta);
  resetCellFlagForTests();
}

describe("applied settings read", () => {
  it.each([
    ["env unset, all Creators", false, null, { accountId: null }],
    ["env unset, one Creator", false, "10", { accountId: "10" }],
    ["Cell mode, all Creators: the Control Cell answers", true, null, { cellId: "s01" }],
    ["Cell mode, one Creator: routed by the Creator", true, "10", { accountId: "10" }],
  ])("%s", async (_name, cells, accountId, ctx) => {
    if (cells) {
      const meta = document.createElement("meta");
      meta.name = "oi-cells";
      document.head.appendChild(meta);
    }
    resetCellFlagForTests();
    const get = vi.spyOn(relay, "get").mockImplementation(((path: string) =>
      Promise.resolve(path === "/auth/cells" ? MAP : {})) as typeof relay.get);
    await appliedQuery("u1", accountId).queryFn();
    expect(get.mock.calls.filter(([p]) => p === "/admin/settings/applied")).toEqual([["/admin/settings/applied", ctx]]);
  });
});

describe("Cell mode: the SSR-inlined agency answer", () => {
  async function ssrSeed(answer: Response) {
    vi.stubEnv("OI_CELL_MAP", "/cells/placement.json");
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(answer.clone())));
    const data = startInline(inlinePaths("/messages-pro", () => undefined), "chatterly_session=A; oi_actor=t", "http://relay")!;
    await Promise.all(Object.values(data));
    seedInline(data);
    const net = vi.fn((url: string) => Promise.resolve(new Response(
      JSON.stringify(url.startsWith("/auth/cells") ? MAP : { net: true }), { status: 200 },
    )));
    vi.stubGlobal("fetch", net);
    return net;
  }
  const appliedCalls = (net: ReturnType<typeof vi.fn>) =>
    net.mock.calls.filter(([u]) => String(u).startsWith("/admin/settings/applied"));

  it("all Creators: the Control-routed first read is the inline answer, no network; one Creator never takes it", async () => {
    cellsOn();
    const net = await ssrSeed(new Response('{"inline":true}', { status: 200 }));
    expect(await appliedQuery("u1", "10").queryFn()).toEqual({ net: true });
    expect(appliedCalls(net)).toHaveLength(1);
    expect(await appliedQuery("u1", null).queryFn()).toEqual({ inline: true });
    expect(appliedCalls(net)).toHaveLength(1);
    expect(await appliedQuery("u1", null).queryFn()).toEqual({ net: true });
  });

  it("a Control 401 at render is not inlined: the browser asks live", async () => {
    cellsOn();
    const net = await ssrSeed(new Response('{"detail":{"error":"actor_stale"}}', { status: 401 }));
    expect(await appliedQuery("u1", null).queryFn()).toEqual({ net: true });
    expect(appliedCalls(net)).toHaveLength(1);
  });
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

const BASE_FLAGS: FeatureFlags = withFlags({ fansly_manager: true, fanvue_manager: true, privacy_manager: true });

function applied(flags: Partial<FeatureFlags> = {}, aiTranslation = false): AppliedSettings {
  return {
    preferences: { tz: null, report_tz: null, week_start: "monday" },
    messaging: { ai_translation: aiTranslation },
    permissions: { enforced: false, pages: null, scope: "all" },
    flags: { ...BASE_FLAGS, ...flags },
  };
}

function makeWrapper() {
  const client = makeTestQueryClient();
  const wrapper = ({ children }: { children: ReactNode }) =>
    createElement(QueryClientProvider, { client }, children);
  return { client, wrapper };
}

function renderHooks(wrapper: ({ children }: { children: ReactNode }) => ReactNode) {
  return renderHook(() => ({ settings: useAppliedSettings(), flags: useFlags(), fanslyFlag: useFlag("fansly_manager") }), { wrapper });
}

describe("Cell mode: useAppliedSettings + useFlags keeps Control's leak_tracker flag", () => {
  it("keeps Control's leak_tracker: true while preserving the Creator's messaging gate and passing scope_account", async () => {
    cellsOn();
    scopeAccount = "10";
    vi.spyOn(relay, "get").mockImplementation((async (path: string, ctx?: { accountId?: string | null; cellId?: string | null }) => {
      if (path === "/auth/cells") return MAP;
      if (path === "/admin/settings/applied?scope_account=10" && ctx?.cellId === "s01") {
        return applied({ leak_tracker: true }, false);
      }
      if (path === "/admin/settings/applied" && ctx?.accountId === "10") {
        return applied({ leak_tracker: false }, true);
      }
      throw new Error(`unexpected ${path}`);
    }) as typeof relay.get);

    const { wrapper } = makeWrapper();
    const { result } = renderHooks(wrapper);
    await waitFor(() => expect(result.current.flags?.leak_tracker).toBe(true));
    expect(result.current.settings.data?.flags.leak_tracker).toBe(true);
    expect(result.current.settings.data?.messaging.ai_translation).toBe(true);
  });

  it("keeps Creator data available while holding useFlags() undefined until Control resolves", async () => {
    cellsOn();
    scopeAccount = "10";
    const ctl = deferred<AppliedSettings>();
    vi.spyOn(relay, "get").mockImplementation((async (path: string, ctx?: { accountId?: string | null; cellId?: string | null }) => {
      if (path === "/auth/cells") return MAP;
      if (path === "/admin/settings/applied?scope_account=10" && ctx?.cellId === "s01") return ctl.promise;
      if (path === "/admin/settings/applied" && ctx?.accountId === "10") {
        return {
          ...applied({ leak_tracker: false }, true),
          permissions: { enforced: true, pages: ["chat"], scope: "self", denied_actions: ["chat#send"] },
        };
      }
      throw new Error(`unexpected ${path}`);
    }) as typeof relay.get);

    const { wrapper } = makeWrapper();
    const { result } = renderHooks(wrapper);
    await waitFor(() => expect(result.current.settings.isPending).toBe(false));
    expect(result.current.settings.data?.permissions.denied_actions).toEqual(["chat#send"]);
    expect(result.current.settings.data?.messaging.ai_translation).toBe(true);
    expect(result.current.fanslyFlag).toBe(true);
    expect(result.current.flags).toBeUndefined();
    ctl.resolve(applied({ leak_tracker: true }, false));
    await waitFor(() => expect(result.current.flags?.leak_tracker).toBe(true));
  });

  it("does not leak previous all-Creators Control permissions when switching to a single Creator", async () => {
    cellsOn();
    scopeAccount = null;
    const cellData = deferred<AppliedSettings>();
    const cellCtl = deferred<AppliedSettings>();
    vi.spyOn(relay, "get").mockImplementation((async (path: string, ctx?: { accountId?: string | null; cellId?: string | null }) => {
      if (path === "/auth/cells") return MAP;
      if (path === "/admin/settings/applied" && ctx?.cellId === "s01") {
        return {
          ...applied({ leak_tracker: true }, false),
          permissions: { enforced: false, pages: null, scope: "all" },
        };
      }
      if (path === "/admin/settings/applied" && ctx?.accountId === "10") return cellData.promise;
      if (path === "/admin/settings/applied?scope_account=10" && ctx?.cellId === "s01") return cellCtl.promise;
      throw new Error(`unexpected ${path}`);
    }) as typeof relay.get);

    const { wrapper } = makeWrapper();
    const { result, rerender } = renderHooks(wrapper);
    await waitFor(() => expect(result.current.settings.data?.permissions.scope).toBe("all"));

    scopeAccount = "10";
    rerender();
    expect(result.current.settings.data).toBeUndefined();
    expect(result.current.settings.isPlaceholderData).toBe(false);

    cellData.resolve({
      ...applied({ leak_tracker: false }, true),
      permissions: { enforced: true, pages: ["chat"], scope: "self" },
    });
    cellCtl.resolve(applied({ leak_tracker: true }, false));
    await waitFor(() => expect(result.current.flags?.leak_tracker).toBe(true));
    expect(result.current.settings.data?.permissions.scope).toBe("self");
  });

  it("keeps leak_tracker: false when Control returns leak_tracker: false", async () => {
    cellsOn();
    scopeAccount = "10";
    vi.spyOn(relay, "get").mockImplementation((async (path: string, ctx?: { accountId?: string | null; cellId?: string | null }) => {
      if (path === "/auth/cells") return MAP;
      if (path === "/admin/settings/applied?scope_account=10" && ctx?.cellId === "s01") return applied({ leak_tracker: false });
      if (path === "/admin/settings/applied" && ctx?.accountId === "10") return applied({ leak_tracker: false });
      throw new Error(`unexpected ${path}`);
    }) as typeof relay.get);

    const { wrapper } = makeWrapper();
    const { result } = renderHooks(wrapper);
    await waitFor(() => expect(result.current.flags).toBeDefined());
    expect(result.current.flags?.leak_tracker).toBe(false);
  });

  it("falls back to data Cell flags and messaging when Control rejects", async () => {
    cellsOn();
    scopeAccount = "10";
    vi.spyOn(relay, "get").mockImplementation((async (path: string, ctx?: { accountId?: string | null; cellId?: string | null }) => {
      if (path === "/auth/cells") return MAP;
      if (path === "/admin/settings/applied?scope_account=10" && ctx?.cellId === "s01") throw new Error("control down");
      if (path === "/admin/settings/applied" && ctx?.accountId === "10") return applied({ fansly_manager: true, leak_tracker: false }, true);
      throw new Error(`unexpected ${path}`);
    }) as typeof relay.get);

    const { wrapper } = makeWrapper();
    const { result } = renderHooks(wrapper);
    await waitFor(() => expect(result.current.flags).toBeDefined());
    expect(result.current.settings.data?.flags.leak_tracker).toBe(false);
    expect(result.current.settings.data?.flags.fansly_manager).toBe(true);
    expect(result.current.settings.data?.messaging.ai_translation).toBe(true);
    expect(result.current.flags?.leak_tracker).toBe(false);
    expect(result.current.flags?.fansly_manager).toBe(true);
  });

  it("never carries the previous login's leak_tracker across a principal switch", async () => {
    cellsOn();
    scopeAccount = "10";
    const c2Ctl = deferred<AppliedSettings>();
    const c2Data = deferred<AppliedSettings>();
    vi.spyOn(relay, "get").mockImplementation((async (path: string, ctx?: { accountId?: string | null; cellId?: string | null }) => {
      if (path === "/auth/cells") return MAP;
      if (principalId === "user:u1") {
        if (path === "/admin/settings/applied?scope_account=10" && ctx?.cellId === "s01") return applied({ leak_tracker: true });
        if (path === "/admin/settings/applied" && ctx?.accountId === "10") return applied({ leak_tracker: false }, true);
      }
      if (principalId === "chatter:c2") {
        if (path === "/admin/settings/applied?scope_account=10" && ctx?.cellId === "s01") return c2Ctl.promise;
        if (path === "/admin/settings/applied" && ctx?.accountId === "10") return c2Data.promise;
      }
      throw new Error(`unexpected ${path}`);
    }) as typeof relay.get);

    const { wrapper } = makeWrapper();
    const { result, rerender } = renderHooks(wrapper);
    await waitFor(() => expect(result.current.flags?.leak_tracker).toBe(true));

    principalId = "chatter:c2";
    rerender();
    c2Data.resolve(applied({ leak_tracker: false }, true));
    await waitFor(() => expect(result.current.flags).toBeUndefined());

    c2Ctl.resolve(applied({ leak_tracker: false }));
    await waitFor(() => expect(result.current.flags?.leak_tracker).toBe(false));
  });

  it("non-cell mode with a single Creator fetches /admin/settings/applied once and never asks /auth/cells", async () => {
    scopeAccount = "10";
    const get = vi.spyOn(relay, "get").mockImplementation((async (path: string) => {
      if (path === "/admin/settings/applied") return applied({ leak_tracker: true }, true);
      throw new Error(`unexpected ${path}`);
    }) as typeof relay.get);

    const { wrapper } = makeWrapper();
    const { result } = renderHooks(wrapper);
    await waitFor(() => expect(result.current.flags?.leak_tracker).toBe(true));
    expect(get.mock.calls.filter(([p]) => p === "/admin/settings/applied")).toEqual([["/admin/settings/applied", { accountId: "10" }]]);
    expect(get.mock.calls.filter(([p]) => p === "/auth/cells")).toEqual([]);
  });

  it("falls back to Control settings when the scoped Creator's data Cell returns 502 while reloading", async () => {
    cellsOn();
    scopeAccount = "10";
    vi.spyOn(relay, "get").mockImplementation((async (path: string, ctx?: { accountId?: string | null; cellId?: string | null }) => {
      if (path === "/auth/cells") return MAP;
      if (path === "/admin/settings/applied?scope_account=10" && ctx?.cellId === "s01") {
        return {
          ...applied({ leak_tracker: true }, true),
          preferences: { tz: "America/New_York", report_tz: "UTC", week_start: "monday" as const },
        };
      }
      if (path === "/admin/settings/applied" && ctx?.accountId === "10") {
        throw new RelayError(502, "bad gateway");
      }
      throw new Error(`unexpected ${path}`);
    }) as typeof relay.get);

    const { wrapper } = makeWrapper();
    const { result } = renderHooks(wrapper);
    await waitFor(() => expect(result.current.settings.data?.preferences.report_tz).toBe("UTC"));
    expect(result.current.settings.isError).toBe(false);
    expect(result.current.settings.isLoadingError).toBe(false);
    expect(result.current.settings.isSuccess).toBe(true);
    expect(result.current.settings.status).toBe("success");
    expect(result.current.settings.failureCount).toBe(0);
    expect(result.current.settings.failureReason).toBeNull();
    expect(result.current.settings.dataUpdatedAt).toBeGreaterThan(0);
    expect(result.current.flags?.leak_tracker).toBe(true);
  });

  it("does not swallow non-down errors (403) from the scoped Creator's data Cell", async () => {
    cellsOn();
    scopeAccount = "10";
    vi.spyOn(relay, "get").mockImplementation((async (path: string, ctx?: { accountId?: string | null; cellId?: string | null }) => {
      if (path === "/auth/cells") return MAP;
      if (path === "/admin/settings/applied?scope_account=10" && ctx?.cellId === "s01") return applied({ leak_tracker: true });
      if (path === "/admin/settings/applied" && ctx?.accountId === "10") throw new RelayError(403, { detail: "forbidden" });
      throw new Error(`unexpected ${path}`);
    }) as typeof relay.get);

    const { wrapper } = makeWrapper();
    const { result } = renderHooks(wrapper);
    await waitFor(() => expect(result.current.settings.isError).toBe(true));
    expect(result.current.settings.data).toBeUndefined();
  });
});
