import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import type { CellMap } from "@/lib/cellInbox";
import type { OFChatItem } from "@/lib/relay";
import { APPLY_WINDOW_MS } from "@/lib/eventBusReducer";
import { fakeRelay, moneyToast } from "@/test-support/fakeRelay";

const MAP: CellMap = {
  actor: "admin:1", grant_gen: 1, placement_gen: 2, cells: ["s01", "s02"], control: "c0",
  accounts: [
    { platform: "onlyfans", account_id: "10", cell: "s01" },
    { platform: "onlyfans", account_id: "20", cell: "s02" },
  ],
};
let cells = false;
vi.mock("@/lib/cellFlag", () => ({ cellMode: () => cells }));
vi.mock("@/lib/cellMap", async (orig) => ({
  ...(await orig<typeof import("@/lib/cellMap")>()),
  currentCellMap: () => MAP, loadCellMap: async () => MAP, onCellMap: () => () => {}, onCellsUp: () => () => {},
  setStreamGrey: () => {}, noteCellLive: () => {},
}));
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => [{ id: "10" }, { id: "20" }] }));
vi.mock("@/hooks/useServerScheduledSends", () => ({
  scheduledSendsKey: (a: string, f: number) => ["scheduled-sends", a, f],
}));

class FakeEventSource {
  static all: FakeEventSource[] = [];
  readyState = 1;
  onopen: (() => void) | null = null;
  onmessage: ((m: MessageEvent) => void) | null = null;
  onerror: (() => void) | null = null;
  private listeners = new Map<string, ((m: MessageEvent) => void)[]>();
  constructor(public url: string) { FakeEventSource.all.push(this); }
  addEventListener(type: string, fn: (m: MessageEvent) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }
  close() { this.readyState = 2; }
  emit(type: string, lastEventId: string, data = "{}") {
    for (const fn of this.listeners.get(type) ?? []) fn({ data, lastEventId } as MessageEvent);
  }
}

const KEY_20 = ["chats", "model", "20", null, null, null, 25] as const;
const AT = "2026-12-11T10:00:00.000Z";
const dm = (id: number, fan: number) => ({ api2_chat_message: { id, text: "hi", fromUser: { id: fan, name: `fan${fan}` }, createdAt: AT } });
const row = (fan: number, id: number, unread: number): OFChatItem => ({
  withUser: { id: fan, name: `fan${fan}` }, __accountId: "20", hasUnread: unread > 0, unreadMessagesCount: unread,
  lastMessage: { id, text: "hi", fromUser: { id: fan }, createdAt: AT },
} as OFChatItem);
const unread = (client: QueryClient) => Object.fromEntries(
  (client.getQueryData<{ pages: { rows: OFChatItem[] }[] }>(KEY_20)?.pages.flatMap((p) => p.rows) ?? [])
    .map((r) => [r.withUser.id, r.unreadMessagesCount]));

beforeEach(() => {
  vi.useFakeTimers();
  vi.resetModules();
  FakeEventSource.all = [];
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("performance", {
    timeOrigin: 0, now: () => Date.now(), mark: () => {}, measure: () => {},
    getEntriesByType: (type: string) => type === "navigation" ? [{ nextHopProtocol: "h2" }] : [],
  });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

describe.each([["plain", false], ["Cell", true]])("%s mode: a Creator switch replays into the chat list once", (_m, cellOn) => {
  it("a DM already in model 20's list is not counted again; one sent during the switch lands once", async () => {
    cells = cellOn;
    const relay = fakeRelay("e1", { accounts: ["10", "20"] });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
    client.setQueryData(KEY_20, { pages: [{ rows: [row(222, 501, 1)], hasMore: false }], pageParams: [undefined] });
    const { eventBus } = await import("@/lib/events");
    const { useInboxRealtime } = await import("@/hooks/useInboxRealtime");
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useInboxRealtime(), { wrapper });
    eventBus.on("toasts", () => {});
    const stream20 = () => FakeEventSource.all.filter((e) => e.readyState === 1 && (cellOn ? e.url.includes("cell=s02") : true))[0];

    act(() => { eventBus.setScope("model:10"); vi.advanceTimersByTime(50); });
    stream20().onopen?.();
    relay.accept(stream20());
    relay.publish("toasts", "20", moneyToast(1));
    relay.publish("api2_chat_message", "20", dm(501, 222));
    act(() => { eventBus.setScope("model:20"); vi.advanceTimersByTime(50); });
    relay.publish("api2_chat_message", "20", dm(502, 333));
    act(() => { stream20().onopen?.(); relay.accept(stream20()); vi.advanceTimersByTime(APPLY_WINDOW_MS); });

    expect(stream20().url).toContain("scope=model%3A20");
    expect(unread(client)).toEqual({ 222: 1, 333: 1 });
  });

  it("model 10 quiet for 10 min with the relay's pings: the switch resumes and replays only what landed after the last ping", async () => {
    cells = cellOn;
    const relay = fakeRelay("e1", { accounts: ["10", "20"] });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
    client.setQueryData(KEY_20, { pages: [{ rows: [row(222, 501, 1)], hasMore: true }], pageParams: [undefined] });
    const { eventBus } = await import("@/lib/events");
    const { useInboxRealtime } = await import("@/hooks/useInboxRealtime");
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useInboxRealtime(), { wrapper });
    eventBus.on("toasts", () => {});
    const stream20 = () => FakeEventSource.all.filter((e) => e.readyState === 1 && (cellOn ? e.url.includes("cell=s02") : true))[0];

    act(() => { eventBus.setScope("model:10"); vi.advanceTimersByTime(50); });
    stream20().onopen?.();
    relay.accept(stream20());
    for (let i = 0; i < 30; i++) {
      if (i === 5) relay.publish("api2_chat_message", "20", dm(503, 444));
      act(() => { vi.advanceTimersByTime(20_000); stream20().onopen?.(); relay.ping(); });
    }
    const lastPing = relay.head();
    relay.publish("api2_chat_message", "20", dm(504, 555));
    act(() => { eventBus.setScope("model:20"); vi.advanceTimersByTime(50); });
    act(() => { stream20().onopen?.(); relay.accept(stream20()); vi.advanceTimersByTime(APPLY_WINDOW_MS); });

    expect(stream20().url).toContain(`last_event_id=${lastPing}`);
    expect(unread(client)).toEqual({ 222: 1, 555: 1 });
  });

  it("model 10 quiet for an hour: B's 30-minute-old DM for a fan below the loaded rows is not replayed", async () => {
    cells = cellOn;
    const relay = fakeRelay("e1", { accounts: ["10", "20"] });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
    client.setQueryData(KEY_20, { pages: [{ rows: [row(222, 501, 1)], hasMore: true }], pageParams: [undefined] });
    const { eventBus } = await import("@/lib/events");
    const { useInboxRealtime } = await import("@/hooks/useInboxRealtime");
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useInboxRealtime(), { wrapper });
    eventBus.on("toasts", () => {});
    const stream20 = () => FakeEventSource.all.filter((e) => e.readyState === 1 && (cellOn ? e.url.includes("cell=s02") : true))[0];

    act(() => { eventBus.setScope("model:10"); vi.advanceTimersByTime(50); });
    stream20().onopen?.();
    relay.accept(stream20());
    relay.publish("toasts", "20", moneyToast(1));
    vi.setSystemTime(Date.now() + 30 * 60_000);
    relay.publish("api2_chat_message", "20", dm(503, 444));
    vi.setSystemTime(Date.now() + 30 * 60_000);
    act(() => { eventBus.setScope("model:20"); vi.advanceTimersByTime(50); });
    act(() => { stream20().onopen?.(); relay.accept(stream20()); vi.advanceTimersByTime(APPLY_WINDOW_MS); });

    expect(unread(client)).toEqual({ 222: 1 });
    expect(stream20().url).toContain("scope=model%3A20");
    expect(stream20().url).not.toContain("last_event_id");
  });
});
