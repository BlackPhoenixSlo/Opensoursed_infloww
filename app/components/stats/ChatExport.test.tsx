import { cleanup, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ data: { accounts: [{ id: "a1", nickname: "Ava", platform: "onlyfans" }] } }),
  useReportAccounts: () => [{ id: "a1", nickname: "Ava", platform: "onlyfans" }],
}));
vi.mock("@/hooks/useStats", () => ({
  CHAT_PULL_POLL_MS: 1000,
  fetchChatPullStatuses: vi.fn(),
  fetchChatThread: vi.fn(),
  startChatPull: vi.fn(),
  useChatExport: () => ({ data: { account_id: "a1", rows: [], currency: "USD", next_cursor: null }, isLoading: false, isFetching: false }),
}));
vi.mock("@/components/stats/StatsRefreshButton", () => ({ default: () => null }));

import { renderWithProviders } from "@/test-utils";
import ChatExport from "./ChatExport";

afterEach(cleanup);

describe("ChatExport", () => {
  it("labels min and max spend inputs separately", () => {
    renderWithProviders(<ChatExport />);
    expect(screen.getByText("Min spend ($)")).toBeInTheDocument();
    expect(screen.getByText("Max spend ($)")).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Min spend" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Max spend" })).toBeInTheDocument();
  });
});
