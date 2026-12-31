import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, within } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";
import { useLayoutEffect } from "react";

import { nextUnread } from "@/lib/chatUnread";
import { type AccountMeta, type OFChatItem } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import { useInboxRealtime } from "@/hooks/useInboxRealtime";
import { emitEvent, observerStub, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { FanList, type FanListSelection } from "./FanList";
import { ORDER_HOLD_IDLE_MS } from "./fanListOrderHold";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("@/lib/perfLog");
vi.mock("@/lib/events", async () => (await import("./composerTestHarness")).mockEventsModule());
vi.mock("@/hooks/useDeferredMount", () => ({ useDeferredMount: () => true }));
vi.mock("@/hooks/useHeldFor", () => ({ useHeldFor: (active: boolean) => active }));
const rowRenders = vi.hoisted(() => new Map<string, number>());
vi.mock("@/lib/chatDrafts", async (orig) => {
  const real = await orig<typeof import("@/lib/chatDrafts")>();
  return {
    ...real,
    useChatDraftText: (...args: Parameters<typeof real.useChatDraftText>) => {
      const fan = String(args[1]);
      rowRenders.set(fan, (rowRenders.get(fan) ?? 0) + 1);
      return real.useChatDraftText(...args);
    },
  };
});
vi.mock("@/contexts/ScopeContext", () => ({
  useScope: () => ({
    scope: scopeKind === "all" ? { kind: "all" } : { kind: "model", accountId: scopeCreator },
    setScope: vi.fn(),
    accountId: scopeCreator,
    eventScope: "all",
  }),
}));
vi.mock("@/components/shell/useIsChatterOnly", () => ({ useIsChatterOnly: () => false }));
vi.mock("@/contexts/UserContext", async (orig) => {
  const value = { user: { username: "owner" }, logout: vi.fn() };
  return { ...(await orig<typeof import("@/contexts/UserContext")>()), useUser: () => value, useOptionalUser: () => value };
});
vi.mock("@/contexts/ChatterContext", async (orig) => {
  const value = { chatter: null, logout: vi.fn() };
  return { ...(await orig<typeof import("@/contexts/ChatterContext")>()), useChatter: () => value, useOptionalChatter: () => value };
});
vi.mock("@/contexts/EmployeeContext", async (orig) => {
  const value = { current: null, clear: vi.fn() };
  return { ...(await orig<typeof import("@/contexts/EmployeeContext")>()), useEmployee: () => ({ ...value, hydrated: false }) };
});

const ACCOUNT_ONE = "100000001";
const ACCOUNT_TWO = "100000002";
const CREATOR_ONE: AccountMeta = { id: ACCOUNT_ONE, nickname: "Creator One", color: "#e8618c", is_active: true, has_session: true, proxy_down: false };
const CREATOR_TWO: AccountMeta = { id: ACCOUNT_TWO, nickname: "Creator Two", color: "#6a8cf0", is_active: true, has_session: true, proxy_down: false };
const CREATOR_USER = { id: Number(ACCOUNT_ONE), name: "Creator One", username: "creatorone" };
const FANS = [
  { id: 200000001, name: "Alpha Fan", username: "alphafan" },
  { id: 200000002, name: "Beta Fan", username: "betafan" },
  { id: 200000003, name: "Gamma Fan", username: "gammafan" },
];
const OTHER_FAN = { id: 200000099, name: "Other Creator Fan", username: "othercreatorfan" };
const ago = (min: number) => new Date(Date.now() - min * 60_000).toISOString();
const MOUSE = { pointerType: "mouse", button: 0, clientX: 20, clientY: 100 };
const TOUCH = { pointerType: "touch", button: 0, clientX: 20, clientY: 100 };

let scopeKind: "model" | "all" = "all";
let scopeCreator = ACCOUNT_ONE;
let ACCOUNTS: AccountMeta[] = [CREATOR_ONE, CREATOR_TWO];

function chatFor(fan: { id: number; name: string; username: string }, minAgo: number, { unread = true, fromCreator = false } = {}): OFChatItem {
  return {
    withUser: { ...fan, avatar: null },
    lastMessage: {
      id: 800000000 + fan.id % 1000,
      text: `Msg ${fan.name}`,
      fromUser: fromCreator ? CREATOR_USER : fan,
      createdAt: ago(minAgo),
    },
    hasUnread: unread,
    unreadMessagesCount: unread ? 1 : 0,
  } as OFChatItem;
}

function serveMultiChats(byAccount: Record<string, OFChatItem[]>) {
  routeRelay("/admin/accounts", () => ({ accounts: ACCOUNTS, active_account_id: null }));
  routeRelay("/api/of/v2/chats?", (path, ctx) => {
    const params = new URLSearchParams(path.split("?")[1]);
    if ((params.get("offset") ?? "0") !== "0") return { list: [], hasMore: false };
    const list = byAccount[ctx?.accountId ?? ACCOUNT_ONE] ?? [];
    if (params.get("filter") === "unread") return { list: list.filter((c) => c.hasUnread), hasMore: false };
    return { list, hasMore: false };
  });
}

function InboxRealtime() {
  useInboxRealtime();
  return null;
}

function renderList(props: Partial<Parameters<typeof FanList>[0]> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onSelect = props.onSelect ?? vi.fn();
  const onPressEnd = props.onPressEnd ?? vi.fn();
  const view = renderWithProviders(
    <>
      <InboxRealtime />
      <FanList selected={null} onSelect={onSelect} onPressEnd={onPressEnd} {...props} />
    </>,
    qc,
  );
  return { ...view, qc, onSelect, onPressEnd };
}

const filterBar = () => screen.getByRole("group", { name: "Fan List filters" });
const rows = () => Array.from(document.querySelectorAll<HTMLButtonElement>("[data-chat-row]"));
const rowNames = () => rows().map((r) => r.getAttribute("data-fan-row"));
const rowOf = (name: string) => screen.findByRole("button", { name: new RegExp(name) });

function emitDm(accountId: string, fan: { id: number; name: string }, text: string, id = 900000100) {
  act(() => {
    emitEvent("api2_chat_message", {
      __account_id: accountId,
      api2_chat_message: { id, text, fromUser: { id: fan.id, name: fan.name }, createdAt: new Date().toISOString() },
    });
  });
}

beforeEach(() => {
  scopeKind = "all";
  scopeCreator = ACCOUNT_ONE;
  ACCOUNTS = [CREATOR_ONE, CREATOR_TWO];
  resetComposerHarness();
  vi.stubGlobal("IntersectionObserver", observerStub);
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  window.localStorage.removeItem("chatterly:chat-sort-mode");
});

describe("FanList order hold while mouse moves or presses", () => {
  it("(1) mouse moves over the rows, another Creator's DM lands on top, press at the same row opens aimed fan; after 500 ms idle the new row is on top", async () => {
    serveMultiChats({
      [ACCOUNT_ONE]: [chatFor(FANS[0], 60), chatFor(FANS[1], 61), chatFor(FANS[2], 62, { unread: false })],
      [ACCOUNT_TWO]: [],
    });
    const onSelect = vi.fn();
    renderList({ onSelect });
    await rowOf("Gamma Fan");
    expect(rowNames()).toEqual([`${ACCOUNT_ONE}:${FANS[0].id}`, `${ACCOUNT_ONE}:${FANS[1].id}`, `${ACCOUNT_ONE}:${FANS[2].id}`]);

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fireEvent.pointerMove(rows()[1], MOUSE);
    emitDm(ACCOUNT_TWO, OTHER_FAN, "Hi from another creator");
    act(() => { vi.advanceTimersByTime(10); });

    fireEvent.pointerDown(rows()[1], MOUSE);
    fireEvent.pointerUp(rows()[1], MOUSE);
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect((onSelect.mock.calls[0][0] as FanListSelection)).toMatchObject({ accountId: ACCOUNT_ONE, fanId: FANS[1].id });
    expect(rowNames()).toEqual([`${ACCOUNT_ONE}:${FANS[0].id}`, `${ACCOUNT_ONE}:${FANS[1].id}`, `${ACCOUNT_ONE}:${FANS[2].id}`]);

    act(() => { vi.advanceTimersByTime(490); });
    expect(rowNames()[0]).toBe(`${ACCOUNT_TWO}:${OTHER_FAN.id}`);
  });

  it("(2) mouse moves over the rows, a row above leaves the filter, press at the same row opens aimed fan; after 500 ms idle the dropped row leaves", async () => {
    scopeKind = "model";
    ACCOUNTS = [CREATOR_ONE];
    serveMultiChats({
      [ACCOUNT_ONE]: [
        chatFor(FANS[0], 60, { unread: false }),
        chatFor(FANS[1], 61, { unread: false }),
        chatFor(FANS[2], 62, { unread: false }),
      ],
    });
    const onSelect = vi.fn();
    renderList({ onSelect });
    await rowOf("Gamma Fan");
    fireEvent.click(screen.getByRole("button", { name: /^Owe reply/ }));
    await rowOf("Gamma Fan");
    expect(rowNames()).toEqual([`${ACCOUNT_ONE}:${FANS[0].id}`, `${ACCOUNT_ONE}:${FANS[1].id}`, `${ACCOUNT_ONE}:${FANS[2].id}`]);

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fireEvent.pointerMove(rows()[1], MOUSE);
    act(() => {
      emitEvent("api2_chat_message", {
        __account_id: ACCOUNT_ONE,
        __fan_id: FANS[0].id,
        api2_chat_message: { id: 900000200, text: "Answered", fromUser: { id: CREATOR_USER.id }, createdAt: new Date().toISOString() },
      });
    });
    act(() => { vi.advanceTimersByTime(10); });

    fireEvent.pointerDown(rows()[1], MOUSE);
    fireEvent.pointerUp(rows()[1], MOUSE);
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect((onSelect.mock.calls[0][0] as FanListSelection)).toMatchObject({ accountId: ACCOUNT_ONE, fanId: FANS[1].id });
    expect(rowNames()).toEqual([`${ACCOUNT_ONE}:${FANS[0].id}`, `${ACCOUNT_ONE}:${FANS[1].id}`, `${ACCOUNT_ONE}:${FANS[2].id}`]);

    act(() => { vi.advanceTimersByTime(490); });
    expect(rowNames()).toEqual([`${ACCOUNT_ONE}:${FANS[1].id}`, `${ACCOUNT_ONE}:${FANS[2].id}`]);
  });

  it("(3) filter change during a hold shows the new list at once", async () => {
    serveMultiChats({
      [ACCOUNT_ONE]: [chatFor(FANS[0], 60, { unread: true }), chatFor(FANS[1], 61, { unread: false }), chatFor(FANS[2], 62, { unread: false })],
      [ACCOUNT_TWO]: [],
    });
    renderList();
    await rowOf("Gamma Fan");

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fireEvent.pointerMove(rows()[0], MOUSE);
    emitDm(ACCOUNT_TWO, OTHER_FAN, "Held arrival");
    act(() => { vi.advanceTimersByTime(10); });
    expect(rowNames()).toEqual([`${ACCOUNT_ONE}:${FANS[0].id}`, `${ACCOUNT_ONE}:${FANS[1].id}`, `${ACCOUNT_ONE}:${FANS[2].id}`]);

    fireEvent.click(within(filterBar()).getByRole("button", { name: /^Unread/ }));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      vi.advanceTimersByTime(0);
    });
    expect(rowNames()).toEqual([`${ACCOUNT_ONE}:${FANS[0].id}`]);
  });

  it("(4) keyboard next follows the shown order during a hold", async () => {
    serveMultiChats({
      [ACCOUNT_ONE]: [chatFor(FANS[0], 60, { unread: true }), chatFor(FANS[1], 61, { unread: true }), chatFor(FANS[2], 62, { unread: false })],
      [ACCOUNT_TWO]: [],
    });
    const sortedRowsRef = { current: [] as readonly OFChatItem[] };
    renderList({ sortedRowsRef });
    await rowOf("Gamma Fan");

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fireEvent.pointerMove(rows()[1], MOUSE);
    emitDm(ACCOUNT_TWO, OTHER_FAN, "New unread on top");
    act(() => { vi.advanceTimersByTime(10); });

    const nextWhileHeld = nextUnread(sortedRowsRef.current, { accountId: ACCOUNT_ONE, fanId: FANS[0].id });
    expect(nextWhileHeld).toMatchObject({ accountId: ACCOUNT_ONE, fanId: FANS[1].id });

    act(() => { vi.advanceTimersByTime(490); });
    const nextAfterRelease = nextUnread(sortedRowsRef.current, { accountId: ACCOUNT_ONE, fanId: FANS[0].id });
    expect(nextAfterRelease).toMatchObject({ accountId: ACCOUNT_TWO, fanId: OTHER_FAN.id });
  });

  it("(5) no hold for touch", async () => {
    serveMultiChats({
      [ACCOUNT_ONE]: [chatFor(FANS[0], 60), chatFor(FANS[1], 61)],
      [ACCOUNT_TWO]: [],
    });
    renderList();
    await rowOf("Beta Fan");

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fireEvent.pointerMove(rows()[1], TOUCH);
    fireEvent.pointerDown(rows()[1], TOUCH);
    emitDm(ACCOUNT_TWO, OTHER_FAN, "Touch does not hold");
    act(() => { vi.advanceTimersByTime(10); });

    expect(rowNames()[0]).toBe(`${ACCOUNT_TWO}:${OTHER_FAN.id}`);
  });

  it("keeps row content live while holding row order, and releases at once on pointer leave", async () => {
    serveMultiChats({
      [ACCOUNT_ONE]: [chatFor(FANS[0], 60), chatFor(FANS[1], 61), chatFor(FANS[2], 62, { unread: false })],
      [ACCOUNT_TWO]: [],
    });
    renderList();
    await rowOf("Gamma Fan");

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const scroller = rows()[0].parentElement!;
    fireEvent.pointerMove(rows()[0], MOUSE);
    emitDm(ACCOUNT_ONE, FANS[2], "Fresh live preview", 900000300);
    act(() => { vi.advanceTimersByTime(10); });

    expect(rowNames()).toEqual([`${ACCOUNT_ONE}:${FANS[0].id}`, `${ACCOUNT_ONE}:${FANS[1].id}`, `${ACCOUNT_ONE}:${FANS[2].id}`]);
    expect(within(rows()[2]).getByText("Fresh live preview")).toBeInTheDocument();
    expect(within(rows()[2]).getByRole("img", { name: "Unread (1)" })).toBeInTheDocument();

    fireEvent.pointerLeave(scroller, MOUSE);
    expect(rowNames()).toEqual([`${ACCOUNT_ONE}:${FANS[2].id}`, `${ACCOUNT_ONE}:${FANS[0].id}`, `${ACCOUNT_ONE}:${FANS[1].id}`]);
  });

  it("holds while a mouse press is in progress even without prior movement, and releases on press end", async () => {
    serveMultiChats({
      [ACCOUNT_ONE]: [chatFor(FANS[0], 60), chatFor(FANS[1], 61)],
      [ACCOUNT_TWO]: [],
    });
    const onPressEnd = vi.fn();
    renderList({ onPressEnd });
    await rowOf("Beta Fan");

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fireEvent.pointerDown(rows()[1], MOUSE);
    emitDm(ACCOUNT_TWO, OTHER_FAN, "Arrived mid-press", 900000400);
    act(() => { vi.advanceTimersByTime(600); });
    expect(rowNames()).toEqual([`${ACCOUNT_ONE}:${FANS[0].id}`, `${ACCOUNT_ONE}:${FANS[1].id}`]);

    fireEvent.pointerUp(rows()[1], MOUSE);
    expect(onPressEnd).toHaveBeenCalledWith(true);
    act(() => { vi.advanceTimersByTime(0); });
    expect(rowNames()[0]).toBe(`${ACCOUNT_TWO}:${OTHER_FAN.id}`);
  });

  async function pressStill(props: Parameters<typeof renderList>[0] = {}) {
    serveMultiChats({
      [ACCOUNT_ONE]: [chatFor(FANS[0], 60), chatFor(FANS[1], 61)],
      [ACCOUNT_TWO]: [],
    });
    const view = renderList(props);
    await rowOf("Beta Fan");
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fireEvent.pointerDown(rows()[1], MOUSE);
    emitDm(ACCOUNT_TWO, OTHER_FAN, "Arrived mid-press", 900000400);
    act(() => { vi.advanceTimersByTime(600); });
    expect(rowNames()).toEqual(heldOrder);
    return view;
  }
  const heldOrder = [`${ACCOUNT_ONE}:${FANS[0].id}`, `${ACCOUNT_ONE}:${FANS[1].id}`];
  const liveOrder = [`${ACCOUNT_TWO}:${OTHER_FAN.id}`, ...heldOrder];

  it("a still press holds the order through its click, and releases right after", async () => {
    const orderAtClick: (string | null)[][] = [];
    const onSelect = vi.fn(() => { orderAtClick.push(rowNames()); });
    await pressStill({ onSelect, onPressEnd: undefined });

    fireEvent.pointerUp(rows()[1], MOUSE);
    expect(rowNames()).toEqual(heldOrder);
    fireEvent.click(rows()[1], { detail: 1 });
    expect(onSelect).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ accountId: ACCOUNT_ONE, fanId: FANS[1].id }));
    expect(orderAtClick).toEqual([heldOrder]);

    act(() => { vi.advanceTimersByTime(0); });
    expect(rowNames()).toEqual(liveOrder);
  });

  it("a new press before the release lands keeps the hold", async () => {
    await pressStill();
    fireEvent.pointerUp(rows()[1], MOUSE);
    fireEvent.pointerDown(rows()[1], MOUSE);
    act(() => { vi.advanceTimersByTime(600); });
    expect(rowNames()).toEqual(heldOrder);
  });

  it("a row press between the release commit and its passive effects still ends on pointerup", async () => {
    let onCommit = () => {};
    const CommitProbe = () => {
      useLayoutEffect(() => onCommit());
      return null;
    };
    await pressStill({ actions: () => <CommitProbe /> });
    fireEvent.pointerUp(rows()[1], MOUSE);
    let pressedOn: (string | null)[] = [];
    onCommit = () => {
      onCommit = () => {};
      pressedOn = rowNames();
      rows()[1].dispatchEvent(new PointerEvent("pointerdown", { ...MOUSE, bubbles: true, buttons: 1 }));
    };
    act(() => { vi.advanceTimersByTime(0); });
    expect(pressedOn).toEqual(liveOrder);
    emitDm(ACCOUNT_ONE, FANS[1], "Arrived in the second press", 900000401);
    act(() => { vi.advanceTimersByTime(600); });
    expect(rowNames()).toEqual(liveOrder);

    fireEvent.pointerUp(rows()[1], MOUSE);
    act(() => { vi.advanceTimersByTime(0); });
    expect(rowNames()).toEqual([heldOrder[1], liveOrder[0], heldOrder[0]]);
  });

  it.each(["pointercancel", "blur"])("%s releases a still press at once", async (type) => {
    await pressStill();
    act(() => { window.dispatchEvent(new Event(type)); });
    expect(rowNames()).toEqual(liveOrder);
  });

  it("a mouse move with no button down ends a press whose pointerup was lost", async () => {
    await pressStill();
    fireEvent.pointerMove(rows()[1], { ...MOUSE, buttons: 1 });
    act(() => { vi.advanceTimersByTime(500); });
    expect(rowNames()).toEqual(heldOrder);

    fireEvent.pointerMove(rows()[1], { ...MOUSE, buttons: 0 });
    expect(rowNames()).toEqual(heldOrder);
    act(() => { vi.advanceTimersByTime(500); });
    expect(rowNames()).toEqual(liveOrder);
  });

  it("appends older rows from load more at the end at once while held, and holds them steady afterwards", async () => {
    scopeKind = "model";
    ACCOUNTS = [CREATOR_ONE];
    const pagedFan = { id: 200000050, name: "Older Fan", username: "olderfan" };
    const pagedFan2 = { id: 200000051, name: "Oldest Fan", username: "oldestfan" };
    routeRelay("/admin/accounts", () => ({ accounts: ACCOUNTS, active_account_id: null }));
    routeRelay("/api/of/v2/chats?", (path) => {
      const offset = Number(new URLSearchParams(path.split("?")[1]).get("offset") ?? "0");
      if (offset === 0) return { list: [chatFor(FANS[0], 60), chatFor(FANS[1], 61)], hasMore: true };
      if (offset === 25) return { list: [chatFor(pagedFan, 120, { unread: false }), chatFor(pagedFan2, 130, { unread: false })], hasMore: false };
      return { list: [], hasMore: false };
    });
    renderList();
    await rowOf("Beta Fan");

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const scroller = rows()[0].parentElement!;
    fireEvent.pointerMove(rows()[0], MOUSE);
    fireEvent.wheel(scroller, { deltaY: 80 });
    const [ioCb] = observerStub.mock.calls.at(-1) as unknown as [IntersectionObserverCallback];
    await act(async () => {
      ioCb([{ isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver);
      await Promise.resolve();
      await Promise.resolve();
      vi.advanceTimersByTime(0);
      await Promise.resolve();
      vi.advanceTimersByTime(0);
    });
    expect(rowNames()).toEqual([
      `${ACCOUNT_ONE}:${FANS[0].id}`, `${ACCOUNT_ONE}:${FANS[1].id}`,
      `${ACCOUNT_ONE}:${pagedFan.id}`, `${ACCOUNT_ONE}:${pagedFan2.id}`,
    ]);

    emitDm(ACCOUNT_ONE, pagedFan, "Appended fan pings", 900000500);
    act(() => { vi.advanceTimersByTime(10); });
    expect(rowNames()).toEqual([
      `${ACCOUNT_ONE}:${FANS[0].id}`, `${ACCOUNT_ONE}:${FANS[1].id}`,
      `${ACCOUNT_ONE}:${pagedFan.id}`, `${ACCOUNT_ONE}:${pagedFan2.id}`,
    ]);
    act(() => { vi.advanceTimersByTime(490); });
    expect(rowNames()[0]).toBe(`${ACCOUNT_ONE}:${pagedFan.id}`);
  });

  it("holds through a spend re-sort and releases after 500 ms idle", async () => {
    scopeKind = "model";
    ACCOUNTS = [CREATOR_ONE];
    localStorage.setItem("chatterly:chat-sort-mode", "spend");
    let resolveSpend!: (body: unknown) => void;
    routeRelay(`/admin/fans/${ACCOUNT_ONE}/spend-batch`, () => new Promise((r) => { resolveSpend = r; }));
    serveMultiChats({
      [ACCOUNT_ONE]: [chatFor(FANS[0], 60), chatFor(FANS[1], 61), chatFor(FANS[2], 62)],
    });
    renderList();
    await rowOf("Gamma Fan");
    await vi.waitFor(() => expect(resolveSpend).toBeDefined());
    expect(rowNames()).toEqual([`${ACCOUNT_ONE}:${FANS[0].id}`, `${ACCOUNT_ONE}:${FANS[1].id}`, `${ACCOUNT_ONE}:${FANS[2].id}`]);

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fireEvent.pointerMove(rows()[1], MOUSE);
    await act(async () => {
      resolveSpend({
        spend: {
          [FANS[2].id]: { spend_cents: 50_000, last_purchase_at: null, subscription_status: "active", expired_at: null },
        },
      });
      await Promise.resolve();
      await Promise.resolve();
      vi.advanceTimersByTime(0);
    });
    expect(rowNames()).toEqual([`${ACCOUNT_ONE}:${FANS[0].id}`, `${ACCOUNT_ONE}:${FANS[1].id}`, `${ACCOUNT_ONE}:${FANS[2].id}`]);

    act(() => { vi.advanceTimersByTime(500); });
    expect(rowNames()).toEqual([`${ACCOUNT_ONE}:${FANS[2].id}`, `${ACCOUNT_ONE}:${FANS[0].id}`, `${ACCOUNT_ONE}:${FANS[1].id}`]);
  });

  it("re-renders FanList only when hold starts or ends, zero per pointermove, and clears timers on unmount", async () => {
    serveMultiChats({
      [ACCOUNT_ONE]: [chatFor(FANS[0], 60), chatFor(FANS[1], 61), chatFor(FANS[2], 62)],
      [ACCOUNT_TWO]: [],
    });
    let listRenders = 0;
    const { unmount } = renderList({ actions: () => { listRenders += 1; return null; } });
    await rowOf("Gamma Fan");
    await act(async () => { await new Promise((r) => setTimeout(r, 30)); });
    rowRenders.clear();
    listRenders = 0;

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fireEvent.pointerMove(rows()[1], { ...MOUSE, clientY: 100 });
    expect(listRenders).toBe(1);
    expect(rowRenders.size).toBe(0);

    for (let i = 1; i < 20; i++) {
      fireEvent.pointerMove(rows()[1], { ...MOUSE, clientY: 100 + i });
    }
    expect(listRenders).toBe(1);
    expect(rowRenders.size).toBe(0);

    act(() => { vi.advanceTimersByTime(500); });
    expect(listRenders).toBe(2);
    expect(rowRenders.size).toBe(0);

    const setSpy = vi.spyOn(window, "setTimeout");
    fireEvent.pointerMove(rows()[1], { ...MOUSE, clientY: 120 });
    const holdTimers = setSpy.mock.results.filter((_, i) => setSpy.mock.calls[i][1] === ORDER_HOLD_IDLE_MS).map((r) => r.value);
    expect(holdTimers).toHaveLength(1);
    const clearSpy = vi.spyOn(window, "clearTimeout");
    unmount();
    expect(clearSpy.mock.calls.some(([id]) => id === holdTimers[0])).toBe(true);
    clearSpy.mockRestore();
    setSpy.mockRestore();
  });
});
