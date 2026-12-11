import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { noteMoneyArrival } from "@/lib/notifText";

import { Row } from "./MoneyRailRow";
import type { ReplyState } from "./useMoneyRailFeed";

const tip = {
  n: { id: 1, text: "Quartz Pilot sent you $15", createdAt: "2026-11-20T12:00:00Z", user: { id: 7, name: "Quartz Pilot" } },
  accountId: "acct", typeKey: "tip", ts: 0,
};
const item = tip as never;
const reply = (over: Partial<ReplyState>): ReplyState => ({
  text: "relay40 check", outbound: true, seen: false, unread: false, byBot: false, stale: false, sendState: null, ...over,
});

describe("money rail reply line", () => {
  it.each([
    ["delivered", null, "✓", null],
    ["refused send", "failed", null, "failed"],
    ["in flight", "pending", null, null],
    ["lost ack", "uncertain", null, null],
  ] as const)("%s", (_n, sendState, tick, failed) => {
    render(<QueryClientProvider client={new QueryClient()}><Row m={item} accountLabel={null} reply={reply({ sendState })} /></QueryClientProvider>);
    expect(screen.queryByText("✓")?.textContent ?? null).toBe(tick);
    expect(screen.queryByText("failed")?.textContent ?? null).toBe(failed);
    expect(screen.queryByTitle("Not confirmed") != null).toBe(sendState === "uncertain");
  });
});

describe("money rail row age", () => {
  afterEach(() => { cleanup(); vi.useRealTimers(); });
  const t0 = Date.parse("2026-11-20T12:00:00Z");
  const row = (id: number, createdAt = "2026-11-20T12:00:00Z") => ({ ...tip, n: { ...tip.n, id, createdAt } }) as never;
  const show = (m: never) => render(
    <QueryClientProvider client={new QueryClient()}><Row m={m} accountLabel={null} reply={null} /></QueryClientProvider>);
  it.each([
    ["arrived in this tab at T0+60s", 101, t0 + 60_000, "now"],
    ["from the feed, no arrival time", 102, null, "1m ago"],
  ] as const)("createdAt T0, clock T0+65s, %s", (_n, id, arrived, want) => {
    vi.useFakeTimers();
    vi.setSystemTime(t0 + 65_000);
    if (arrived != null) noteMoneyArrival("acct", id, arrived);
    show(row(id));
    expect(screen.getByText(want)).toBeTruthy();
  });
  it("a row reading now turns to 1m ago on the clock tick alone", () => {
    vi.useFakeTimers();
    vi.setSystemTime(t0 + 50_000);
    show(row(103));
    expect(screen.getByText("now")).toBeTruthy();
    act(() => { vi.advanceTimersByTime(30_000); });
    expect(screen.getByText("1m ago")).toBeTruthy();
  });
});
