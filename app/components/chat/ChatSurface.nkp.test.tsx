import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const counts = vi.hoisted(() => ({ fanDrawer: 0, header: 0, messageList: 0, composer: 0, toolbar: 0 }));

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
vi.mock("./Composer", async (orig) => {
  const actual = await orig<typeof import("./Composer")>();
  const { memo } = await import("react");
  const Inner = (actual.Composer as unknown as { type: (props: React.ComponentProps<typeof actual.Composer>) => React.ReactNode }).type;
  const Wrapped = memo(function CountedComposer(props: React.ComponentProps<typeof actual.Composer>) {
    counts.composer++;
    return Inner(props);
  });
  return { ...actual, Composer: Wrapped };
});
vi.mock("./ComposerToolbar", async (orig) => {
  const actual = await orig<typeof import("./ComposerToolbar")>();
  const { memo } = await import("react");
  const Inner = (actual.ComposerToolbar as unknown as { type: (props: React.ComponentProps<typeof actual.ComposerToolbar>) => React.ReactNode }).type;
  const Wrapped = memo(function CountedComposerToolbar(props: React.ComponentProps<typeof actual.ComposerToolbar>) {
    counts.toolbar++;
    return Inner(props);
  });
  return { ...actual, ComposerToolbar: Wrapped };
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

import { memo } from "react";
import { swipeRuntimeMod } from "@/hooks/useSwipe";
import { resetTranslationsForTests } from "@/hooks/useTranslations";
import { fanLanguageKey } from "@/lib/fanLanguage";
import type { OFChatItem, OFMessage } from "@/lib/relay";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { fanDrawerMod } from "./chatChunks";
import { observerStub, relayPost, resetComposerHarness, routeRelay, routeRelayExact, translationReadyClient } from "./composerTestHarness";
import { ChatSurface } from "./ChatSurface";
import { AUTO_PIN_BACKSTOP_MS } from "./threadPin";
import { useThreadTranslations, type ThreadTranslations } from "./useDetectedFanLanguage";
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
  counts.composer = 0;
  counts.toolbar = 0;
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

  it("inflight send count updates only the leaf badge: send settle does not re-render Composer or ComposerToolbar", async () => {
    let resolveSend: ((v: unknown) => void) | null = null;
    let nextId = 999;
    relayPost.mockImplementation((path: string) =>
      path === `/api/of/v2/chats/${FAN}/messages`
        ? new Promise((r) => { resolveSend = r; })
        : Promise.resolve({}));

    const qc = makeTestQueryClient();
    const user = userEvent.setup();
    renderWithProviders(
      <ChatSurface key={`${ACCT}:${FAN}`} accountId={ACCT} fanId={FAN} chat={CHAT} insightsOpenAtStart={false} />,
      qc,
    );
    await screen.findByText("hello");
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

    const ta = screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts');
    const measureSend = async (text: string) => {
      await user.type(ta, text);
      await user.keyboard("{Enter}");
      await screen.findByText("1 sending…");

      counts.composer = 0;
      counts.toolbar = 0;
      await act(async () => {
        resolveSend?.({ id: nextId++, text, fromUser: { id: Number(ACCT), name: "Creator" }, createdAt: new Date().toISOString(), media: [] });
        resolveSend = null;
        await new Promise((r) => setTimeout(r, 30));
      });
      expect(screen.queryByText(/sending…/)).toBeNull();
      return { composer: counts.composer, toolbar: counts.toolbar };
    };

    try {
      const first = await measureSend("first");
      const second = await measureSend("second");

      expect({ first, second }).toEqual({
        first: { composer: 0, toolbar: 0 },
        second: { composer: 0, toolbar: 0 },
      });
    } finally {
      if (resolveSend) {
        await act(async () => {
          resolveSend?.({ id: nextId++, text: "cleanup", fromUser: { id: Number(ACCT), name: "Creator" }, createdAt: new Date().toISOString(), media: [] });
          resolveSend = null;
          await new Promise((r) => setTimeout(r, 20));
        });
      }
    }
  });

  it("inflight badge stays scoped per chat, counts concurrent sends, survives fan switch, and clears on error", async () => {
    const FAN2 = 200000002;
    const CHAT2 = {
      __accountId: ACCT,
      withUser: { id: FAN2, name: "Fan Two", username: "fantwo", avatar: null },
      hasUnread: false, unreadMessagesCount: 0, isOnline: false,
      canSendMessage: true, canNotSendReason: null,
    } as unknown as OFChatItem;
    routeRelay(`/api/of/v2/chats/${FAN2}/messages`, () => ({
      list: [{ id: 201, text: "hey two", fromUser: { id: FAN2, name: "Fan Two" }, createdAt: "2026-12-10T10:00:00Z", media: [] }],
      hasMore: false,
    }));

    let cleaning = false;
    let msgPosts = 0;
    const pending: Array<{ resolve: (v: unknown) => void; reject: (e: unknown) => void }> = [];
    relayPost.mockImplementation((path: string) => {
      if (path === `/api/of/v2/chats/${FAN}/messages`) {
        if (cleaning) return Promise.reject(new Error("cleanup"));
        msgPosts++;
        return new Promise((resolve, reject) => { pending.push({ resolve, reject }); });
      }
      return Promise.resolve({});
    });

    const qc = makeTestQueryClient();
    const user = userEvent.setup();
    const view = renderWithProviders(
      <ChatSurface key={`${ACCT}:${FAN}`} accountId={ACCT} fanId={FAN} chat={CHAT} insightsOpenAtStart={false} />,
      qc,
    );
    await screen.findByText("hello");
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

    try {
      const ta = screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts');
      await user.type(ta, "one{Enter}");
      await screen.findByText("1 sending…");

      await user.type(ta, "two{Enter}");
      await screen.findByText("2 sending…");
      expect(msgPosts).toBe(1);

      view.rerender(
        <ChatSurface key={`${ACCT}:${FAN2}`} accountId={ACCT} fanId={FAN2} chat={CHAT2} insightsOpenAtStart={false} />,
      );
      await screen.findByText("hey two");
      expect(screen.queryByText(/sending…/)).toBeNull();

      view.rerender(
        <ChatSurface key={`${ACCT}:${FAN}`} accountId={ACCT} fanId={FAN} chat={CHAT} insightsOpenAtStart={false} />,
      );
      await screen.findByText("2 sending…");

      expect(pending).toHaveLength(1);
      await act(async () => {
        pending.shift()!.resolve({ id: 991, text: "one", fromUser: { id: Number(ACCT), name: "Creator" }, createdAt: new Date().toISOString(), media: [] });
        await new Promise((r) => setTimeout(r, 30));
      });
      await screen.findByText("1 sending…");
      expect(msgPosts).toBe(2);

      expect(pending).toHaveLength(1);
      await act(async () => {
        pending.shift()!.reject(new Error("boom"));
        await new Promise((r) => setTimeout(r, 30));
      });
      expect(screen.queryByText(/sending…/)).toBeNull();
      expect(msgPosts).toBe(2);
    } finally {
      cleaning = true;
      if (pending.length > 0) {
        await act(async () => {
          while (pending.length > 0) pending.shift()?.reject(new Error("cleanup"));
          await new Promise((r) => setTimeout(r, 30));
        });
      }
    }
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

  it("useThreadPin refreshes atBottomRef after a viewport resize without scroll", async () => {
    vi.useFakeTimers();
    let roCb: ResizeObserverCallback | null = null;
    class FakeRO {
      constructor(cb: ResizeObserverCallback) { roCb = cb; }
      observe = vi.fn();
      disconnect = vi.fn();
    }
    vi.stubGlobal("ResizeObserver", FakeRO);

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
    let clientHeightVal = 400;
    let scrollHeightVal = 1000;
    let scrollTopVal = 600;
    Object.defineProperty(el, "clientHeight", { configurable: true, get: () => clientHeightVal });
    Object.defineProperty(el, "scrollTop", {
      configurable: true,
      get: () => scrollTopVal,
      set: (v: number) => { scrollTopVal = v; },
    });
    Object.defineProperty(el, "scrollHeight", { configurable: true, get: () => scrollHeightVal });
    await act(async () => { await vi.advanceTimersByTimeAsync(AUTO_PIN_BACKSTOP_MS + 50); });

    act(() => {
      roCb?.([{ contentRect: { height: 400 } } as ResizeObserverEntry], {} as ResizeObserver);
    });

    scrollTopVal = 490;
    fireEvent.scroll(el);

    clientHeightVal = 480;
    act(() => {
      roCb?.([{ contentRect: { height: 480 } } as ResizeObserverEntry], {} as ResizeObserver);
    });

    scrollHeightVal = 1050;
    rerender(<Harness messages={[mk(1), mk(2), mk(999)]} />);
    expect(scrollTopVal).toBe(1050);
  });

  it("useThreadTranslations emits a fresh object when a delayed translation resolves so memoized children repaint", async () => {
    resetTranslationsForTests();
    let resolveTranslate!: (v: { results: Array<{ text: string; lang: string }> }) => void;
    relayPost.mockImplementation((path: string) => {
      if (path === "/admin/translate") {
        return new Promise((r) => { resolveTranslate = r; });
      }
      return Promise.resolve({});
    });

    const msgs = [{ id: 1, text: "hola", fromUser: { id: FAN }, media: [] }] as unknown as OFMessage[];
    let childRenders = 0;
    const Child = memo(function Child({ translations }: { translations: ThreadTranslations }) {
      childRenders++;
      return <div data-testid="tr">{translations.left.get("hola")?.text ?? "pending"}</div>;
    });
    function Harness({ tick }: { tick: number }) {
      const translations = useThreadTranslations(msgs, Number(ACCT), true, ACCT, FAN, "es", "en");
      return (
        <div data-tick={tick}>
          <Child translations={translations} />
        </div>
      );
    }

    const { rerender } = render(<Harness tick={0} />);
    expect(screen.getByTestId("tr").textContent).toBe("pending");
    const rendersBeforeTick = childRenders;

    rerender(<Harness tick={1} />);
    expect(childRenders).toBe(rendersBeforeTick);

    await act(async () => {
      resolveTranslate({ results: [{ text: "hello", lang: "es" }] });
      await Promise.resolve();
    });
    expect(screen.getByTestId("tr").textContent).toBe("hello");
    resetTranslationsForTests();
  });

  it("trailing GIF send does not consume a quote selected while the first send is pending", async () => {
    routeRelay("/giphy/proxy/gifs/trending", () => ({
      data: ["a", "b"].map((id) => ({
        type: "gif",
        id: `gif-${id}`,
        title: `Synthetic ${id}`,
        images: { original: { url: `https://gif.test/${id}.gif` } },
      })),
      pagination: { total_count: 2, offset: 0 },
    }));

    let resolveFirst!: (v: unknown) => void;
    const sentPayloads: Array<Record<string, unknown>> = [];
    relayPost.mockImplementation((path: string, body?: unknown) => {
      const payload = (body ?? {}) as Record<string, unknown>;
      if (path === `/api/of/v2/chats/${FAN}/messages`) {
        sentPayloads.push(payload);
        if (sentPayloads.length === 1) {
          return new Promise((r) => { resolveFirst = r; });
        }
        return Promise.resolve({
          id: 1000 + sentPayloads.length,
          text: "",
          giphyId: payload.giphyId,
          fromUser: { id: Number(ACCT), name: "Creator" },
          createdAt: new Date().toISOString(),
          media: [],
        });
      }
      return Promise.resolve({});
    });

    const qc = makeTestQueryClient();
    const user = userEvent.setup();
    renderWithProviders(
      <ChatSurface accountId={ACCT} fanId={FAN} chat={CHAT} insightsOpenAtStart={false} />,
      qc,
    );
    await screen.findByText("hello");

    const gifBtn = () => screen.getByRole("button", { name: /^GIF$/i });
    for (const title of ["Synthetic a", "Synthetic b"]) {
      await user.click(gifBtn());
      await user.click(await screen.findByRole("button", { name: title }));
    }

    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(sentPayloads).toHaveLength(1));

    await user.click(screen.getByRole("button", { name: "Reply" }));
    expect(screen.getByText(/Replying to: hello/)).toBeTruthy();

    await act(async () => {
      resolveFirst({
        id: 1001,
        text: "",
        giphyId: "gif-a",
        fromUser: { id: Number(ACCT), name: "Creator" },
        createdAt: new Date().toISOString(),
        media: [],
      });
      await Promise.resolve();
    });

    await waitFor(() => expect(sentPayloads).toHaveLength(2));
    expect(sentPayloads[1]?.reply_to_message_id).toBeUndefined();
    expect(screen.getByText(/Replying to: hello/)).toBeTruthy();
  });

  it("away translated send keeps the submit-time quote even if a different quote was selected before unmount", async () => {
    resetComposerHarness();
    routeRelayExact("/admin/accounts", () => ({ accounts: [{ id: ACCT, platform: "onlyfans" }] }));
    localStorage.setItem(fanLanguageKey(ACCT, FAN), "es");
    routeRelay(`/api/of/v2/chats/${FAN}/messages`, () => ({
      list: [
        { id: 102, text: "second msg", fromUser: { id: FAN, name: "Fan One" }, createdAt: "2026-12-10T10:01:00Z", media: [] },
        { id: 101, text: "first msg", fromUser: { id: FAN, name: "Fan One" }, createdAt: "2026-12-10T10:00:00Z", media: [] },
      ],
      hasMore: false,
    }));

    let resolveTranslate!: (v: { results: Array<{ text: string; lang: string }> }) => void;
    const sentPayloads: Array<Record<string, unknown>> = [];
    relayPost.mockImplementation((path: string, body?: unknown) => {
      if (path === "/admin/translate") {
        return new Promise((r) => { resolveTranslate = r; });
      }
      if (path === `/api/of/v2/chats/${FAN}/messages`) {
        sentPayloads.push((body ?? {}) as Record<string, unknown>);
        return Promise.resolve({
          id: 2001,
          text: "[es] hi",
          fromUser: { id: Number(ACCT), name: "Creator" },
          createdAt: new Date().toISOString(),
          media: [],
        });
      }
      return Promise.resolve({});
    });

    const qc = translationReadyClient();
    const user = userEvent.setup();
    const { unmount } = renderWithProviders(
      <ChatSurface accountId={ACCT} fanId={FAN} chat={CHAT} insightsOpenAtStart={false} />,
      qc,
    );
    await screen.findByText("second msg");

    const replyBtns = screen.getAllByRole("button", { name: "Reply" });
    await user.click(replyBtns[0]);
    expect(screen.getByText(/Replying to: first msg/)).toBeTruthy();

    const ta = screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts');
    await user.type(ta, "hi{Enter}");
    await waitFor(() => expect(resolveTranslate).toBeTypeOf("function"));

    await user.click(replyBtns[1]);
    expect(screen.getByText(/Replying to: second msg/)).toBeTruthy();

    unmount();

    await act(async () => {
      resolveTranslate({ results: [{ text: "[es] hi", lang: "en" }] });
      await Promise.resolve();
    });

    await waitFor(() => expect(sentPayloads).toHaveLength(1));
    expect(sentPayloads[0]?.reply_to_message_id).toBe(101);
  });
});
