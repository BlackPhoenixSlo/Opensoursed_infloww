import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React, { Profiler, memo, type ComponentType, type ProfilerOnRenderCallback } from "react";

const counts = vi.hoisted(() => ({
  renders: new Map<string, number>(),
  commits: new Map<string, number>(),
  reset() {
    this.renders.clear();
    this.commits.clear();
  },
  get(id: string) {
    return this.renders.get(id) ?? 0;
  },
  bump(id: string) {
    this.renders.set(id, (this.renders.get(id) ?? 0) + 1);
  },
  commit(id: string) {
    this.commits.set(id, (this.commits.get(id) ?? 0) + 1);
  },
}));

const onProfile: ProfilerOnRenderCallback = (id) => counts.commit(id);

function profileComp<P extends object>(id: string, Comp: ComponentType<P>): ComponentType<P> {
  const anyComp = Comp as unknown as {
    $$typeof?: symbol;
    type?: ComponentType<P>;
    compare?: ((a: P, b: P) => boolean) | null;
  };
  if (anyComp.$$typeof === Symbol.for("react.memo") && typeof anyComp.type === "function") {
    const Inner = anyComp.type as (props: P) => React.ReactNode;
    const Counted = (props: P) => {
      counts.bump(id);
      return Inner(props);
    };
    const Profiled = (props: P) => (
      <Profiler id={id} onRender={onProfile}>
        <Counted {...props} />
      </Profiler>
    );
    return memo(Profiled, anyComp.compare ?? undefined) as unknown as ComponentType<P>;
  }
  const Fn = Comp as (props: P) => React.ReactNode;
  const Counted = (props: P) => {
    counts.bump(id);
    return Fn(props);
  };
  return function Profiled(props: P) {
    return (
      <Profiler id={id} onRender={onProfile}>
        <Counted {...props} />
      </Profiler>
    );
  };
}

vi.mock("@/hooks/useCan", async (orig) => {
  const actual = await orig<typeof import("@/hooks/useCan")>();
  const { can } = await import("@/lib/platform");
  const { capabilityPresentation } = await import("@/lib/capabilityPresentation");
  return {
    ...actual,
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
  eventBus: { isConnected: () => true, isPaused: () => false, onStateChange: () => () => {}, on: () => () => {} },
}));
vi.mock("@/components/shell/useGrantedPages", () => ({ useActionAllowed: () => true }));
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
vi.mock("./PinnedPanel", async (orig) => {
  const actual = await orig<typeof import("./PinnedPanel")>();
  return {
    ...actual,
    PinnedBar: profileComp("PinnedBar", actual.PinnedBar),
    PinnedPopover: profileComp("PinnedPopover", actual.PinnedPopover),
  };
});
vi.mock("./ChatHeader", async (orig) => {
  const actual = await orig<typeof import("./ChatHeader")>();
  return { ...actual, ChatHeader: profileComp("ChatHeader", actual.ChatHeader) };
});
vi.mock("./MessageList", async (orig) => {
  const actual = await orig<typeof import("./MessageList")>();
  return { ...actual, MessageList: profileComp("MessageList", actual.MessageList) };
});
vi.mock("./FanDrawer", async () => {
  const FanDrawer = memo(function StubFanDrawer() {
    counts.bump("FanDrawer");
    return <aside data-testid="stub-fan-drawer" />;
  });
  return { FanDrawer };
});

import type { OFChatItem, OFMessage } from "@/lib/relay";
import { patchQueryData } from "@/lib/cacheWrite";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { fanDrawerMod } from "./chatChunks";
import { ChatSurface } from "./ChatSurface";
import { observerStub, resetComposerHarness, routeRelay, routeRelayExact } from "./composerTestHarness";

const ACCT = "100000001";
const FAN = 200000001;
const CHAT = {
  __accountId: ACCT,
  withUser: { id: FAN, name: "Fan One", username: "fanone", avatar: null },
  hasUnread: false,
  unreadMessagesCount: 0,
  isOnline: false,
  canSendMessage: true,
  canNotSendReason: null,
  countPinnedMessages: 1,
} as unknown as OFChatItem;

const INITIAL_MESSAGES: OFMessage[] = [
  { id: 101, text: "pinned note", fromUser: { id: FAN, name: "Fan One" }, createdAt: "2026-12-10T10:00:00Z", media: [], isPinned: true },
  { id: 102, text: "latest hello", fromUser: { id: FAN, name: "Fan One" }, createdAt: "2026-12-10T10:05:00Z", media: [], isPinned: false },
] as unknown as OFMessage[];

beforeAll(async () => {
  await fanDrawerMod.preload();
});

beforeEach(() => {
  resetComposerHarness();
  counts.reset();
  routeRelayExact("/admin/accounts", () => ({ accounts: [{ id: ACCT, platform: "onlyfans" }] }));
  routeRelay(`/api/of/v2/chats/${FAN}/messages`, () => ({ list: [...INITIAL_MESSAGES].reverse(), hasMore: false }));
  routeRelay("/admin/messages/", () => ({ messages: [], by_msg_id: {} }));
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
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("NRB3 guard: ChatSurface sibling render isolation", () => {
  it("quote-reply and Find toggle render PinnedBar, PinnedPopover, MessageList, ChatHeader, and FanDrawer 0 times", async () => {
    const qc = makeTestQueryClient();
    qc.setQueryData(["messages", ACCT, FAN], INITIAL_MESSAGES, { updatedAt: Date.now() });
    const user = userEvent.setup();
    renderWithProviders(
      <ChatSurface accountId={ACCT} fanId={FAN} chat={CHAT} insightsOpenAtStart />,
      qc,
    );
    await screen.findByText("latest hello");
    await screen.findByTestId("stub-fan-drawer");
    await act(async () => { await new Promise((r) => setTimeout(r, 80)); });

    counts.reset();
    const replyBtns = screen.getAllByRole("button", { name: "Reply" });
    await user.click(replyBtns[replyBtns.length - 1]);
    expect(screen.getByText(/Replying to: latest hello/)).toBeTruthy();
    expect(counts.get("PinnedBar")).toBe(0);
    expect(counts.get("PinnedPopover")).toBe(0);
    expect(counts.get("MessageList")).toBe(0);
    expect(counts.get("ChatHeader")).toBe(0);
    expect(counts.get("FanDrawer")).toBe(0);

    counts.reset();
    await user.click(screen.getByRole("button", { name: "Cancel reply" }));
    expect(counts.get("PinnedBar")).toBe(0);
    expect(counts.get("PinnedPopover")).toBe(0);
    expect(counts.get("MessageList")).toBe(0);
    expect(counts.get("ChatHeader")).toBe(0);
    expect(counts.get("FanDrawer")).toBe(0);

    counts.reset();
    await user.click(screen.getByRole("button", { name: "Find" }));
    expect(counts.get("PinnedBar")).toBe(0);
    expect(counts.get("PinnedPopover")).toBe(0);
    expect(counts.get("MessageList")).toBe(0);
    expect(counts.get("FanDrawer")).toBe(0);
  });

  it("incoming unpinned SSE message keeps PinnedBar, PinnedPopover, ChatHeader, and FanDrawer at 0 renders", async () => {
    const qc = makeTestQueryClient();
    qc.setQueryData(["messages", ACCT, FAN], INITIAL_MESSAGES, { updatedAt: Date.now() });
    renderWithProviders(
      <ChatSurface accountId={ACCT} fanId={FAN} chat={CHAT} insightsOpenAtStart />,
      qc,
    );
    await screen.findByText("latest hello");
    await screen.findByTestId("stub-fan-drawer");
    await act(async () => { await new Promise((r) => setTimeout(r, 80)); });

    counts.reset();
    act(() => {
      patchQueryData<OFMessage[]>(qc, ["messages", ACCT, FAN], (prev) => [
        ...(prev ?? INITIAL_MESSAGES),
        { id: 103, text: "incoming dm", fromUser: { id: FAN, name: "Fan One" }, createdAt: "2026-12-10T10:10:00Z", media: [], isPinned: false } as unknown as OFMessage,
      ]);
    });
    await screen.findByText("incoming dm");
    await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

    expect(counts.get("PinnedBar")).toBe(0);
    expect(counts.get("PinnedPopover")).toBe(0);
    expect(counts.get("ChatHeader")).toBe(0);
    expect(counts.get("FanDrawer")).toBe(0);
    expect(counts.get("MessageList")).toBe(1);
  });
});
