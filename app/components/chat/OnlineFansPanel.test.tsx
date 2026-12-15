import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";

const { relayGet } = vi.hoisted(() => ({ relayGet: vi.fn() }));
vi.mock("@/lib/relay", () => ({
  relay: { get: (...args: unknown[]) => relayGet(...args) },
}));
vi.mock("@/hooks/useAccounts", () => ({
  useActiveAccounts: () => [{ id: "acct-1", nickname: "Alpha" }],
}));
vi.mock("@/hooks/useFanSpend", () => ({
  useFanSpend: () => ({ spend: new Map(), loaded: true }),
}));

import { onlineSubscribersKey } from "@/hooks/useOnlineSubscribers";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { OnlineFansPanel } from "./OnlineFansPanel";

beforeEach(() => { relayGet.mockReset(); });
afterEach(cleanup);

describe("OnlineFansPanel", () => {
  it("shows Inbox N next to each online fan for split Creators and hides it for unsplit", async () => {
    const qc = makeTestQueryClient();
    qc.setQueryData(onlineSubscribersKey("acct-1"), {
      ids: new Set(["11", "12"]),
      fans: [{ id: "11", name: "Alice" }, { id: "12", name: "Bob" }],
      hasMore: false,
      partial: false,
      refreshing: false,
      writtenAt: Date.now(),
    });
    let groupCount = 2;
    relayGet.mockImplementation(async (path: string) => {
      if (path.startsWith("/admin/split-inbox")) {
        return {
          account_id: "acct-1",
          config: { group_count: groupCount, assignments: groupCount > 1 ? { 11: 2, 12: 1 } : {} },
        };
      }
      return {};
    });

    renderWithProviders(
      <OnlineFansPanel accountIds={["acct-1"]} showCreator={false} onOpenFan={() => {}} />,
      qc,
    );
    const [aliceBtn] = screen.getAllByRole("button", { name: /^Alice\b/ });
    const [bobBtn] = screen.getAllByRole("button", { name: /^Bob\b/ });
    expect(await within(aliceBtn).findByText("Inbox 2")).toHaveAttribute("data-inbox-group", "2");
    expect(within(bobBtn).getByText("Inbox 1")).toHaveAttribute("data-inbox-group", "1");

    cleanup();
    groupCount = 1;
    const qc2 = makeTestQueryClient();
    qc2.setQueryData(onlineSubscribersKey("acct-1"), {
      ids: new Set(["11"]),
      fans: [{ id: "11", name: "Alice" }],
      hasMore: false,
      partial: false,
      refreshing: false,
      writtenAt: Date.now(),
    });
    renderWithProviders(
      <OnlineFansPanel accountIds={["acct-1"]} showCreator={false} onOpenFan={() => {}} />,
      qc2,
    );
    await waitFor(() => expect(relayGet).toHaveBeenCalled());
    expect(screen.queryByText(/^Inbox \d+$/)).toBeNull();
  });
});
