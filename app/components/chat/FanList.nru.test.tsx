import { act, cleanup, screen } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Scope } from "@/contexts/ScopeContext";
import type { AccountMeta, OFChatItem } from "@/lib/relay";
import { chatsQueryKey } from "@/hooks/useChatList";
import { perfPaintOnce } from "@/lib/perfLog";
import { renderWithProviders } from "@/test-utils";
import { observerStub, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { FanList } from "./FanList";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("@/lib/perfLog");
vi.mock("@/lib/events", async () => (await import("./composerTestHarness")).mockEventsModule());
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
const scope: Scope = { kind: "model", accountId: ACCT.id };
const makeChat = (fan: number): OFChatItem => ({
  __accountId: ACCT.id,
  withUser: { id: fan, name: `Fan ${fan}`, username: `fan${fan}`, avatar: `https://thumbs.onlyfans.com/public/files/thumbs/a${fan}.jpg` },
  lastMessage: { id: fan * 10, text: `hi ${fan}`, fromUser: { id: fan }, createdAt: "2026-12-13T09:00:00Z" },
  hasUnread: false,
  unreadMessagesCount: 0,
}) as unknown as OFChatItem;

beforeEach(() => {
  resetComposerHarness();
  vi.stubGlobal("IntersectionObserver", observerStub);
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: false, media: q, addEventListener: vi.fn(), removeEventListener: vi.fn(),
    addListener: vi.fn(), removeListener: vi.fn(), onchange: null, dispatchEvent: vi.fn(),
  }));
  routeRelay("/admin/accounts", () => ({ accounts: [ACCT], active_account_id: ACCT.id }));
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
});
