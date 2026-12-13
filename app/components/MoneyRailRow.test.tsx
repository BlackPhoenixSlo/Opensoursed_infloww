import { Profiler } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LocalTime } from "@/components/chat/FanDrawerParts";
import { setRelayOffset, subscribe, TICK_MS } from "@/lib/ageClock";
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
  afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); });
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

  it("NIZ count guard: unchanged age ticks, sub-second offset jitter, and hidden offsets cause 0 renders; LocalTime adds no 60s interval", () => {
    vi.useFakeTimers();
    vi.setSystemTime(t0 + 2 * 3_600_000 + 5_000);
    setRelayOffset(0);
    let vis: DocumentVisibilityState = "visible";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => vis);
    const intervalSpy = vi.spyOn(globalThis, "setInterval");

    let rowCommits = 0;
    let timeCommits = 0;
    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <Profiler id="row" onRender={() => { rowCommits += 1; }}>
          <Row m={row(201)} accountLabel={null} reply={null} />
        </Profiler>
        <Profiler id="time" onRender={() => { timeCommits += 1; }}>
          <LocalTime zone="UTC" />
        </Profiler>
      </QueryClientProvider>,
    );
    expect(screen.getByText("2h ago")).toBeTruthy();
    expect(intervalSpy.mock.calls.filter((c) => c[1] === 60_000)).toHaveLength(0);

    const r0 = rowCommits;
    act(() => { vi.advanceTimersByTime(4 * TICK_MS); });
    expect(rowCommits).toBe(r0);

    for (const jitter of [3, -2, 8, -5, 4]) {
      act(() => { setRelayOffset(jitter); });
    }
    expect(rowCommits).toBe(r0);

    vis = "hidden";
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    const t0Commits = timeCommits;
    act(() => { setRelayOffset(5_000); });
    act(() => { vi.advanceTimersByTime(5 * 60_000); });
    expect(rowCommits).toBe(r0);
    expect(timeCommits).toBe(t0Commits);

    setRelayOffset(0);
  });

  it("NIZ count guard: ageClock.setRelayOffset skips sub-second jitter and hidden notifications", () => {
    let vis: DocumentVisibilityState = "visible";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => vis);
    const sub = vi.fn();
    const off = subscribe(sub);
    setRelayOffset(10_000);
    sub.mockClear();

    for (const jitter of [10_150, 9_800, 10_400, 10_050]) setRelayOffset(jitter);
    expect(sub).not.toHaveBeenCalled();

    vis = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    setRelayOffset(40_000);
    expect(sub).not.toHaveBeenCalled();

    vis = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
    expect(sub).toHaveBeenCalledTimes(1);

    off();
    setRelayOffset(0);
  });
});
