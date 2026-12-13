import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const counts = vi.hoisted(() => ({ fanDrawer: 0, header: 0, messageList: 0 }));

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
vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);
vi.mock("@/lib/events", async (orig) => ({
  ...(await orig<typeof import("@/lib/events")>()),
  eventBus: { isConnected: () => false, isPaused: () => false, onStateChange: () => () => {}, on: () => () => {} },
}));
vi.mock("@/components/shell/useGrantedPages", () => ({ useActionAllowed: () => true }));
vi.mock("./FanDrawer", async () => {
  const { memo } = await import("react");
  const FanDrawer = memo(function StubFanDrawer() {
    counts.fanDrawer++;
    return <aside data-testid="stub-fan-drawer" />;
  });
  return { FanDrawer };
});
vi.mock("./ChatHeader", async (orig) => {
  const actual = await orig<typeof import("./ChatHeader")>();
  const { memo } = await import("react");
  const Wrapped = memo(function CountedChatHeader(props: React.ComponentProps<typeof actual.ChatHeader>) {
    counts.header++;
    return <actual.ChatHeader {...props} />;
  });
  return { ...actual, ChatHeader: Wrapped };
});
vi.mock("./MessageList", async (orig) => {
  const actual = await orig<typeof import("./MessageList")>();
  const { memo } = await import("react");
  const Wrapped = memo(function CountedMessageList(props: React.ComponentProps<typeof actual.MessageList>) {
    counts.messageList++;
    return <actual.MessageList {...props} />;
  });
  return { ...actual, MessageList: Wrapped };
});
vi.mock("@/contexts/UserContext", async (orig) => {
  const actual = await orig<typeof import("@/contexts/UserContext")>();
  const value = { user: { user_id: "u-owner", username: "owner" }, loading: false, logout: vi.fn() };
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

import { swipeRuntimeMod } from "@/hooks/useSwipe";
import type { OFChatItem, OFMessage } from "@/lib/relay";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { fanDrawerMod } from "./chatChunks";
import { observerStub, relayPost, resetComposerHarness, routeRelay, routeRelayExact } from "./composerTestHarness";
import { ChatSurface } from "./ChatSurface";
import { AUTO_PIN_BACKSTOP_MS } from "./threadPin";
import { useThreadPin } from "./useThreadPin";

const ACCT = "100000001";
const FAN = 200000001;
const CHAT = {
  __accountId: ACCT,
  withUser: { id: FAN, name: "Fan One", username: "fanone", avatar: null },
  hasUnread: false, unreadMessagesCount: 0, isOnline: false,
  canSendMessage: true, canNotSendReason: null,
} as unknown as OFChatItem;

beforeAll(async () => {
  await Promise.all([swipeRuntimeMod.preload(), fanDrawerMod.preload()]);
});

beforeEach(() => {
  resetComposerHarness();
  counts.fanDrawer = 0;
  counts.header = 0;
  counts.messageList = 0;
  routeRelayExact("/admin/accounts", () => ({ accounts: [{ id: ACCT, platform: "onlyfans" }] }));
  routeRelay(`/api/of/v2/chats/${FAN}/messages`, () => ({
    list: [
      { id: 101, text: "hello", fromUser: { id: FAN, name: "Fan One" }, createdAt: "2026-12-10T10:00:00Z", media: [] },
    ],
    hasMore: false,
  }));
  vi.stubGlobal("IntersectionObserver", observerStub);
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query.includes("min-width: 1024px"),
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
    onchange: null,
    dispatchEvent: vi.fn(),
  }));
  relayPost.mockImplementation((path: string) =>
    Promise.resolve(
      path === `/api/of/v2/chats/${FAN}/messages`
        ? { id: 999, text: "yo", fromUser: { id: Number(ACCT), name: "Creator" }, createdAt: new Date().toISOString(), media: [] }
        : {},
    ));
});

afterEach(() => {
  cleanup();
  relayPost.mockReset();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("NKP guard: ChatSurface send/switch render and layout isolation", () => {
  it("unrelated chats updates and sending a message do not re-render FanDrawer or ChatHeader", async () => {
    const qc = makeTestQueryClient();
    qc.setQueryData(["chats", ACCT], {
      pages: [{ rows: [CHAT], hasMore: false }],
      pageParams: [0],
    });
    renderWithProviders(
      <ChatSurface accountId={ACCT} fanId={FAN} chat={CHAT} insightsOpenAtStart />,
      qc,
    );
    await screen.findByText("hello");
    await screen.findByTestId("stub-fan-drawer");
    await act(async () => { await new Promise((r) => setTimeout(r, 80)); });

    counts.fanDrawer = 0;
    counts.header = 0;
    counts.messageList = 0;

    act(() => {
      qc.setQueryData(["chats", ACCT], {
        pages: [{
          rows: [{ ...CHAT, lastMessage: { id: 500, text: "bump" }, unreadMessagesCount: 2 }],
          hasMore: false,
        }],
        pageParams: [0],
      });
    });
    await act(async () => { await new Promise((r) => setTimeout(r, 30)); });

    expect(counts.fanDrawer).toBe(0);
    expect(counts.header).toBe(0);
    expect(counts.messageList).toBe(0);

    const user = userEvent.setup();
    const ta = screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts');
    await user.type(ta, "yo{Enter}");
    await waitFor(() => expect(screen.getByText("yo")).toBeTruthy());
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

    expect(counts.fanDrawer).toBe(0);
    expect(counts.header).toBe(0);
  });

  it("useThreadPin skips scrollHeight reads on scrolled-up same-length updates and still re-pins when at bottom", async () => {
    vi.useFakeTimers();
    const mk = (id: number) => ({ id, text: `m${id}`, media: [] }) as unknown as OFMessage;
    function Harness({ messages }: { messages: OFMessage[] }) {
      const { containerRef, topSentinelRef } = useThreadPin({
        messages, hasOlder: false, loadingOlder: false, headSettled: true, onLoadOlder: vi.fn(),
      });
      return (
        <div ref={containerRef}>
          <div ref={topSentinelRef} />
          {messages.map((m) => <div key={String(m.id)}>{m.text}</div>)}
        </div>
      );
    }

    const { container, rerender } = render(<Harness messages={[mk(1), mk(2), mk(-1)]} />);
    const el = container.firstElementChild as HTMLElement;
    let reads = 0;
    let scrollHeightVal = 1000;
    let scrollTopVal = 600;
    Object.defineProperty(el, "clientHeight", { configurable: true, get: () => 400 });
    Object.defineProperty(el, "scrollTop", {
      configurable: true,
      get: () => scrollTopVal,
      set: (v: number) => { scrollTopVal = v; },
    });
    Object.defineProperty(el, "scrollHeight", {
      configurable: true,
      get: () => {
        reads++;
        return scrollHeightVal;
      },
    });
    await act(async () => { await vi.advanceTimersByTimeAsync(AUTO_PIN_BACKSTOP_MS + 50); });

    scrollHeightVal = 1080;
    reads = 0;
    rerender(<Harness messages={[mk(1), mk(2), mk(999)]} />);
    expect(scrollTopVal).toBe(1080);
    expect(reads).toBe(1);

    scrollTopVal = 100;
    fireEvent.scroll(el);
    reads = 0;
    scrollHeightVal = 1140;
    rerender(<Harness messages={[mk(1), mk(2), mk(1000)]} />);
    expect(reads).toBe(0);
    expect(scrollTopVal).toBe(100);
  });
});
