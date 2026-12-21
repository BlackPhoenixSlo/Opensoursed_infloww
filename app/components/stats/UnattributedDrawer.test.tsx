import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

const rows = [
  {
    account_id: "900539700124344320",
    fan_id: "900539700124344321",
    message_id: "900539700124344401",
    created_at: "2026-12-20T12:00:00Z",
    body: "first",
    media_count: 0,
  },
  {
    account_id: "900539700124344320",
    fan_id: "900539700124344322",
    message_id: "900539700124344402",
    created_at: "2026-12-20T12:01:00Z",
    body: "second",
    media_count: 1,
  },
];

vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({
    data: { accounts: [{ id: "900539700124344320", nickname: "Nova Reyes" }] },
    isLoading: false,
  }),
}));
vi.mock("@/hooks/useStats", () => ({
  useUnattributedRecent: () => ({
    data: { messages: rows },
    isLoading: false,
    isError: false,
    isFetching: false,
    isPlaceholderData: false,
  }),
}));

import UnattributedDrawer from "@/components/stats/UnattributedDrawer";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("UnattributedDrawer", () => {
  it("shows creator nickname and exact Fansly fan ids with distinct row keys", () => {
    const err = vi.spyOn(console, "error").mockImplementation(() => {});
    render(<UnattributedDrawer />);
    fireEvent.click(screen.getByRole("button", { name: /Recent unattributed sends/ }));
    expect(screen.getAllByText("Nova Reyes")).toHaveLength(2);
    expect(screen.queryByText("900539700124344320")).toBeNull();
    expect(screen.getByText("900539700124344321")).toBeInTheDocument();
    expect(screen.getByText("900539700124344322")).toBeInTheDocument();
    expect(err.mock.calls.flat().join(" ")).not.toMatch(/same key/i);
  });
});
