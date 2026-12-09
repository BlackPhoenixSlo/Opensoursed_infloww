import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Row } from "./MoneyRailRow";
import type { ReplyState } from "./useMoneyRailFeed";

const item = {
  n: { id: 1, text: "Quartz Pilot sent you $15", createdAt: "2026-11-20T12:00:00Z", user: { id: 7, name: "Quartz Pilot" } },
  accountId: "acct", typeKey: "tip", ts: 0,
} as never;
const reply = (over: Partial<ReplyState>): ReplyState => ({
  text: "relay40 check", outbound: true, seen: false, unread: false, byBot: false, stale: false, sendState: null, ...over,
});

describe("money rail reply line", () => {
  it.each([
    ["delivered", null, "✓", null],
    ["refused send", "failed", null, "failed"],
    ["in flight", "pending", null, null],
  ] as const)("%s", (_n, sendState, tick, failed) => {
    render(<QueryClientProvider client={new QueryClient()}><Row m={item} accountLabel={null} reply={reply({ sendState })} /></QueryClientProvider>);
    expect(screen.queryByText("✓")?.textContent ?? null).toBe(tick);
    expect(screen.queryByText("failed")?.textContent ?? null).toBe(failed);
  });
});
