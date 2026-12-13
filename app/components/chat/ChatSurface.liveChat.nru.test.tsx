import { act, cleanup } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { QueryClient } from "@tanstack/react-query";

const { composerRenderSpy } = vi.hoisted(() => ({ composerRenderSpy: vi.fn() }));

vi.mock("./MessageList", () => ({ MessageList: () => <div data-testid="messages" />, newestReadPointer: () => null }));
vi.mock("./Composer", () => ({
  Composer: (props: { fanId?: number | string; canSend?: boolean; cannotSendReason?: string | null }) => {
    composerRenderSpy(props.fanId, props.canSend, props.cannotSendReason);
    return <div data-testid="composer" data-can-send={String(props.canSend)} />;
  },
}));
vi.mock("./ChatHeader", () => ({
  ChatHeader: ({ name }: { name?: string }) => <div data-testid="header">{name}</div>,
}));
vi.mock("./FanDrawer", () => ({ FanDrawer: () => null }));
vi.mock("./PinnedPanel", () => ({ PinnedBar: () => null, PinnedPopover: () => null }));
vi.mock("@/components/shell/useGrantedPages", () => ({ useActionAllowed: () => true }));
vi.mock("@/contexts/UserContext", async (orig) => {
  const actual = await orig<typeof import("@/contexts/UserContext")>();
  const value = { user: { user_id: "u1", username: "owner" }, loading: false, logout: vi.fn() };
  return { ...actual, useUser: () => value, useOptionalUser: () => value };
});
vi.mock("@/contexts/ChatterContext", async (orig) => {
  const actual = await orig<typeof import("@/contexts/ChatterContext")>();
  const value = { chatter: null, loading: false, logout: vi.fn() };
  return { ...actual, useChatter: () => value, useOptionalChatter: () => value };
});
vi.mock("@/contexts/EmployeeContext", async (orig) => {
  const actual = await orig<typeof import("@/contexts/EmployeeContext")>();
  const value = { current: null, hydrated: true, pickedId: null, clear: vi.fn() };
  return { ...actual, useEmployee: () => value };
});
vi.mock("@/hooks/useAccounts", () => ({
  useAccountPlatform: () => "onlyfans",
  useAccounts: () => ({ data: { accounts: [{ id: "acc-1", nickname: "Ava", is_active: true }] } }),
  useCan: () => true,
  useCapability: () => ({ supported: true }),
}));
vi.mock("@/hooks/useCan", async () => {
  const { can } = await import("@/lib/platform");
  const { capabilityPresentation } = await import("@/lib/capabilityPresentation");
  return {
    useCapability: (_: unknown, cap: Parameters<typeof can>[1]) => capabilityPresentation("onlyfans", cap),
    useCan: (_: unknown, cap: Parameters<typeof can>[1]) => can("onlyfans", cap),
    useCanOrFallback: (_: unknown, cap: Parameters<typeof can>[1]) => can("onlyfans", cap),
    useAccountPlatform: (id: string | null | undefined) => (id ? "onlyfans" : null),
  };
});
vi.mock("@/hooks/useChatMessages", () => ({
  useChatMessages: () => ({
    data: [], isLoading: false, isError: false, isFetching: false, isFetchingNextPage: false,
    hasOlder: false, loadOlder: vi.fn(), refetch: vi.fn(),
  }),
  useChatSeed: () => ({ rows: null, isLoading: false }),
  useChatPinned: () => ({ data: [] }),
  useChatAttribution: () => ({ data: null, dataUpdatedAt: 0 }),
  msgAttributionKey: (a: string, f: unknown) => ["msg-attr", a, f],
}));
vi.mock("@/hooks/useFan", () => ({ useFan: () => ({ data: null }) }));
vi.mock("@/hooks/useOFUser", () => ({ useOFUserName: () => null, useCachedOFUser: () => null }));
vi.mock("@/hooks/useServerScheduledSends", () => ({
  useServerScheduledSends: () => ({ data: [] }),
  useCancelServerScheduled: () => ({ mutate: vi.fn() }),
  scheduledToPseudoMessage: () => null,
}));
vi.mock("./useDetectedFanLanguage", () => ({
  useDetectedFanLanguage: () => ({ language: null, detecting: false, failed: false, translations: new Map() }),
}));
vi.mock("@/hooks/useIsDesktop", async (orig) => ({
  ...(await orig<typeof import("@/hooks/useIsDesktop")>()),
  useIsDesktop: () => true,
  useMediaQuery: () => false,
}));
vi.mock("@/lib/relay", async (orig) => ({
  ...(await orig<typeof import("@/lib/relay")>()),
  relay: { get: vi.fn().mockResolvedValue({}), post: vi.fn().mockResolvedValue({}) },
}));

import { ChatSurface } from "./ChatSurface";
import type { OFChatItem } from "@/lib/relay";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";

const ACCT = "acc-1";
const OPEN_FAN = 101;
const makeChat = (accountId: string, fanId: number, extra: Partial<OFChatItem> = {}): OFChatItem => ({
  __accountId: accountId,
  withUser: { id: fanId, name: `Fan ${fanId}`, username: `fan${fanId}`, avatar: null },
  lastMessage: { id: fanId * 10, text: `hi ${fanId}`, createdAt: "2026-12-13T09:00:00Z", fromUser: { id: fanId } },
  unreadMessagesCount: 0,
  canSendMessage: true,
  canNotSendReason: null,
  ...extra,
} as OFChatItem);

let qc: QueryClient;

beforeEach(() => {
  qc = makeTestQueryClient();
  qc.setDefaultOptions({ queries: { gcTime: Infinity, retry: false } });
  composerRenderSpy.mockClear();
});

afterEach(() => {
  cleanup();
  qc.clear();
  vi.restoreAllMocks();
});

describe("ChatSurface scoped liveChat subscription (NRU)", () => {
  it("skips scans for other creators and coalesces same-tick bursts into one scan", async () => {
    const openChat = makeChat(ACCT, OPEN_FAN);
    qc.setQueryData(["chats", "model", ACCT, null, null, null, 20], {
      pages: [{ rows: [openChat, makeChat(ACCT, 202)], hasMore: false }],
      pageParams: [0],
    });

    const { getByTestId } = renderWithProviders(
      <ChatSurface accountId={ACCT} fanId={OPEN_FAN} chat={openChat} insightsOpenAtStart={false} />,
      qc,
    );
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    const findAllSpy = vi.spyOn(qc.getQueryCache(), "findAll");

    await act(async () => {
      for (let i = 0; i < 10; i++) {
        qc.setQueryData(["chats", "model", "acc-other", null, null, null, 20], {
          pages: [{ rows: [makeChat("acc-other", 700 + i)], hasMore: false }],
          pageParams: [0],
        });
      }
      await Promise.resolve();
    });

    const otherCreatorScans = findAllSpy.mock.calls.filter(
      ([f]) => Array.isArray(f?.queryKey) && f.queryKey[0] === "chats",
    ).length;
    expect(otherCreatorScans).toBe(0);

    findAllSpy.mockClear();
    await act(async () => {
      for (let i = 0; i < 10; i++) {
        qc.setQueryData(["chats", "model", ACCT, null, null, null, 20], {
          pages: [{ rows: [openChat, makeChat(ACCT, 500 + i)], hasMore: false }],
          pageParams: [0],
        });
      }
      await Promise.resolve();
    });

    const burstScans = findAllSpy.mock.calls.filter(
      ([f]) => Array.isArray(f?.queryKey) && f.queryKey[0] === "chats",
    ).length;
    expect(burstScans).toBe(1);

    await act(async () => {
      qc.setQueryData(["chats", "model", ACCT, null, null, null, 20], {
        pages: [{ rows: [makeChat(ACCT, OPEN_FAN, { canSendMessage: false, canNotSendReason: "blocked" })], hasMore: false }],
        pageParams: [0],
      });
      await Promise.resolve();
    });

    expect(getByTestId("composer").dataset.canSend).toBe("false");
  });

  it("updates liveChat from Cell-mode chats keys with scope token suffix", async () => {
    const openChat = makeChat(ACCT, OPEN_FAN, { canSendMessage: true });
    const cellKey = ["chats", "model", `${ACCT},@u:1:2`, null, null, null, 20];
    qc.setQueryData(cellKey, {
      pages: [{ rows: [openChat], hasMore: false }],
      pageParams: [0],
    });

    const { getByTestId } = renderWithProviders(
      <ChatSurface accountId={ACCT} fanId={OPEN_FAN} chat={openChat} insightsOpenAtStart={false} />,
      qc,
    );
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    expect(getByTestId("composer").dataset.canSend).toBe("true");

    await act(async () => {
      qc.setQueryData(cellKey, {
        pages: [{ rows: [makeChat(ACCT, OPEN_FAN, { canSendMessage: false, canNotSendReason: "blocked" })], hasMore: false }],
        pageParams: [0],
      });
      await Promise.resolve();
    });

    expect(getByTestId("composer").dataset.canSend).toBe("false");
  });

  it("cancels stale queued liveChat update when switching to another fan", async () => {
    const fanA = makeChat(ACCT, 101, { canSendMessage: true });
    const fanB = makeChat(ACCT, 202, { canSendMessage: true });
    const { getByTestId, rerender } = renderWithProviders(
      <ChatSurface accountId={ACCT} fanId={101} chat={fanA} insightsOpenAtStart={false} />,
      qc,
    );
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    expect(getByTestId("composer").dataset.canSend).toBe("true");

    composerRenderSpy.mockClear();
    await act(async () => {
      qc.setQueryData(["chats", "model", ACCT, null, null, null, 20], {
        pages: [{ rows: [makeChat(ACCT, 101, { canSendMessage: false, canNotSendReason: "blocked" })], hasMore: false }],
        pageParams: [0],
      });
      rerender(<ChatSurface accountId={ACCT} fanId={202} chat={fanB} insightsOpenAtStart={false} />);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(composerRenderSpy.mock.calls.some(([fid, canSend]) => fid === 202 && canSend === false)).toBe(false);
    expect(getByTestId("composer").dataset.canSend).toBe("true");
  });

  it("rescans liveChat when an obsolete covering chats query is removed while another copy remains", async () => {
    const openChat = makeChat(ACCT, OPEN_FAN, { canSendMessage: true });
    const activeKey = ["chats", "model", ACCT, null, null, null, 20];
    const staleKey = ["chats", "model", ACCT, "unread", null, null, 20];
    qc.setQueryData(activeKey, {
      pages: [{ rows: [makeChat(ACCT, OPEN_FAN, { canSendMessage: true, canNotSendReason: null })], hasMore: false }],
      pageParams: [0],
    }, { updatedAt: 1_000 });
    qc.setQueryData(staleKey, {
      pages: [{ rows: [makeChat(ACCT, OPEN_FAN, { canSendMessage: false, canNotSendReason: "blocked" })], hasMore: false }],
      pageParams: [0],
    }, { updatedAt: 2_000 });

    const { getByTestId } = renderWithProviders(
      <ChatSurface accountId={ACCT} fanId={OPEN_FAN} chat={openChat} insightsOpenAtStart={false} />,
      qc,
    );
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    expect(getByTestId("composer").dataset.canSend).toBe("false");

    await act(async () => {
      qc.removeQueries({ queryKey: staleKey, exact: true });
      await Promise.resolve();
    });

    expect(getByTestId("composer").dataset.canSend).toBe("true");
  });

  it("preserves a blocked composer after eviction even when an unrelated empty search query is added", async () => {
    const openChat = makeChat(ACCT, OPEN_FAN, { canSendMessage: true });
    const listKey = ["chats", "model", ACCT, null, null, null, 20];
    qc.setQueryData(listKey, {
      pages: [{ rows: [makeChat(ACCT, OPEN_FAN, { canSendMessage: false, canNotSendReason: "blocked" })], hasMore: false }],
      pageParams: [0],
    });

    const { getByTestId } = renderWithProviders(
      <ChatSurface accountId={ACCT} fanId={OPEN_FAN} chat={openChat} insightsOpenAtStart={false} />,
      qc,
    );
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    expect(getByTestId("composer").dataset.canSend).toBe("false");

    await act(async () => {
      qc.removeQueries({ queryKey: listKey, exact: true });
      await Promise.resolve();
    });
    expect(getByTestId("composer").dataset.canSend).toBe("false");

    await act(async () => {
      qc.setQueryData(["chats", "model", ACCT, null, null, "zzz", 20], {
        pages: [{ rows: [], hasMore: false }],
        pageParams: [0],
      });
      await Promise.resolve();
    });
    expect(getByTestId("composer").dataset.canSend).toBe("false");

    await act(async () => {
      qc.setQueryData(listKey, {
        pages: [{ rows: [makeChat(ACCT, OPEN_FAN, { canSendMessage: true, canNotSendReason: null })], hasMore: false }],
        pageParams: [0],
      });
      await Promise.resolve();
    });
    expect(getByTestId("composer").dataset.canSend).toBe("true");
  });
});
