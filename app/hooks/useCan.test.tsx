import { afterEach, beforeEach, describe, expect, expectTypeOf, it, vi } from "vitest";
import { act, cleanup, render, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn() } }));

let mockUser: { user_id: string } | null = null;
vi.mock("@/contexts/UserContext", () => ({
  useOptionalUser: () => ({ user: mockUser, loading: false }),
}));

import { useAccountPlatform, useCan, useCanOrFallback, useCapability, type CapabilityUse } from "@/hooks/useCan";
import { CAPABILITY_HIDDEN_UNRESOLVED, type Presentation } from "@/lib/capabilityPresentation";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { CAPABILITIES, PLATFORM_KEY, resetPlatformForTests, type Capability, type Platform } from "@/lib/platform";
import { relay } from "@/lib/relay";

let client: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={client}>{children}</QueryClientProvider>
);

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  mockUser = null;
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("useAccountPlatform fetched"); }));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.mocked(relay.get).mockReset();
});

describe("useAccountPlatform / useCan read the cached Creator list", () => {
  const owner = () => {
    mockUser = { user_id: "owner-A" };
    client.setQueryData(["accounts", "owner-A"], {
      accounts: [{ id: "of1", platform: "onlyfans" }, { id: "legacy" }, { id: "fs1", platform: "fansly" }, { id: "pv1", platform: "privacy" }],
      active_account_id: null,
      watchers: [{ id: "w1", role: "watcher" }],
    });
  };
  const chatterRow = (id: string, extra: Record<string, unknown> = {}) => ({
    account_id: id, nickname: id, color: null, owner_id: "o", owner_username: "o", is_active: true, ...extra,
  });
  const read = (id: string | null | undefined, cap: Capability = "pin_message") =>
    renderHook(() => ({ platform: useAccountPlatform(id), can: useCan(id, cap) }), { wrapper }).result.current;

  it.each<[string, string | null | undefined, Platform | null, boolean]>([
    ["an OnlyFans Creator", "of1", "onlyfans", true],
    ["a Creator saved before `platform`", "legacy", "onlyfans", true],
    ["a Fansly Creator", "fs1", "fansly", false],
    ["a privacy.com.br Creator", "pv1", "privacy", false],
    ["a watcher", "w1", "onlyfans", true],
    ["an absent Creator", "nope", null, false],
    ["no id", null, null, false],
    ["undefined id", undefined, null, false],
  ])("owner: %s", (_, id, platform, allowed) => {
    owner();
    expect(read(id)).toEqual({ platform, can: allowed });
  });

  it("an owner with a cold cache reads null and never fetches", () => {
    mockUser = { user_id: "owner-A" };
    expect(read("of1")).toEqual({ platform: null, can: false });
    expect(relay.get).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
  });

  it.each<[string, string, Platform | null, boolean]>([
    ["a roster row with no `platform` (the DTO defaults to onlyfans)", "c1", "onlyfans", true],
    ["a Fansly roster row", "c2", "fansly", false],
    ["an OnlyFans roster row", "c3", "onlyfans", true],
    ["a privacy.com.br roster row", "c4", "privacy", false],
    ["an id outside the roster", "c9", null, false],
  ])("chatter: %s", (_, id, platform, allowed) => {
    client.setQueryData(chatterAccountsQuery.queryKey, [chatterRow("c1"), chatterRow("c2", { platform: "fansly" }), chatterRow("c3", { platform: "onlyfans" }), chatterRow("c4", { platform: "privacy" })]);
    expect(read(id)).toEqual({ platform, can: allowed });
  });

  it("a chatter with a cold roster reads null and never fetches", () => {
    expect(read("c1")).toEqual({ platform: null, can: false });
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe("useCan / useCanOrFallback light a Live-check grant on the owner's row only", () => {
  const owner = () => {
    mockUser = { user_id: "owner-A" };
    client.setQueryData(["accounts", "owner-A"], {
      accounts: [
        { id: "nova", platform: "fansly", live_check: ["send_mass_message"] },
        { id: "dark", platform: "fansly" },
        { id: "of1", platform: "onlyfans" },
      ],
      active_account_id: null,
      watchers: [],
    });
  };
  const both = (id: string | null | undefined, cap: Capability = "mass_message") =>
    renderHook(() => ({ can: useCan(id, cap), orFallback: useCanOrFallback(id, cap) }), { wrapper }).result.current;

  it.each<[string, string, Capability, boolean]>([
    ["an owner row with live_check lights mass_message", "nova", "mass_message", true],
    ["the grant lights nothing else", "nova", "pin_message", false],
    ["an ungranted Fansly row stays dark", "dark", "mass_message", false],
    ["an OnlyFans row is unchanged", "of1", "mass_message", true],
  ])("owner: %s", (_n, id, cap, want) => {
    owner();
    expect(both(id, cap)).toEqual({ can: want, orFallback: want });
  });

  it.each([null, undefined])("no Creator id (%s) keeps the sidebar fallback", (id) => {
    owner();
    expect(both(id)).toEqual({ can: false, orFallback: true });
  });

  it("a loaded roster missing the Creator never falls back to OnlyFans", () => {
    owner();
    expect(both("removed")).toEqual({ can: false, orFallback: false });
  });

  it.each(["owner", "chatter"])("a failed %s roster read keeps OnlyFans fallback controls", async (role) => {
    if (role === "owner") mockUser = { user_id: "owner-A" };
    await expect(client.fetchQuery({
      queryKey: mockUser ? ["accounts", "owner-A"] : chatterAccountsQuery.queryKey,
      queryFn: async () => { throw new Error("offline"); },
      retry: false,
    })).rejects.toThrow("offline");
    expect(both("of1")).toEqual({ can: false, orFallback: true });
    expect(both("of1", "chat_media")).toEqual({ can: false, orFallback: true });
  });

  it("a chatter row stays dark, even carrying a stray live_check", () => {
    client.setQueryData(chatterAccountsQuery.queryKey, [{
      account_id: "nova", nickname: "nova", color: null, owner_id: "o", owner_username: "o", is_active: true,
      platform: "fansly", live_check: ["send_mass_message"],
    }]);
    expect(both("nova")).toEqual({ can: false, orFallback: false });
  });

  it.each<[string | null, boolean]>([[null, true], ["fansly", false]])(
    "while the roster loads, useCanOrFallback reads the sidebar Platform (%s → %s)",
    (stored, want) => {
      mockUser = { user_id: "owner-A" };
      if (stored === null) window.localStorage.removeItem(PLATFORM_KEY);
      else window.localStorage.setItem(PLATFORM_KEY, stored);
      resetPlatformForTests();
      try {
        expect(both("nova")).toEqual({ can: false, orFallback: want });
      } finally {
        window.localStorage.removeItem(PLATFORM_KEY);
        resetPlatformForTests();
      }
    },
  );
});

describe("useCapability answers a Creator's presentation from the real roster", () => {
  const owner = () => {
    mockUser = { user_id: "owner-A" };
    client.setQueryData(["accounts", "owner-A"], {
      accounts: [
        { id: "fv-granted", platform: "fanvue", live_check: ["send_mass_message"] },
        { id: "fv", platform: "fanvue" },
        { id: "fs", platform: "fansly" },
        { id: "of1", platform: "onlyfans" },
        { id: "odd", platform: "myspace" },
      ],
      active_account_id: null,
      watchers: [],
    });
  };
  const chatter = () => client.setQueryData(chatterAccountsQuery.queryKey, [{
    account_id: "fv-granted", nickname: "n", color: null, owner_id: "o", owner_username: "o", is_active: true,
    platform: "fanvue", live_check: ["send_mass_message"],
  }]);
  const present = (id: string | null | undefined, cap: Capability, opts?: { fallback?: boolean }) =>
    renderHook(() => useCapability(id, cap, opts), { wrapper }).result.current;
  const withSidebar = (stored: Platform, fn: () => void) => {
    window.localStorage.setItem(PLATFORM_KEY, stored);
    resetPlatformForTests();
    try { fn(); } finally {
      window.localStorage.removeItem(PLATFORM_KEY);
      resetPlatformForTests();
    }
  };
  const notChecked: Presentation = { mode: "grey", kind: "unproven", reason: "Not yet checked on Fanvue" };

  it.each<[string, string, Capability, Presentation]>([
    ["a Fanvue mass-message grant shows", "fv-granted", "mass_message", { mode: "show" }],
    ["the grant lights nothing else", "fv-granted", "pin_message", { mode: "grey", kind: "lacks", reason: "Fanvue has no message pinning" }],
    ["an ungranted Fanvue row greys mass messages", "fv", "mass_message", notChecked],
    ["a hide Capability keeps its mode", "fv", "rich_text", { mode: "hide", kind: "lacks", reason: "Fanvue has no rich text" }],
    ["Fansly reads its own reason", "fs", "chat_search", { mode: "grey", kind: "lacks", reason: "Fansly has no in-thread message search" }],
    ["OnlyFans shows", "of1", "mass_message", { mode: "show" }],
    ["an unregistered Platform", "odd", "pin_message", { mode: "grey", kind: "unknown", reason: "This Creator's platform isn't recognised" }],
  ])("owner: %s", (_n, id, cap, want) => {
    owner();
    expect(present(id, cap)).toEqual(want);
    expect(present(id, cap, { fallback: true })).toEqual(want);
  });

  it("a chatter row with a stray grant greys, never shows", () => {
    chatter();
    expect(present("fv-granted", "mass_message")).toEqual(notChecked);
    expect(present("fv-granted", "mass_message", { fallback: true })).toEqual(notChecked);
  });

  it.each<[string, () => void]>([
    ["owner cold cache", () => { mockUser = { user_id: "owner-A" }; }],
    ["chatter cold cache", () => {}],
  ])("unresolved Creator (%s): fallback answers from the sidebar Platform, without it hides", (_n, setup) => {
    setup();
    withSidebar("fansly", () => {
      expect(present("fv", "pin_message", { fallback: true })).toEqual({ mode: "grey", kind: "lacks", reason: "Fansly has no message pinning" });
      expect(present("fv", "pin_message")).toEqual(CAPABILITY_HIDDEN_UNRESOLVED);
    });
    withSidebar("onlyfans", () => {
      expect(present("fv", "pin_message", { fallback: true })).toEqual({ mode: "show" });
      expect(present("fv", "pin_message")).toEqual(CAPABILITY_HIDDEN_UNRESOLVED);
    });
    expect(relay.get).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
  });

  it.each([null, undefined])("no Creator id (%s): fallback reads the sidebar Platform, without it hides", (id) => {
    owner();
    withSidebar("fanvue", () => {
      expect(present(id, "mass_message", { fallback: true })).toEqual(notChecked);
      expect(present(id, "mass_message")).toEqual(CAPABILITY_HIDDEN_UNRESOLVED);
    });
  });

  it.each<[string, () => void]>([
    ["owner", () => {
      mockUser = { user_id: "owner-A" };
      client.setQueryData(["accounts", "owner-A"], { accounts: [], active_account_id: null, watchers: [] });
    }],
    ["chatter", () => client.setQueryData(chatterAccountsQuery.queryKey, [])],
  ])("a loaded empty %s roster hides, with or without fallback, as useCanOrFallback answers false", (_n, setup) => {
    setup();
    withSidebar("onlyfans", () => {
      expect(present("of1", "pin_message", { fallback: true })).toEqual(CAPABILITY_HIDDEN_UNRESOLVED);
      expect(present("of1", "pin_message")).toEqual(CAPABILITY_HIDDEN_UNRESOLVED);
    });
  });

  it("a failed roster read answers from the fallback Platform, as useCanOrFallback does", async () => {
    mockUser = { user_id: "owner-A" };
    await expect(client.fetchQuery({
      queryKey: ["accounts", "owner-A"], queryFn: async () => { throw new Error("offline"); }, retry: false,
    })).rejects.toThrow("offline");
    expect(present("of1", "chat_media", { fallback: true })).toEqual({ mode: "show" });
    expect(present("of1", "chat_media")).toEqual(CAPABILITY_HIDDEN_UNRESOLVED);
  });

  it.each<[string, () => void]>([
    ["owner roster", owner],
    ["chatter roster", chatter],
    ["cold owner cache", () => { mockUser = { user_id: "owner-A" }; }],
  ])("shows exactly when useCan / useCanOrFallback allow (%s)", (_n, setup) => {
    setup();
    for (const stored of ["onlyfans", "fansly", "fanvue"] as const) withSidebar(stored, () => {
      for (const id of ["fv-granted", "fv", "fs", "of1", "odd", "absent", null]) for (const cap of CAPABILITIES) {
        const got = renderHook(() => ({
          bare: useCapability(id, cap).mode === "show",
          fb: useCapability(id, cap, { fallback: true }).mode === "show",
          can: useCan(id, cap),
          orFallback: useCanOrFallback(id, cap),
        }), { wrapper }).result.current;
        expect([id, cap, got.bare, got.fb]).toEqual([id, cap, got.can, got.orFallback]);
      }
    });
  });
});

describe("useCapability follows the roster while mounted", () => {
  const roster = (accounts: Record<string, unknown>[]) => ({ accounts, active_account_id: null, watchers: [] });
  const fanvue = { id: "fv", platform: "fanvue" };
  const fansly = { id: "fs", platform: "fansly" };
  const mount = (id: string, opts?: CapabilityUse) => renderHook(
    ({ id: current }: { id: string }) => useCapability(current, "mass_message", opts), { wrapper, initialProps: { id } });
  const notChecked = (label: string): Presentation => ({ mode: "grey", kind: "unproven", reason: `Not yet checked on ${label}` });
  beforeEach(() => { mockUser = { user_id: "owner-A" }; });

  it("a roster arriving while mounted replaces the fallback answer", async () => {
    const fb = mount("fv", { fallback: true });
    const bare = mount("fv");
    expect(fb.result.current).toEqual({ mode: "show" });
    expect(bare.result.current).toEqual(CAPABILITY_HIDDEN_UNRESOLVED);
    act(() => { client.setQueryData(["accounts", "owner-A"], roster([fanvue])); });
    await waitFor(() => expect(fb.result.current).toEqual(notChecked("Fanvue")));
    await waitFor(() => expect(bare.result.current).toEqual(notChecked("Fanvue")));
  });

  it("a failed refetch keeps the cached rows' answer", async () => {
    client.setQueryData(["accounts", "owner-A"], roster([{ ...fanvue, live_check: ["send_mass_message"] }]));
    const fb = mount("fv", { fallback: true });
    expect(fb.result.current).toEqual({ mode: "show" });
    await act(async () => {
      await expect(client.fetchQuery({
        queryKey: ["accounts", "owner-A"], queryFn: async () => { throw new Error("offline"); }, retry: false, staleTime: 0,
      })).rejects.toThrow("offline");
    });
    expect(client.getQueryState(["accounts", "owner-A"])?.status).toBe("error");
    expect(fb.result.current).toEqual({ mode: "show" });
    expect(mount("fv").result.current).toEqual({ mode: "show" });
  });

  it("switching Creator mid-load answers for the new Creator once the roster lands", async () => {
    const fb = mount("fv", { fallback: true });
    fb.rerender({ id: "fs" });
    expect(fb.result.current).toEqual({ mode: "show" });
    act(() => { client.setQueryData(["accounts", "owner-A"], roster([fanvue, fansly])); });
    await waitFor(() => expect(fb.result.current).toEqual(notChecked("Fansly")));
    fb.rerender({ id: "fv" });
    expect(fb.result.current).toEqual(notChecked("Fanvue"));
  });

  it("a write never falls back: unresolved hides, then the row answers", async () => {
    expectTypeOf<CapabilityUse>().toEqualTypeOf<{ fallback?: boolean }>();
    const w = mount("fv");
    expect(w.result.current).toEqual(CAPABILITY_HIDDEN_UNRESOLVED);
    act(() => { client.setQueryData(["accounts", "owner-A"], roster([{ ...fanvue, live_check: ["send_mass_message"] }])); });
    await waitFor(() => expect(w.result.current).toEqual({ mode: "show" }));
  });
});

describe("NIZ count guard: useAccountRow shares one observer with zero stale timers", () => {
  beforeEach(() => { mockUser = { user_id: "owner-A" }; });

  it("30 row readers share 1 QueryObserver, 0 stale setTimeouts, and skip no-op roster refreshes", async () => {
    const queryKey = ["accounts", "owner-A"] as const;
    client.setQueryData(queryKey, {
      accounts: [{ id: "of1", platform: "onlyfans" }, { id: "fs1", platform: "fansly" }],
      active_account_id: null,
      watchers: [],
    });
    const timeoutSpy = vi.spyOn(globalThis, "setTimeout");
    let renders = 0;

    function Cell({ id }: { id: string }) {
      renders += 1;
      const ok = useCanOrFallback(id, "online_subscribers");
      return <span data-cell={id}>{String(ok)}</span>;
    }

    const ids = Array.from({ length: 30 }, (_, i) => (i % 2 === 0 ? "of1" : "fs1"));
    const { container, unmount } = render(
      <QueryClientProvider client={client}>
        {ids.map((id, i) => <Cell key={i} id={id} />)}
      </QueryClientProvider>,
    );
    expect(container.querySelectorAll('[data-cell="of1"]')[0].textContent).toBe("true");
    expect(container.querySelectorAll('[data-cell="fs1"]')[0].textContent).toBe("false");
    expect(client.getQueryCache().find({ queryKey, exact: true })?.getObserversCount()).toBe(1);
    expect(timeoutSpy).not.toHaveBeenCalled();

    const beforeNoop = renders;
    await act(async () => {
      client.setQueryData(queryKey, {
        accounts: [
          { id: "of1", platform: "onlyfans", nickname: "Renamed" },
          { id: "fs1", platform: "fansly", nickname: "StillFansly" },
        ],
        active_account_id: null,
        watchers: [],
      });
      await new Promise((r) => setTimeout(r, 10));
    });
    expect(renders).toBe(beforeNoop);

    act(() => {
      client.setQueryData(queryKey, {
        accounts: [
          { id: "of1", platform: "onlyfans" },
          { id: "fs1", platform: "onlyfans" },
        ],
        active_account_id: null,
        watchers: [],
      });
    });
    await waitFor(() => expect(container.querySelectorAll('[data-cell="fs1"]')[0].textContent).toBe("true"));

    act(() => {
      client.setQueryData(queryKey, {
        accounts: [{ id: "of1", platform: "onlyfans" }, { id: "fs1", platform: "fansly" }],
        active_account_id: null,
        watchers: [],
      });
    });
    await waitFor(() => expect(container.querySelectorAll('[data-cell="fs1"]')[0].textContent).toBe("false"));
    act(() => { client.clear(); });
    await waitFor(() => expect(container.querySelectorAll('[data-cell="fs1"]')[0].textContent).toBe("true"));
    act(() => {
      client.setQueryData(queryKey, {
        accounts: [{ id: "of1", platform: "onlyfans" }, { id: "fs1", platform: "fansly" }],
        active_account_id: null,
        watchers: [],
      });
    });
    await waitFor(() => expect(container.querySelectorAll('[data-cell="fs1"]')[0].textContent).toBe("false"));
    expect(client.getQueryCache().find({ queryKey, exact: true })?.getObserversCount()).toBe(1);

    unmount();
    expect(client.getQueryCache().find({ queryKey, exact: true })?.getObserversCount()).toBe(0);
  });
});
