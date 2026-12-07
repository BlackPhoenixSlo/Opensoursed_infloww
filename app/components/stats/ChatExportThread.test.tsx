import { cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";

import type { ChatExportRow } from "@/hooks/useStats";
import ChatExportThread from "./ChatExportThread";

vi.mock("@/hooks/useStats", () => ({
  startChatPull: vi.fn(),
  useChatThread: () => ({}),
}));

afterEach(cleanup);

it.each([
  ["session_expired", false],
  ["stalled", false],
  ["empty", false],
  ["rate_limited", true],
  ["error", true],
] as const)("shows retry for %s only when actionable", (result, retryable) => {
  const row: ChatExportRow = {
    fan_id: 1, name: null, username: null, first_at: null, last_at: null, chat_cents: 0, unverified_cents: 0,
    lifetime_cents: 0, cut_at: null, made_cents: 0, msgs: 0, history_complete: false, ai_sold: false,
    currency: "USD", pull: null, pull_result: result,
  };
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ChatExportThread accountId="100" row={row} />
    </QueryClientProvider>,
  );
  expect(Boolean(screen.queryByRole("button", { name: "Try again" }))).toBe(retryable);
});
