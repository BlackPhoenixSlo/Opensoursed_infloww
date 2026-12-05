import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn() } }));

let mockUser: { user_id: string } | null = null;
vi.mock("@/contexts/UserContext", () => ({
  useOptionalUser: () => ({ user: mockUser, loading: false }),
}));

import { useAccountPlatform, useCan, useCanOrFallback } from "@/hooks/useCan";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { PLATFORM_KEY, resetPlatformForTests, type Capability, type Platform } from "@/lib/platform";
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
