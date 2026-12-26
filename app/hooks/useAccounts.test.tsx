import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { hydrate, QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn() } }));
vi.mock("@/hooks/useEmployeeKey", async (orig) => ({
  ...await orig<typeof import("@/hooks/useEmployeeKey")>(), useEmployeeKey: () => "employee",
}));
vi.mock("@/hooks/useIsDesktop", () => ({ useIsDesktop: () => true }));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ scope: { kind: "all" } }) }));

let mockUser: { user_id: string; username: string } | null = null;
let mockChatter: unknown = null;
vi.mock("@/contexts/UserContext", () => ({
  useUser: () => ({ user: mockUser, loading: false }),
  useOptionalUser: () => ({ user: mockUser, loading: false }),
}));
vi.mock("@/contexts/ChatterContext", () => ({
  useChatter: () => ({ chatter: mockChatter }),
  useOptionalChatter: () => ({ chatter: mockChatter }),
}));

import {
  useAccounts, useActiveAccounts, useOfManagerAccounts, usePlatformAccounts, useReportAccounts, useUngroupedPlatformAccounts,
  useWatcherAccounts,
} from "@/hooks/useAccounts";
import { ModelGroupProvider } from "@/contexts/ModelGroupContext";
import { modelGroupStorageKey } from "@/lib/modelGroups";
import { useFreshnessSelect } from "@/hooks/useCreatorFreshness";
import { of as freshnessOf } from "@/lib/creatorFreshness";

const useSlot = (id: string) => useFreshnessSelect((s) => (s ? freshnessOf(s, id) : null), { server: null });
import { relay } from "@/lib/relay";
import { useAccountPlatform, useCan } from "@/hooks/useCan";
import { useCanOrFallback } from "@/hooks/useCan";
import { AllPlatformsContext, PLATFORMS, resetPlatformForTests, setPlatform } from "@/lib/platform";
const relayGet = relay.get as unknown as Mock;

let client: QueryClient;
function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  relayGet.mockReset();
  mockUser = null;
  mockChatter = null;
});
afterEach(() => {
  cleanup();
  localStorage.removeItem(modelGroupStorageKey("employee"));
});

describe("useAccounts principal isolation", () => {
  it("does NOT fetch /admin/accounts before a principal is known", async () => {
    renderHook(() => useAccounts(), { wrapper });
    await new Promise((r) => setTimeout(r, 0));
    expect(relayGet).not.toHaveBeenCalled();
  });

  it("never serves one owner's cached accounts to the next owner", async () => {
    relayGet
      .mockResolvedValueOnce({ accounts: [{ id: "acct-a" }], active_account_id: "acct-a" })
      .mockResolvedValueOnce({ accounts: [{ id: "acct-b" }], active_account_id: "acct-b" });

    mockUser = { user_id: "owner-A", username: "owner-a" };
    const { result, rerender } = renderHook(() => useAccounts(), { wrapper });
    await waitFor(() => expect(result.current.data?.accounts?.[0]?.id).toBe("acct-a"));

    mockUser = { user_id: "owner-B", username: "owner-b" };
    rerender();

    await waitFor(() => expect(result.current.data?.accounts?.[0]?.id).toBe("acct-b"));
    expect(relayGet).toHaveBeenCalledTimes(2);
  });
});

describe("useReportAccounts (report pickers: a disconnected Creator is in no report until reconnected)", () => {
  it.each([
    ["live", { has_session: true, is_active: true }, true],
    ["disconnected", { has_session: true, is_active: true, session_dead_at: "2026-11-30T10:00:00Z" }, false],
    ["deactivated", { has_session: true, is_active: false }, false],
    ["no session", { has_session: false, is_active: true }, false],
    ["removal pending", { has_session: true, is_active: true }, false],
    ["reconnected", { has_session: true, is_active: true, session_dead_at: null }, true],
  ])("%s", async (_label, row, shown) => {
    relayGet.mockResolvedValueOnce({ accounts: [{ id: "c1", ...row, in_reports: shown }], active_account_id: null });
    mockUser = { user_id: "owner-A", username: "owner-a" };
    const { result } = renderHook(() => ({ all: useAccounts().data, report: useReportAccounts() }), { wrapper });
    await waitFor(() => expect(result.current.all?.accounts.length).toBe(1));
    expect(result.current.report.map((a) => a.id)).toEqual(shown ? ["c1"] : []);
  });

  it("keeps useActiveAccounts' disconnected Creators for non-report surfaces", async () => {
    relayGet.mockResolvedValueOnce({
      accounts: [{ id: "c1", has_session: true, is_active: true, session_dead_at: "2026-11-30T10:00:00Z", in_reports: false }],
      active_account_id: null,
    });
    mockUser = { user_id: "owner-A", username: "owner-a" };
    const { result } = renderHook(() => ({ active: useActiveAccounts(), report: useReportAccounts() }), { wrapper });
    await waitFor(() => expect(result.current.active.map((a) => a.id)).toEqual(["c1"]));
    expect(result.current.report).toEqual([]);
  });

  it("keeps a chatter's Creator whose liveness Control can't tell (on another Cell)", async () => {
    mockChatter = { id: "ch1" };
    const row = (id: string, in_reports: boolean | null) => ({
      account_id: id, nickname: id, color: null, owner_id: "o", owner_username: "o", is_active: true, in_reports,
    });
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => [row("cell", null), row("dead", false)] })));
    try {
      const { result } = renderHook(() => ({ all: useAccounts().data, report: useReportAccounts() }), { wrapper });
      await waitFor(() => expect(result.current.all?.accounts.length).toBe(2));
      expect(result.current.report.map((a) => a.id)).toEqual(["cell"]);
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("watchers", () => {
  const row = (id: string, role?: string) => ({
    account_id: id, nickname: id, color: null, owner_id: "o", owner_username: "o", is_active: true, role,
  });

  it("a chatter's granted watcher goes to `watchers` and OF Manager only, never the Creator roster", async () => {
    mockChatter = { id: "ch1" };
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => [row("c1"), row("w1", "watcher")] })));
    try {
      const { result } = renderHook(() => ({
        all: useAccounts().data, active: useActiveAccounts(), watchers: useWatcherAccounts(), ofm: useOfManagerAccounts(),
      }), { wrapper });
      await waitFor(() => expect(result.current.all?.accounts.length).toBe(1));
      expect(result.current.all?.accounts.map((a) => a.id)).toEqual(["c1"]);
      expect(result.current.active.map((a) => a.id)).toEqual(["c1"]);
      expect(result.current.watchers.map((a) => [a.id, a.role])).toEqual([["w1", "watcher"]]);
      expect(result.current.ofm.map((a) => a.id)).toEqual(["c1", "w1"]);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("a chatter's roster rows keep `platform`, and useCan on a Fansly row is false for every Capability Fansly lacks", async () => {
    mockChatter = { id: "ch1" };
    vi.stubGlobal("fetch", vi.fn(async () => ({
      ok: true, json: async () => [{ ...row("c1"), platform: "fansly" }, { ...row("c2"), platform: "onlyfans" }],
    })));
    const fansly = PLATFORMS.find((p) => p.key === "fansly")!;
    try {
      const { result } = renderHook(() => ({
        all: useAccounts().data,
        can: Object.fromEntries(fansly.lacks.map((cap) => [cap, useCan("c1", cap)])),
        onlyfans: useAccountPlatform("c2"),
      }), { wrapper });
      await waitFor(() => expect(result.current.all?.accounts.length).toBe(2));
      expect(result.current.all?.accounts.map((a) => [a.id, a.platform])).toEqual([["c1", "fansly"], ["c2", "onlyfans"]]);
      expect(result.current.can).toEqual(Object.fromEntries(fansly.lacks.map((cap) => [cap, false])));
      expect(result.current.onlyfans).toBe("onlyfans");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("an owner's watchers get a Creator's defaults; OF Manager lists those with a session after the Creators", async () => {
    relayGet.mockResolvedValueOnce({
      accounts: [{ id: "c1", has_session: true }],
      active_account_id: "c1",
      watchers: [{ id: "w1", has_session: true }, { id: "w2", has_session: false }],
    });
    mockUser = { user_id: "owner-A", username: "owner-a" };
    const { result } = renderHook(() => ({ watchers: useWatcherAccounts(), ofm: useOfManagerAccounts() }), { wrapper });
    await waitFor(() => expect(result.current.watchers.length).toBe(2));
    expect(result.current.watchers[0]).toMatchObject({ id: "w1", is_active: true, proxy_down: false, role: "watcher" });
    expect(result.current.ofm.map((a) => a.id)).toEqual(["c1", "w1"]);
  });
});

describe("freshness (the Shared refresher's snapshot on each row)", () => {
  const snap = (aid: string, seq: number, at: number | null = 4_000) => ({
    account_id: aid, boot: 1000, seq, now: 5_000, at, cycle_s: null, live: null, live_since: null, values: {},
  });
  const chatterRow = (id: string, extra: Record<string, unknown> = {}) => ({
    account_id: id, nickname: id, color: null, owner_id: "o", owner_username: "o", is_active: true, ...extra,
  });
  const store = (principal: string) => client.getQueryData(["creator-freshness", principal]) as Record<string, unknown> | undefined;

  it("owner rows keep `freshness` and seed the store from the network answer", async () => {
    relayGet.mockResolvedValueOnce({ accounts: [{ id: "c1", freshness: snap("c1", 2) }, { id: "c2" }], active_account_id: "c1" });
    mockUser = { user_id: "owner-A", username: "owner-a" };
    const reader = renderHook(() => ({ c1: useSlot("c1"), c2: useSlot("c2") }), { wrapper });
    expect(reader.result.current).toEqual({ c1: null, c2: null });
    const { result } = renderHook(() => useAccounts(), { wrapper });
    await waitFor(() => expect(result.current.data?.accounts.length).toBe(2));
    expect(result.current.data?.accounts[0].freshness).toEqual(snap("c1", 2));
    expect(result.current.data?.accounts[1]).not.toHaveProperty("freshness");
    await waitFor(() => expect(store("owner-A")?.c1).toMatchObject({ seq: 2, at: 4_000 }));
    expect(store("owner-A")).not.toHaveProperty("c2");
    expect(reader.result.current.c1).toMatchObject({ seq: 2, at: 4_000 });
    expect(reader.result.current.c2).toBeNull();
  });

  it("chatter rows keep `freshness` through the normalization and seed the chatter's store", async () => {
    mockChatter = { chatter_id: "ch1" };
    vi.stubGlobal("fetch", vi.fn(async () => ({
      ok: true, json: async () => [chatterRow("c1", { freshness: snap("c1", 3) }), chatterRow("c2"), chatterRow("w1", { role: "watcher" })],
    })));
    try {
      const { result } = renderHook(() => useAccounts(), { wrapper });
      await waitFor(() => expect(result.current.data?.accounts.length).toBe(2));
      expect(result.current.data?.accounts.map((a) => [a.id, a.freshness?.seq])).toEqual([["c1", 3], ["c2", undefined]]);
      expect(result.current.data?.accounts[1]).not.toHaveProperty("freshness");
      await waitFor(() => expect(store("ch1")?.c1).toMatchObject({ seq: 3 }));
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("never seeds from the persisted accounts copy, only from the network answer after it", async () => {
    mockUser = { user_id: "owner-A", username: "owner-a" };
    hydrate(client, {
      mutations: [],
      queries: [{
        queryKey: ["accounts", "owner-A"], queryHash: JSON.stringify(["accounts", "owner-A"]),
        state: {
          data: { accounts: [{ id: "c1", is_active: true, freshness: snap("c1", 9, 9_000) }], active_account_id: "c1", watchers: [] },
          dataUpdateCount: 3, dataUpdatedAt: Date.now() - 3_600_000, error: null, errorUpdateCount: 0, errorUpdatedAt: 0,
          fetchFailureCount: 0, fetchFailureReason: null, fetchMeta: null, isInvalidated: false, status: "success", fetchStatus: "idle",
        },
      }],
    });
    let answer!: (v: unknown) => void;
    relayGet.mockReturnValueOnce(new Promise((r) => { answer = r; }));
    const { result } = renderHook(() => useAccounts(), { wrapper });
    expect(result.current.data?.accounts[0].freshness?.seq).toBe(9);
    await new Promise((r) => setTimeout(r, 0));
    expect(store("owner-A")).toBeUndefined();
    answer({ accounts: [{ id: "c1", freshness: snap("c1", 2, 4_000) }], active_account_id: "c1" });
    await waitFor(() => expect(store("owner-A")?.c1).toMatchObject({ seq: 2, at: 4_000 }));
  });

  it("a network answer drops a held Creator whose row lost `freshness` or is absent (a switch-off evicts all)", async () => {
    relayGet
      .mockResolvedValueOnce({ accounts: [{ id: "c1", freshness: snap("c1", 2) }, { id: "c2", freshness: snap("c2", 2) },
        { id: "c3", freshness: snap("c3", 2) }], active_account_id: "c1" })
      .mockResolvedValueOnce({ accounts: [{ id: "c1", freshness: snap("c1", 3) }, { id: "c2" }], active_account_id: "c1" })
      .mockResolvedValueOnce({ accounts: [{ id: "c1" }, { id: "c2" }], active_account_id: "c1" });
    mockUser = { user_id: "owner-A", username: "owner-a" };
    const reader = renderHook(() => ({ c1: useSlot("c1"), c2: useSlot("c2") }), { wrapper });
    renderHook(() => useAccounts(), { wrapper });
    await waitFor(() => expect(Object.keys(store("owner-A") ?? {}).sort()).toEqual(["c1", "c2", "c3"]));
    await client.refetchQueries({ queryKey: ["accounts", "owner-A"] });
    await waitFor(() => expect(Object.keys(store("owner-A") ?? {})).toEqual(["c1"]));
    expect(store("owner-A")?.c1).toMatchObject({ seq: 3 });
    expect(reader.result.current.c2).toBeNull();
    await client.refetchQueries({ queryKey: ["accounts", "owner-A"] });
    await waitFor(() => expect(store("owner-A")).toEqual({}));
    expect(reader.result.current).toEqual({ c1: null, c2: null });
  });

  it("an identity change clears the previous principal's store", async () => {
    relayGet
      .mockResolvedValueOnce({ accounts: [{ id: "c1", freshness: snap("c1", 2) }], active_account_id: "c1" })
      .mockResolvedValueOnce({ accounts: [{ id: "c9" }], active_account_id: "c9" });
    mockUser = { user_id: "owner-A", username: "owner-a" };
    const { rerender } = renderHook(() => useAccounts(), { wrapper });
    await waitFor(() => expect(store("owner-A")?.c1).toMatchObject({ seq: 2 }));
    mockUser = { user_id: "owner-B", username: "owner-b" };
    rerender();
    await waitFor(() => expect(store("owner-A")).toEqual({}));
  });

  it("Knob off (no row carries it): today's rows, no store entry", async () => {
    relayGet.mockResolvedValueOnce({ accounts: [{ id: "c1", has_session: true }], active_account_id: "c1" });
    mockUser = { user_id: "owner-A", username: "owner-a" };
    const { result } = renderHook(() => useAccounts(), { wrapper });
    await waitFor(() => expect(result.current.data?.accounts.length).toBe(1));
    expect(result.current.data?.accounts).toEqual([{ id: "c1", has_session: true, is_active: true }]);
    await new Promise((r) => setTimeout(r, 0));
    expect(client.getQueryCache().findAll({ queryKey: ["creator-freshness"] })).toEqual([]);
  });
});

describe("usePlatformAccounts (the Platform switch's Creators; every Platform's inside Combined Messages Pro)", () => {
  const allPlatforms = ({ children }: { children: ReactNode }) =>
    wrapper({ children: <AllPlatformsContext value={true}>{children}</AllPlatformsContext> });
  const ids = (rows: { id: string }[]) => rows.map((a) => a.id);
  beforeEach(() => {
    window.localStorage.clear();
    resetPlatformForTests();
    setPlatform("onlyfans");
  });
  afterEach(() => {
    window.localStorage.clear();
    resetPlatformForTests();
  });

  it("owner rows: the switch's Platform without the context, every Platform with it", async () => {
    relayGet.mockResolvedValue({
      accounts: [
        { id: "of1", has_session: true, platform: "onlyfans" },
        { id: "fy1", has_session: true, platform: "fansly" },
        { id: "legacy", has_session: true },
      ],
      active_account_id: "of1",
    });
    mockUser = { user_id: "owner-A", username: "owner-a" };
    const shell = renderHook(() => usePlatformAccounts(), { wrapper });
    const win = renderHook(() => usePlatformAccounts(), { wrapper: allPlatforms });
    await waitFor(() => expect(ids(win.result.current)).toEqual(["of1", "fy1", "legacy"]));
    expect(ids(shell.result.current)).toEqual(["of1", "legacy"]);
    setPlatform("fansly");
    await waitFor(() => expect(ids(shell.result.current)).toEqual(["fy1"]));
    expect(ids(win.result.current)).toEqual(["of1", "fy1", "legacy"]);
  });

  it("the privacy.com.br switch keeps the window to its own Creators", async () => {
    relayGet.mockResolvedValue({
      accounts: [{ id: "of1", has_session: true, platform: "onlyfans" }, { id: "pv1", has_session: true, platform: "privacy" }],
      active_account_id: "of1",
    });
    mockUser = { user_id: "owner-A", username: "owner-a" };
    setPlatform("privacy");
    const win = renderHook(() => usePlatformAccounts(), { wrapper: allPlatforms });
    await waitFor(() => expect(ids(win.result.current)).toEqual(["pv1"]));
  });

  it("chatter rows: a granted Fansly Creator and a legacy OnlyFans row follow the same rule; a watcher is in neither", async () => {
    mockChatter = { id: "ch1" };
    const row = (id: string, extra: Record<string, unknown> = {}) => ({
      account_id: id, nickname: id, color: null, owner_id: "o", owner_username: "o", is_active: true, ...extra,
    });
    vi.stubGlobal("fetch", vi.fn(async () => ({
      ok: true, json: async () => [row("fy1", { platform: "fansly" }), row("legacy"), row("w1", { role: "watcher" })],
    })));
    try {
      const shell = renderHook(() => usePlatformAccounts(), { wrapper });
      const win = renderHook(() => usePlatformAccounts(), { wrapper: allPlatforms });
      await waitFor(() => expect(ids(win.result.current)).toEqual(["fy1", "legacy"]));
      expect(ids(shell.result.current)).toEqual(["legacy"]);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it.each<[string, string[] | null, string[]]>([
    ["no provider: every Creator", null, ["of1", "of2", "of3"]],
    ["the active group's Creators only", ["of1", "of3"], ["of1", "of3"]],
    ["a group member off the list is skipped", ["of2", "gone"], ["of2"]],
    ["a group with no listed Creators stays empty", ["gone", "fy1"], []],
  ])("model group filter: %s", async (_name, group, want) => {
    relayGet.mockResolvedValue({
      accounts: [
        { id: "of1", has_session: true, platform: "onlyfans" },
        { id: "of2", has_session: true, platform: "onlyfans" },
        { id: "fy1", has_session: true, platform: "fansly" },
        { id: "of3", has_session: true, platform: "onlyfans" },
      ],
      active_account_id: "of1",
    });
    mockUser = { user_id: "owner-A", username: "owner-a" };
    if (group) localStorage.setItem(modelGroupStorageKey("employee"), JSON.stringify({
      groups: [{ id: "group", name: "Group", accountIds: group }], active: "group",
    }));
    const grouped = ({ children }: { children: ReactNode }) => wrapper({
      children: group ? <ModelGroupProvider>{children}</ModelGroupProvider> : children,
    });
    const { result } = renderHook(() => ({
      shown: usePlatformAccounts(), named: usePlatformAccounts("onlyfans"), editor: useUngroupedPlatformAccounts(),
    }), { wrapper: grouped });
    await waitFor(() => expect(ids(result.current.named)).toEqual(["of1", "of2", "of3"]));
    expect(ids(result.current.shown)).toEqual(want);
    expect(ids(result.current.editor)).toEqual(["of1", "of2", "of3"]);
  });

  it.each([
    ["no active group", null, ["live", "outside"], ["live", "pending", "outside"]],
    ["active group", "group", ["live"], ["live", "pending"]],
  ])("honours includePending for a Cell roster with %s", (_label, active, sessions, all) => {
    mockUser = { user_id: "owner-A", username: "owner-a" };
    localStorage.setItem(modelGroupStorageKey("employee"), JSON.stringify({
      groups: [{ id: "group", name: "Group", accountIds: ["live", "pending"] }], active,
    }));
    client.setQueryData(["accounts", "owner-A"], { accounts: [
      { id: "live", platform: "onlyfans", is_active: true, has_session: true },
      { id: "pending", platform: "onlyfans", is_active: true, rosterPending: true },
      { id: "outside", platform: "onlyfans", is_active: true, has_session: true },
    ] });
    const grouped = ({ children }: { children: ReactNode }) => wrapper({
      children: <ModelGroupProvider>{children}</ModelGroupProvider>,
    });
    const { result } = renderHook(() => ({
      sessions: usePlatformAccounts(), all: usePlatformAccounts(undefined, true),
    }), { wrapper: grouped });
    expect(ids(result.current.all)).toEqual(all);
    expect(ids(result.current.sessions)).toEqual(sessions);
  });

  it("useOfManagerAccounts under the OnlyFans switch has no Fansly Creator; its watchers stay", async () => {
    relayGet.mockResolvedValue({
      accounts: [
        { id: "of1", has_session: true, platform: "onlyfans" },
        { id: "fy1", has_session: true, platform: "fansly" },
        { id: "legacy", has_session: true },
      ],
      active_account_id: "fy1",
      watchers: [{ id: "w1", has_session: true }, { id: "w2", has_session: false }],
    });
    mockUser = { user_id: "owner-A", username: "owner-a" };
    const { result } = renderHook(() => useOfManagerAccounts(), { wrapper });
    await waitFor(() => expect(ids(result.current)).toEqual(["of1", "legacy", "w1"]));
  });

  it("a Creator the roster lacks reads as the switch's Platform in the shell, as OnlyFans inside the window", () => {
    mockUser = { user_id: "owner-A", username: "owner-a" };
    setPlatform("fansly");
    const read = () => ({ rich: useCanOrFallback("cold", "rich_text"), mass: useCanOrFallback("cold", "mass_message") });
    expect(renderHook(read, { wrapper }).result.current).toEqual({ rich: false, mass: false });
    expect(renderHook(read, { wrapper: allPlatforms }).result.current).toEqual({ rich: true, mass: true });
  });
});

it("includes a pending Cell roster row only in inbox reads", () => {
  mockUser = { user_id: "owner-A", username: "owner-a" };
  client.setQueryData(["accounts", "owner-A"], { accounts: [
    { id: "10", platform: "onlyfans", is_active: true, has_session: true },
    { id: "20", platform: "onlyfans", is_active: true, proxy_down: true, rosterPending: true },
    { id: "30", platform: "onlyfans", is_active: true, has_session: false },
  ] });
  const { result } = renderHook(() => ({
    active: useActiveAccounts(),
    inbox: usePlatformAccounts("onlyfans", true),
  }), { wrapper });
  expect(result.current.inbox.map((a) => [a.id, a.has_session])).toEqual([["10", true], ["20", undefined]]);
  expect(result.current.active.map((a) => a.id)).toEqual(["10"]);
});
