import { act, cleanup, render } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { surfaceChildSpy, headerSpy } = vi.hoisted(() => ({
  surfaceChildSpy: vi.fn(),
  headerSpy: vi.fn(),
}));

vi.mock("./MessageList", () => ({
  MessageList: () => {
    surfaceChildSpy("MessageList");
    return <div data-testid="messages" />;
  },
  newestReadPointer: () => null,
}));
vi.mock("./Composer", () => ({
  Composer: () => {
    surfaceChildSpy("Composer");
    return <div data-testid="composer" />;
  },
}));
vi.mock("./ChatHeader", () => ({
  ChatHeader: () => {
    headerSpy();
    return <div data-testid="header" />;
  },
}));
vi.mock("./FanDrawer", () => ({ FanDrawer: () => null }));
vi.mock("./PinnedPanel", () => ({
  PinnedBar: () => {
    surfaceChildSpy("PinnedBar");
    return null;
  },
  PinnedPopover: () => null,
}));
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
vi.mock("@/hooks/useViewLease", () => ({ useViewLease: () => {} }));
vi.mock("@/hooks/useChatScreen", () => ({ useChatScreen: () => {} }));
vi.mock("@/lib/events", () => ({
  eventBus: {
    isConnected: () => true,
    onStateChange: (fn: (up: boolean) => void) => {
      fn(true);
      return () => {};
    },
    inBatch: () => false,
  },
}));
vi.mock("@/lib/relay", async (orig) => ({
  ...(await orig<typeof import("@/lib/relay")>()),
  relay: {
    get: vi.fn(async (path: string) => {
      if (path.includes("/messages?")) return { list: [{ id: 1001, text: "hi", createdAt: "2026-12-16T09:00:00Z", fromUser: { id: 101 } }], hasMore: false };
      if (path.includes("/attribution")) return { by_msg_id: {} };
      if (path.includes("/admin/messages/")) return { messages: [], limit: 30, next_before_id: null };
      if (path.includes("/admin/fans/")) return { custom_nickname: null, script_name: null };
      if (path.includes("/users/me")) return { id: "acc-1", name: "Ava", avatar: null };
      return {};
    }),
    post: vi.fn().mockResolvedValue({}),
  },
}));

import { ChatSurface } from "./ChatSurface";
import { forgetThreadHead } from "@/hooks/useChatMessages";
import type { OFChatItem } from "@/lib/relay";

const ACCT = "acc-1";
const OPEN_FAN = 101;
const CHAT: OFChatItem = {
  __accountId: ACCT,
  withUser: { id: OPEN_FAN, name: "Fan 101", username: "fan101", avatar: null },
  lastMessage: { id: 1001, text: "hi", createdAt: "2026-12-16T09:00:00Z", fromUser: { id: OPEN_FAN } },
  unreadMessagesCount: 0,
  canSendMessage: true,
  canNotSendReason: null,
  countPinnedMessages: 0,
} as OFChatItem;

describe("ChatSurface open-chat render isolation (NRT)", () => {
  let qc: QueryClient;

  beforeEach(() => {
    vi.useFakeTimers();
    forgetThreadHead(ACCT, OPEN_FAN);
    qc = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false } } });
    surfaceChildSpy.mockClear();
    headerSpy.mockClear();
  });

  afterEach(() => {
    cleanup();
    qc.clear();
    forgetThreadHead(ACCT, OPEN_FAN);
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("renders 0 times across the 8s settle cap and 20s staleTime once the open thread has settled", async () => {
    render(
      <QueryClientProvider client={qc}>
        <ChatSurface accountId={ACCT} fanId={OPEN_FAN} chat={CHAT} insightsOpenAtStart={false} prefetchWindowMs={20_000} />
      </QueryClientProvider>,
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_000);
    });
    expect(qc.getQueryData(["messages", ACCT, OPEN_FAN])).toBeDefined();

    surfaceChildSpy.mockClear();
    headerSpy.mockClear();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(25_000);
    });

    expect(surfaceChildSpy).toHaveBeenCalledTimes(0);
    expect(headerSpy).toHaveBeenCalledTimes(0);
  });
});
