import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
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
import { act, cleanup, screen, waitFor } from "@testing-library/react";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);
vi.mock("@/lib/events", async (orig) => ({
  ...(await orig<typeof import("@/lib/events")>()),
  eventBus: { isConnected: () => false, isPaused: () => false, onStateChange: () => () => {}, on: () => () => {} },
}));
vi.mock("@/components/shell/useGrantedPages", () => ({ useActionAllowed: () => true }));
vi.mock("./FanDrawer", () => ({ FanDrawer: () => null }));
vi.mock("@/contexts/UserContext", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/contexts/UserContext")>();
  const value = { user: { user_id: "u-owner", username: "owner" }, loading: false, logout: vi.fn() };
  return { ...actual, useUser: () => value, useOptionalUser: () => value };
});
vi.mock("@/contexts/ChatterContext", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/contexts/ChatterContext")>();
  const value = { chatter: null, loading: false, logout: vi.fn() };
  return { ...actual, useChatter: () => value, useOptionalChatter: () => value };
});
vi.mock("@/contexts/EmployeeContext", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/contexts/EmployeeContext")>();
  const value = { current: null, hydrated: true, pickedId: null, clear: vi.fn() };
  return { ...actual, useEmployee: () => value };
});

import { observerStub, resetComposerHarness, routeRelay, routeRelayExact } from "./composerTestHarness";
import type { OFChatItem } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import { createAppQueryClient } from "@/components/providers";
import { ChatSurface } from "./ChatSurface";

const ACCT = "100000011";
const FAN = 300000009;
const OURS = 9_000_105;

beforeEach(() => {
  resetComposerHarness();
  vi.stubGlobal("IntersectionObserver", observerStub);
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: false, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn(),
    addListener: vi.fn(), removeListener: vi.fn(), onchange: null, dispatchEvent: vi.fn(),
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("ChatSurface live Seen pointer", () => {
  it("flips our newest bubble from Delivered to Seen when the chat-detail poll returns the fan's read pointer", async () => {
    const now = new Date().toISOString();
    routeRelay(`/api/of/v2/chats/${FAN}/messages?`, () => ({
      list: [
        { id: 9_000_101, text: "hey you", fromUser: { id: FAN }, createdAt: now, media: [] },
        { id: OURS, text: "our line", fromUser: { id: Number(ACCT) }, createdAt: now, media: [] },
      ],
      hasMore: false,
    }));
    let answer: ((row: Partial<OFChatItem>) => void) | undefined;
    routeRelayExact(`/api/of/v2/chats/${FAN}`, () => new Promise((r) => { answer = r; }));
    const chat = {
      withUser: { id: FAN, name: "Seen Fan", username: "seenfan", avatar: null },
      hasUnread: false, unreadMessagesCount: 0, isOnline: false, canSendMessage: true, canNotSendReason: null,
      lastReadMessageId: 9_000_100,
    } as unknown as OFChatItem;

    renderWithProviders(
      <ChatSurface accountId={ACCT} fanId={FAN} chat={chat} insightsOpenAtStart={false} />,
      createAppQueryClient(),
    );

    await waitFor(() => expect(screen.getByRole("img", { name: "Delivered" })).toBeTruthy());
    await waitFor(() => expect(answer).toBeDefined());
    expect(screen.queryByRole("img", { name: "Seen" })).toBeNull();

    await act(async () => { answer!({ lastReadMessageId: OURS }); });

    await waitFor(() => expect(screen.getByRole("img", { name: "Seen" }).textContent).toBe("✓✓"));
    expect(screen.queryByRole("img", { name: "Delivered" })).toBeNull();
  });
});
