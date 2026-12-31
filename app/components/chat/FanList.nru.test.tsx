import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Scope } from "@/contexts/ScopeContext";
import type { AccountMeta, OFChatItem } from "@/lib/relay";
import { chatsQueryKey } from "@/hooks/useChatList";
import { perfPaintOnce } from "@/lib/perfLog";
import { renderWithProviders } from "@/test-utils";
import { observerStub, relayGet, relayPost, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { FanList } from "./FanList";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("@/lib/perfLog");
vi.mock("@/lib/events", async () => (await import("./composerTestHarness")).mockEventsModule());
const menuRenders = vi.hoisted(() => ({ n: 0 }));
vi.mock("./useFanListMenu", async (orig) => {
  const actual = await orig<typeof import("./useFanListMenu")>();
  return { ...actual, useFanListMenu: () => { menuRenders.n += 1; return actual.useFanListMenu(); } };
});
vi.mock("@/hooks/useHeldFor", () => ({ useHeldFor: (active: boolean) => active }));
vi.mock("@/hooks/useDeferredMount", () => ({ useDeferredMount: () => true }));
vi.mock("@/contexts/ScopeContext", () => ({
  useScope: () => ({ scope, setScope: vi.fn(), accountId: scope.kind === "model" ? scope.accountId : null, eventScope: "all" }),
}));
vi.mock("@/components/shell/useIsChatterOnly", () => ({ useIsChatterOnly: () => false }));
vi.mock("@/contexts/UserContext", async (orig) => {
  const value = { user: { username: "owner", user_id: "u1" }, logout: vi.fn() };
  return { ...(await orig<typeof import("@/contexts/UserContext")>()), useUser: () => value, useOptionalUser: () => value };
});
vi.mock("@/contexts/EmployeeContext", async (orig) => {
  const value = { current: null, clear: vi.fn(), hydrated: true };
  return { ...(await orig<typeof import("@/contexts/EmployeeContext")>()), useEmployee: () => value };
});
vi.mock("@/contexts/ChatterContext", async (orig) => {
  const value = { chatter: null, logout: vi.fn() };
  return { ...(await orig<typeof import("@/contexts/ChatterContext")>()), useChatter: () => value, useOptionalChatter: () => value };
});

const ACCT: AccountMeta = { id: "100000001", platform: "onlyfans", nickname: "Ava", is_active: true, has_session: true, proxy_down: false };
const OTHER: AccountMeta = { ...ACCT, id: "100000002", nickname: "Bea" };
let scope: Scope = { kind: "model", accountId: ACCT.id };
const makeChat = (fan: number, accountId = ACCT.id): OFChatItem => ({
  __accountId: accountId,
  withUser: { id: fan, name: `Fan ${fan}`, username: `fan${fan}`, avatar: `https://thumbs.onlyfans.com/public/files/thumbs/a${fan}.jpg` },
  lastMessage: { id: fan * 10, text: `hi ${fan}`, fromUser: { id: fan }, createdAt: "2026-12-13T09:00:00Z" },
  hasUnread: false,
  unreadMessagesCount: 0,
}) as unknown as OFChatItem;

beforeEach(() => {
  scope = { kind: "model", accountId: ACCT.id };
  resetComposerHarness();
  vi.stubGlobal("IntersectionObserver", observerStub);
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: false, media: q, addEventListener: vi.fn(), removeEventListener: vi.fn(),
    addListener: vi.fn(), removeListener: vi.fn(), onchange: null, dispatchEvent: vi.fn(),
  }));
  routeRelay("/admin/accounts", () => ({ accounts: [ACCT, OTHER], active_account_id: ACCT.id }));
  routeRelay("/api/of/v2/chats", () => ({ list: [makeChat(1), makeChat(2), makeChat(3)], hasMore: false }));
  routeRelay("/api/of/v2/lists", () => ({ list: [] }));
  vi.mocked(perfPaintOnce).mockClear();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("FanList model-switch paint + avatar prewarm defer (NRU)", () => {
  it("defers avatar Image() pre-warm until after paint + idle instead of firing during commit", async () => {
    const imgSrcs: string[] = [];
    class TrackingImage {
      _src = "";
      set src(v: string) { this._src = v; imgSrcs.push(v); }
      get src() { return this._src; }
    }
    vi.stubGlobal("Image", TrackingImage);

    const rafQueue: FrameRequestCallback[] = [];
    const idleQueue: (() => void)[] = [];
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
      rafQueue.push(cb);
      return rafQueue.length;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.stubGlobal("requestIdleCallback", (cb: () => void) => {
      idleQueue.push(cb);
      return idleQueue.length;
    });
    vi.stubGlobal("cancelIdleCallback", vi.fn());

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime: Infinity } } });
    qc.setQueryData(chatsQueryKey("model", ACCT.id), {
      pages: [{ rows: [makeChat(1), makeChat(2), makeChat(3)], hasMore: false }],
      pageParams: [0],
    });

    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, qc);
    expect(screen.getByText("Fan 1")).toBeTruthy();
    expect(imgSrcs).toHaveLength(0);

    await act(async () => {
      while (rafQueue.length) rafQueue.shift()!(16);
      while (idleQueue.length) idleQueue.shift()!();
    });
    expect(imgSrcs.length).toBeGreaterThanOrEqual(3);
  });

  it("re-invokes perfPaintOnce for chat.list when a refetch updates dataUpdatedAt even with unchanged rows", async () => {
    const rows = [makeChat(1), makeChat(2)];
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime: Infinity } } });
    const key = chatsQueryKey("model", ACCT.id);
    qc.setQueryData(key, { pages: [{ rows, hasMore: false }], pageParams: [0] }, { updatedAt: 1000 });

    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, qc);
    expect(screen.getByText("Fan 1")).toBeTruthy();
    const callsBefore = vi.mocked(perfPaintOnce).mock.calls.filter(([, kind]) => kind === "chat.list").length;
    expect(callsBefore).toBeGreaterThan(0);

    await act(async () => {
      qc.setQueryData(key, (prev) => prev, { updatedAt: 2000 });
      await Promise.resolve();
    });

    const callsAfter = vi.mocked(perfPaintOnce).mock.calls.filter(([, kind]) => kind === "chat.list").length;
    expect(callsAfter).toBeGreaterThan(callsBefore);
  });

  it("a new message moves its row without redrawing the filter bar's menus (NRT2)", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime: Infinity } } });
    const key = chatsQueryKey("model", ACCT.id);
    qc.setQueryData(key, { pages: [{ rows: [makeChat(1), makeChat(2), { ...makeChat(3), hasUnread: true, unreadMessagesCount: 1 } as OFChatItem], hasMore: false }], pageParams: [0] });
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, qc);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });
    const settled = menuRenders.n;
    expect(settled).toBeGreaterThan(0);

    for (const fan of [2, 3, 2]) {
      const text = `new from ${fan} ${settled}`;
      await act(async () => {
        qc.setQueryData<{ pages: { rows: OFChatItem[] }[] }>(key, (prev) => prev && ({
          ...prev,
          pages: [{ ...prev.pages[0], rows: [
            { ...makeChat(fan), hasUnread: true, unreadMessagesCount: 1, lastMessage: { ...makeChat(fan).lastMessage, text } } as OFChatItem,
            ...prev.pages[0].rows.filter((c) => c.withUser.id !== fan),
          ] }],
        }));
        await Promise.resolve();
      });
      expect(screen.getByText(text)).toBeTruthy();
    }
    expect(menuRenders.n).toBe(settled);
  });

  it("after a Creator switch with both lists cached, Mark all as read and Refresh inbox act on the new Creator only", async () => {
    vi.stubGlobal("confirm", () => true);
    routeRelay("/admin/split-inbox?", () => new Promise(() => {}));
    const unread = (fan: number, accountId: string) =>
      ({ ...makeChat(fan, accountId), hasUnread: true, unreadMessagesCount: 1 }) as OFChatItem;
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime: Infinity } } });
    for (const [id, fans] of [[ACCT.id, [1, 2]], [OTHER.id, [11, 12]]] as const) {
      qc.setQueryData(chatsQueryKey("model", id), { pages: [{ rows: fans.map((f) => unread(f, id)), hasMore: false }], pageParams: [0] });
    }
    const { rerender } = renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, qc);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });
    expect(screen.getByText("Fan 1")).toBeTruthy();

    scope = { kind: "model", accountId: OTHER.id };
    rerender(<FanList selected={null} onSelect={vi.fn()} />);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });
    expect(screen.getByText("Fan 11")).toBeTruthy();
    expect(screen.queryByText("Fan 1")).toBeNull();

    relayPost.mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Inbox settings" }));
    fireEvent.click(screen.getByText("Mark all as read"));
    await waitFor(() => expect(relayPost.mock.calls).toEqual([11, 12].map((fan) =>
      [`/api/of/v2/chats/${fan}/mark-as-read`, undefined, { accountId: OTHER.id }])));

    relayGet.mockClear();
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    fireEvent.click(screen.getByRole("button", { name: "Refresh inbox" }));
    const refreshed = () => relayGet.mock.calls.filter(([path, , , opts]) => path.startsWith("/api/of/v2/chats?") && opts?.refresh);
    await waitFor(() => expect(refreshed().length).toBeGreaterThan(0));
    expect(refreshed().map(([, ctx]) => ctx?.accountId)).toEqual(refreshed().map(() => OTHER.id));
    expect(invalidate.mock.calls.map(([f]) => f?.queryKey).filter((k) => k?.[0] === "split-inbox")).toEqual([["split-inbox", OTHER.id]]);
  });
});
