import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type Handler = (e: Record<string, unknown>, type: string) => void;
const { AID, OTHER } = vi.hoisted(() => ({ AID: "10000001", OTHER: "10000009" }));
const OPEN = 501;
const CLOSED = 502;

const { reads, handlers } = vi.hoisted(() => ({ reads: [] as string[], handlers: new Map<string, Set<Handler>>() }));
let missed = false;
const chat = (id: number, unread: number) => ({
  withUser: { id }, lastMessage: { id: id * 100 + unread, createdAt: "2026-12-02T10:00:00Z", text: "x" },
  hasUnread: unread > 0, unreadMessagesCount: unread,
});
vi.mock("@/lib/relay", async (orig) => ({
  ...(await orig<typeof import("@/lib/relay")>()),
  relayFocus: () => null,
  relay: {
    post: vi.fn(),
    get: vi.fn(async (path: string, ctx?: { accountId?: string }) => {
      if (path === "/auth/cells") {
        return {
          actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s01", "s02"], control: "s00",
          accounts: [{ platform: "privacy", account_id: AID, cell: "s02" }, { platform: "onlyfans", account_id: OTHER, cell: "s01" }],
        };
      }
      if (path.startsWith("/admin/")) return { fans: {}, messages: [], list: [] };
      reads.push(`${ctx?.accountId} ${path}`);
      if (path.includes("/messages")) {
        if (path.includes("peek=1")) throw new Error("peek_marks_read");
        return { list: [], hasMore: false };
      }
      return { list: [chat(OPEN, missed ? 3 : 0), chat(CLOSED, missed ? 3 : 1)], hasMore: false };
    }),
  },
}));

vi.mock("@/lib/events", () => ({
  eventBus: {
    isPaused: () => false,
    isConnected: () => true,
    badgesOnly: () => false,
    on(type: string, fn: Handler) {
      if (!handlers.has(type)) handlers.set(type, new Set());
      handlers.get(type)!.add(fn);
      return () => handlers.get(type)!.delete(fn);
    },
    onStateChange: (fn: (c: boolean) => void) => { fn(true); return () => {}; },
    onStreamState: () => () => {},
  },
}));
let cells = false;
vi.mock("@/lib/cellFlag", async (orig) => ({ ...(await orig<object>()), cellMode: () => cells }));
vi.mock("@/hooks/useCan", async (orig) => ({ ...(await orig<object>()), useCan: () => true, useCanOrFallback: () => true }));
vi.mock("@/hooks/useAccountRow", async (orig) => ({ ...(await orig<object>()), useAccountCan: () => true }));
let solo = false;
let scope: { kind: "all" } | { kind: "model"; accountId: string };
vi.mock("@/contexts/ScopeContext", () => ({
  useScope: () => ({ scope, setScope: vi.fn(), accountId: AID, eventScope: "all" }),
}));
vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<object>()), useUser: () => ({ user: null, loading: false }), useOptionalUser: () => null,
}));
vi.mock("@/contexts/ChatterContext", async (orig) => ({
  ...(await orig<object>()), useChatter: () => ({ chatter: null }), useOptionalChatter: () => null,
}));
vi.mock("@/hooks/useAccounts", () => {
  const both = [{ id: AID, platform: "privacy" }, { id: OTHER, platform: "onlyfans" }];
  const one = both.slice(0, 1);
  const rows = () => (solo ? one : both);
  return { useAccounts: () => ({ data: { accounts: rows() } }), useActiveAccounts: rows, usePlatformAccounts: rows };
});

import { rosterKey } from "@/hooks/useAccountRow";
import { useAccountStateEvents } from "@/hooks/useAccountStateEvents";
import { useChatList } from "@/hooks/useChatList";
import { useChatMessages } from "@/hooks/useChatMessages";
import { useUnreadMessagesPrefetch } from "@/hooks/useUnreadMessagesPrefetch";
import { ROSTER_BUMPS_KEY } from "@/hooks/useRosterBumps";
import { pendingCount, type RosterBumps } from "@/hooks/rosterBumps";
import { forgetCellMap, refreshCellMap } from "@/lib/cellMap";
import { relay } from "@/lib/relay";
import { resetScreenBundles, useScreen } from "@/lib/screenBundle";
import { bundlePath, type Screen } from "@/lib/screenKey";

const INBOX: Screen = { kind: "inbox", cursor: 0 };

let qc: QueryClient;
const otherAccount = vi.fn(async () => []);
const threadReads = (fan: number) => reads.filter((r) => r.includes(`/chats/${fan}/messages`));
const listReads = () => reads.filter((r) => /\/chats(\?|$)/.test(r));
const emit = (type: string, e: Record<string, unknown>) =>
  act(async () => { for (const fn of handlers.get(type) ?? []) fn(e, type); });
const idle = () => waitFor(() => expect(qc.isFetching()).toBe(0));

async function mountChat(chats = 2) {
  qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  qc.setQueryData(rosterKey({ kind: "chatter" }), [
    { account_id: AID, platform: "privacy" }, { account_id: OTHER, platform: "onlyfans" }]);
  qc.setQueryData(["messages", AID, CLOSED], [{ id: 1, text: "old" }]);
  const h = renderHook(() => {
    useAccountStateEvents();
    useScreen(scope.kind === "all" ? INBOX : null);
    useChatMessages({ accountId: AID, fanId: OPEN });
    useQuery({ queryKey: ["messages", OTHER, 7], queryFn: otherAccount });
    const list = useChatList({});
    useUnreadMessagesPrefetch(list.data, list.data.length > 0);
    return list.data;
  }, { wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider> });
  await waitFor(() => expect(h.result.current.length).toBe(chats));
  await idle();
  expect(threadReads(OPEN).length).toBeGreaterThan(0);
  reads.length = 0;
  otherAccount.mockClear();
  missed = true;
  return h;
}

beforeEach(() => { handlers.clear(); reads.length = 0; missed = false; cells = false; solo = false; scope = { kind: "model", accountId: AID }; });
afterEach(() => { cleanup(); qc.clear(); forgetCellMap(); resetScreenBundles(); vi.unstubAllGlobals(); });

describe("a Privacy resync that names one account", () => {
  const named = { resync: {}, accounts: [AID], __account_id: AID };
  it.each<[string, boolean, Record<string, unknown>]>([
    ["no cells", false, named],
    ["a cell map", true, { ...named, cell: "s02", data_gen: 3 }],
    ["a second tab's widened list", true, { resync: {}, cell: "s02", accounts: [AID, "10000002", "10000003"] }],
  ])("%s: refetches the open thread and the inbox, never a closed thread", async (_n, withMap, frame) => {
    cells = withMap;
    if (withMap) await refreshCellMap();
    const h = await mountChat();

    await emit("resync", frame);

    await waitFor(() => expect(h.result.current.map((c) => c.unreadMessagesCount)).toEqual([3, 3]));
    await idle();
    expect(listReads().length).toBeGreaterThan(0);
    expect(threadReads(OPEN).filter((r) => !r.includes("peek=1")).length).toBeGreaterThan(0);
    expect(threadReads(CLOSED).filter((r) => !r.includes("peek=1"))).toEqual([]);
    expect(otherAccount).not.toHaveBeenCalled();
  });

  it("without cells the inbox of every account reads only the named one again", async () => {
    scope = { kind: "all" };
    const h = await mountChat(4);

    await emit("resync", named);

    const unread = () => h.result.current.map((c) => `${c.__accountId} ${c.unreadMessagesCount}`).sort();
    await waitFor(() => expect(unread()).toEqual([`${AID} 3`, `${AID} 3`, `${OTHER} 0`, `${OTHER} 1`]));
    await idle();
    expect(listReads().filter((r) => r.startsWith(OTHER))).toEqual([]);
  });

  it.each([["among others", false], ["the only one", true]])(
    "the all-accounts inbox reads the named account (%s) without the bundle that reads every OnlyFans one", async (_n, alone) => {
      scope = { kind: "all" };
      solo = alone;
      const h = await mountChat(alone ? 2 : 4);
      const real = await vi.importActual<typeof import("@/lib/relay")>("@/lib/relay");
      const fake = vi.mocked(relay.get).getMockImplementation()!;
      const fetched: string[] = [];
      vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
        fetched.push(url);
        const aid = new Headers(init?.headers).get("X-Account-Id") ?? undefined;
        return new Response(JSON.stringify(url.startsWith("/api/") ? await fake(url, { accountId: aid }) : { answers: [] }));
      });
      vi.mocked(relay.get).mockImplementation(real.relay.get as typeof relay.get);
      try {
        await emit("resync", named);
        await waitFor(() => expect(h.result.current.filter((c) => c.unreadMessagesCount === 3).length).toBe(2));
        await idle();
      } finally {
        vi.mocked(relay.get).mockImplementation(fake);
      }
      expect(listReads().every((r) => r.startsWith(AID))).toBe(true);
      const bundle = bundlePath(INBOX).split("?")[0];
      expect(fetched.filter((u) => u.startsWith(bundle))).toEqual([]);
    });

  it("without a roster in the cache the open thread is still refetched", async () => {
    await mountChat();
    qc.removeQueries({ queryKey: rosterKey({ kind: "chatter" }) });
    await emit("resync", named);
    await waitFor(() => expect(threadReads(OPEN).filter((r) => !r.includes("peek=1")).length).toBeGreaterThan(0));
  });

  it("keeps the unread bump the same reconnect just added", async () => {
    await mountChat();
    await emit("chat_bumped", { __account_id: AID, chat_bumped: { fan_id: String(CLOSED), message_id: "m99" } });
    const pending = () => pendingCount(qc.getQueryData<RosterBumps>(ROSTER_BUMPS_KEY), AID);
    expect(pending()).toBe(1);
    await emit("resync", named);
    expect(pending()).toBe(1);
  });
});
