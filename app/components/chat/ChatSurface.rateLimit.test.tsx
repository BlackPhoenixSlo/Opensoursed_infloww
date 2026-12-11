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
import { act, cleanup, screen } from "@testing-library/react";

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

import { observerStub, relayGet, relayPost, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { RelayError, type OFChatItem, type OFMessage } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import { createAppQueryClient } from "@/components/providers";
import { prefetchChatMessages } from "@/hooks/useChatMessages";
import { ChatSurface } from "./ChatSurface";

const ACCT = "100000003";
const FAN = 200000003;
const CHAT = {
  withUser: { id: FAN, name: "Fixture Fan Three", username: "fixturefanthree", avatar: null },
  hasUnread: false, unreadMessagesCount: 0, isOnline: false, canSendMessage: true, canNotSendReason: null,
} as unknown as OFChatItem;
const HEAD = `/api/of/v2/chats/${FAN}/messages?`;
const BUSY = "OnlyFans is busy. Try again shortly.";
const busy = () => new RelayError(502, { detail: { upstream_status: 429, upstream_body: "busy" } });
const OF_429 = '{"error": {"code": 429, "message": "Too many requests."}}';
const relay429 = () => new RelayError(502, { detail: { upstream_status: 429, upstream_body: OF_429 } }, `upstream 429: ${OF_429}`);
const HEAD_ROW = { message_id: 7_000_004, direction: "in", sender_name: null, body: "hey", media_count: 0, price_cents: 0,
  is_tip: false, is_paid: false, created_at: "2026-12-10 12:00:00" };
const line = (id: number, text: string) =>
  ({ id, text, fromUser: { id: FAN }, createdAt: "2026-12-11T10:00:00.000Z", media: [] }) as unknown as OFMessage;

const headReads = () => relayGet.mock.calls.filter(([p]) => String(p).startsWith(HEAD) && !String(p).includes("before_id"));
const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const busyShown = () => screen.queryAllByText(BUSY).length > 0;
const namedOnPane = () => [...document.querySelectorAll(".text-err")].some((e) => (e.textContent ?? "").includes(BUSY));
const skeleton = () => document.querySelector('[aria-label="Loading messages"]');

function open(client = createAppQueryClient(), fan = FAN) {
  const chat = { ...CHAT, withUser: { ...CHAT.withUser, id: fan } } as unknown as OFChatItem;
  return renderWithProviders(<ChatSurface accountId={ACCT} fanId={fan} chat={chat} insightsOpenAtStart={false} />, client);
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });
  resetComposerHarness();
  vi.stubGlobal("IntersectionObserver", observerStub);
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: false, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn(),
    addListener: vi.fn(), removeListener: vi.fn(), onchange: null, dispatchEvent: vi.fn(),
  }));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("ChatSurface thread head under an OF 429", () => {
  it("names the rate limit while one retry waits, then stops at two head reads", async () => {
    routeRelay(HEAD, () => Promise.reject(busy()));
    open();
    await advance(200);
    expect(headReads()).toHaveLength(1);
    expect(busyShown()).toBe(true);
    expect(skeleton()).toBeNull();
    await advance(4_000);
    expect(headReads()).toHaveLength(1);
    expect(busyShown()).toBe(true);
    await advance(1_200);
    expect(headReads()).toHaveLength(2);
    await advance(10_000);
    expect(headReads()).toHaveLength(2);
    expect(busyShown()).toBe(true);
  });

  it("brings the thread back by itself when the retry lands", async () => {
    let n = 0;
    routeRelay(HEAD, () => (++n === 1 ? Promise.reject(busy()) : { list: [line(9, "back after the burst")], hasMore: false }));
    open();
    await advance(200);
    expect(busyShown()).toBe(true);
    await advance(5_200);
    expect(headReads()).toHaveLength(2);
    expect(screen.queryAllByText("back after the burst").length).toBeGreaterThan(0);
    expect(busyShown()).toBe(false);
  });

  const laneOf = (ctx: unknown) => (ctx as { priority?: string } | undefined)?.priority ?? "user";
  const later = <T,>(ms: number, settle: () => T) => new Promise<T>((resolve, reject) => setTimeout(() => {
    try { resolve(settle()); } catch (e) { reject(e); }
  }, ms));

  it("no refresh spinner while the busy notice shows: retry wait, slow retry, after it", async () => {
    const fan = 200000008;
    const head = `/api/of/v2/chats/${fan}/messages?`;
    let n = 0;
    routeRelay(head, () => (++n === 1 ? Promise.reject(busy()) : later(2_900, () => { throw busy(); })));
    open(createAppQueryClient(), fan);
    const spinning = () => document.querySelector('[data-mp-pane="thread"] button[aria-label="Refresh"] .animate-spin');
    for (const step of [200, 6_000, 4_000]) {
      await advance(step);
      expect(busyShown()).toBe(true);
      expect(spinning()).toBeNull();
    }
    expect(n).toBe(2);
  });

  it("an open behind a slow but healthy hover read joins it: one head read, the thread paints", async () => {
    const lanes: unknown[] = [];
    routeRelay(HEAD, (_p, ctx) => {
      lanes.push(laneOf(ctx));
      return later(2_500, () => ({ list: [line(9, "slow hover answer")], hasMore: false }));
    });
    const client = createAppQueryClient();
    void prefetchChatMessages(client, ACCT, FAN, { yieldOnOpen: false });
    await advance(120);
    open(client);
    await advance(1_500);
    expect(skeleton()).not.toBeNull();
    await advance(1_500);
    expect(screen.queryAllByText("slow hover answer").length).toBeGreaterThan(0);
    await advance(10_000);
    expect(lanes).toEqual(["background"]);
  });

  it("an open behind a hover read that comes back 429 names it, then stops at two head reads", async () => {
    const fan = 200000007;
    const lanes: unknown[] = [];
    routeRelay(`/api/of/v2/chats/${fan}/messages?`, (_p, ctx) => {
      lanes.push(laneOf(ctx));
      return later(2_000, () => { throw busy(); });
    });
    const client = createAppQueryClient();
    void prefetchChatMessages(client, ACCT, fan, { yieldOnOpen: false });
    await advance(120);
    open(client, fan);
    await advance(2_100);
    expect(busyShown()).toBe(true);
    expect(skeleton()).toBeNull();
    expect(lanes).toEqual(["background"]);
    await advance(15_000);
    expect(lanes).toEqual(["background", "user"]);
    expect(busyShown()).toBe(true);
  });

  it("names the rate limit over the saved chat-list head row, before and after the one retry", async () => {
    const fan = 200000004;
    const head = `/api/of/v2/chats/${fan}/messages?`;
    routeRelay(`/admin/messages/${ACCT}/${fan}?`, () => ({ messages: [HEAD_ROW], limit: 1, next_before_id: null, partial: true }));
    routeRelay(head, () => Promise.reject(relay429()));
    const chat = { ...CHAT, withUser: { ...CHAT.withUser, id: fan }, lastMessage: { id: HEAD_ROW.message_id, text: "hey", fromUser: { id: fan } } } as unknown as OFChatItem;
    renderWithProviders(<ChatSurface accountId={ACCT} fanId={fan} chat={chat} insightsOpenAtStart={false} />, createAppQueryClient());
    const reads = () => relayGet.mock.calls.filter(([p]) => String(p).startsWith(head)).length;
    await advance(300);
    expect(document.querySelector(`[data-preview-msg-id="${HEAD_ROW.message_id}"]`)).not.toBeNull();
    expect(namedOnPane()).toBe(true);
    expect(skeleton()).toBeNull();
    await advance(5_500);
    expect(reads()).toBe(2);
    await advance(2_500);
    expect(namedOnPane()).toBe(true);
    expect(reads()).toBe(2);
  });

  it("never marks the chat read off saved rows: marks once a live head read lands", async () => {
    const fan = 200000005;
    const head = `/api/of/v2/chats/${fan}/messages?`;
    const marks = () => relayPost.mock.calls.map(([p]) => p)
      .filter((p) => p === `/admin/messages/${ACCT}/${fan}/mark-read` || p === `/api/of/v2/chats/${fan}/mark-as-read`);
    let n = 0;
    routeRelay(head, () => (++n === 1 ? Promise.reject(relay429()) : { list: [line(9, "live")], hasMore: false }));
    const unread = { ...CHAT, withUser: { ...CHAT.withUser, id: fan }, hasUnread: true, unreadMessagesCount: 1 } as unknown as OFChatItem;
    renderWithProviders(<ChatSurface accountId={ACCT} fanId={fan} chat={unread} insightsOpenAtStart={false} />, createAppQueryClient());
    await advance(4_000);
    expect(busyShown()).toBe(true);
    expect(marks()).toEqual([]);
    await advance(1_500);
    expect(screen.queryAllByText("live").length).toBeGreaterThan(0);
    expect(marks()).toContain(`/admin/messages/${ACCT}/${fan}/mark-read`);
  });

  it("a live head read whose rows match the saved ids is a live thread: a later 429 shows no busy notice", async () => {
    const fan = 200000006;
    const head = `/api/of/v2/chats/${fan}/messages?`;
    routeRelay(`/admin/messages/${ACCT}/${fan}?`, () => ({ messages: [HEAD_ROW], limit: 1, next_before_id: null, partial: true }));
    let n = 0;
    routeRelay(head, () => (++n === 1 ? { list: [line(HEAD_ROW.message_id, "hey")], hasMore: false } : Promise.reject(relay429())));
    const chat = { ...CHAT, withUser: { ...CHAT.withUser, id: fan }, lastMessage: { id: HEAD_ROW.message_id, text: "hey", fromUser: { id: fan } } } as unknown as OFChatItem;
    renderWithProviders(<ChatSurface accountId={ACCT} fanId={fan} chat={chat} insightsOpenAtStart={false} />, createAppQueryClient());
    await advance(300);
    expect(n).toBe(1);
    await advance(31_000);
    expect(n).toBeGreaterThanOrEqual(2);
    expect(busyShown()).toBe(false);
  });

  it("keeps a cached thread on screen instead of the error", async () => {
    routeRelay(HEAD, () => Promise.reject(busy()));
    const client = createAppQueryClient();
    client.setQueryData(["messages", ACCT, FAN], [line(7, "cached line")], { updatedAt: 1 });
    open(client);
    await advance(6_000);
    expect(headReads().length).toBeGreaterThanOrEqual(1);
    expect(screen.queryAllByText("cached line").length).toBeGreaterThan(0);
    expect(busyShown()).toBe(false);
  });
});
