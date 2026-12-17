import { act, cleanup, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { translateSpy } = vi.hoisted(() => ({ translateSpy: vi.fn() }));

vi.mock("./HeaderTranslate", () => ({
  HeaderTranslate: () => {
    translateSpy();
    return null;
  },
}));
vi.mock("@/hooks/useCan", async () => {
  const { can } = await import("@/lib/platform");
  const { capabilityPresentation } = await import("@/lib/capabilityPresentation");
  const useCan = (_: unknown, cap: Parameters<typeof can>[1]) => can("onlyfans", cap);
  return {
    useCan,
    useCanOrFallback: useCan,
    useCapability: (_: unknown, cap: Parameters<typeof can>[1]) => capabilityPresentation("onlyfans", cap),
    useAccountPlatform: () => "onlyfans",
  };
});
vi.mock("@/lib/relay", async (orig) => ({
  ...(await orig<typeof import("@/lib/relay")>()),
  relay: { get: vi.fn(async () => ({ accounts: [{ id: "acc-1", platform: "onlyfans" }] })), post: vi.fn(), delete: vi.fn() },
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

import type { OFChatItem } from "@/lib/relay";
import { applyTypingEvent } from "@/lib/fanTyping";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { ChatHeader } from "./ChatHeader";

const CHAT = {
  withUser: { id: 201, name: "Fan 201", username: "fan201", avatar: null },
  hasUnread: false,
  unreadMessagesCount: 0,
  isOnline: true,
  canSendMessage: true,
  canNotSendReason: null,
  isMutedNotifications: false,
} as unknown as OFChatItem;

describe("ChatHeader typing isolation (NRT)", () => {
  beforeEach(() => {
    translateSpy.mockClear();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("updates PresenceStatus on typing events without re-rendering ChatHeader siblings", () => {
    const qc = makeTestQueryClient();
    renderWithProviders(
      <ChatHeader
        accountId="acc-1"
        fanId={201}
        chat={CHAT}
        name="Fan 201"
        username="fan201"
        findOpen={false}
        onToggleFind={vi.fn()}
        refreshing={false}
        onRefresh={vi.fn()}
        onOpenNotes={vi.fn()}
        onEditName={vi.fn()}
        insightsOpen={false}
        onToggleInsights={vi.fn()}
      />,
      qc,
    );

    expect(screen.getByText("Available now")).toBeInTheDocument();
    translateSpy.mockClear();

    act(() => {
      applyTypingEvent({ __account_id: "acc-1", chat_typing: { fan_id: 201 } }, "chat_typing");
    });
    expect(screen.getByText("is typing…")).toBeInTheDocument();
    expect(translateSpy).toHaveBeenCalledTimes(0);

    act(() => {
      applyTypingEvent({ __account_id: "acc-1", api2_chat_message: { fromUser: { id: 201 } } }, "api2_chat_message");
    });
    expect(screen.getByText("Available now")).toBeInTheDocument();
    expect(translateSpy).toHaveBeenCalledTimes(0);
  });
});
