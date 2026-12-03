import { afterEach, describe, expect, it, vi } from "vitest";

const relayGet = vi.hoisted(() => vi.fn(async (_path: string, _ctx?: { accountId?: string }): Promise<unknown> => ({})));
vi.mock("@/lib/relay", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/relay")>()),
  relay: { get: (path: string, ctx?: { accountId?: string }) => relayGet(path, ctx) },
}));

import { Profiler } from "react";
import { act, cleanup, screen } from "@testing-library/react";

import { findAccountRow } from "@/hooks/useAccountRow";
import { canOrFallback } from "@/hooks/useCan";
import { onlineCountLabel, onlineSubscribersKey, useOnlineSubscribers } from "@/hooks/useOnlineSubscribers";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { FanOnlineDot, OnlineDot } from "./OnlineDot";

const A = "100000001";
const B = "100000002";
const SNOWFLAKE = "900000000000000321";
const ONLINE_IDS = "/api/of/v2/subscribers/online-ids";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  relayGet.mockReset().mockImplementation(async () => ({}));
});

describe("OnlineDot", () => {
  it("keeps an inline fan dot in tab flow", () => {
    renderWithProviders(<FanOnlineDot accountId={null} fanId={1} placement="inline" className="flex-none" />);
    const dot = screen.getByRole("img", { name: "Offline" });
    expect(dot).toHaveClass("flex-none");
    expect(dot).not.toHaveClass("absolute");
  });

  it.each([
    [true, "Online", "bg-[var(--inf-online,var(--color-ok))]"],
    [false, "Offline", "bg-[var(--inf-offline,var(--color-fg-dim))]"],
  ])("online=%s reads %s with its colour", (online, label, colour) => {
    renderWithProviders(<OnlineDot online={online} />);
    const dot = screen.getByRole("img", { name: label });
    expect(dot).toHaveAttribute("title", label);
    expect(dot).toHaveClass(colour, "absolute", "rounded-full");
  });
});

describe("FanOnlineDot", () => {
  it("many Fans of one Creator share one online-ids read; each lights from it, snowflake ids kept as text", async () => {
    relayGet.mockImplementation(async (path, ctx) =>
      path === ONLINE_IDS ? { ids: ctx?.accountId === A ? ["200000001", SNOWFLAKE] : [], capped: false } : {});
    renderWithProviders(
      <>
        <span data-testid="one"><FanOnlineDot accountId={A} fanId={200000001} /></span>
        <span data-testid="snow"><FanOnlineDot accountId={A} fanId={SNOWFLAKE} /></span>
        <span data-testid="off"><FanOnlineDot accountId={A} fanId={200000003} /></span>
        <span data-testid="other"><FanOnlineDot accountId={B} fanId={200000001} /></span>
      </>,
    );
    await vi.waitFor(() => expect(screen.getAllByRole("img", { name: "Online" })).toHaveLength(2));
    expect(screen.getByTestId("one").firstElementChild).toHaveAccessibleName("Online");
    expect(screen.getByTestId("snow").firstElementChild).toHaveAccessibleName("Online");
    expect(screen.getByTestId("off").firstElementChild).toHaveAccessibleName("Offline");
    expect(screen.getByTestId("other").firstElementChild).toHaveAccessibleName("Offline");
    expect(relayGet.mock.calls.filter(([p]) => p === ONLINE_IDS).map(([, c]) => c?.accountId).sort()).toEqual([A, B]);
  });

  it("stays grey and asks nothing with no Creator; grey when the read fails", async () => {
    renderWithProviders(<FanOnlineDot accountId={null} fanId={1} />);
    expect(screen.getByRole("img", { name: "Offline" })).toBeInTheDocument();
    expect(relayGet).not.toHaveBeenCalled();
    cleanup();

    relayGet.mockImplementation(async () => { throw new Error("HTTP 502"); });
    renderWithProviders(<FanOnlineDot accountId={A} fanId={1} />);
    await vi.waitFor(() => expect(relayGet).toHaveBeenCalled());
    expect(screen.getByRole("img", { name: "Offline" })).toBeInTheDocument();
  });

  it("skips the OF roster for a Fansly Creator", () => {
    const client = makeTestQueryClient();
    client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: A, platform: "fansly" }]);
    renderWithProviders(<FanOnlineDot accountId={A} fanId={1} />, client);
    expect(screen.getByRole("img", { name: "Offline" })).toBeInTheDocument();
    expect(relayGet).not.toHaveBeenCalled();
  });

  it("falls back to a last-seen under 5 minutes when the list does not hold the Fan", () => {
    renderWithProviders(<FanOnlineDot accountId={null} fanId={1} profile={{ lastSeen: new Date(Date.now() - 60_000).toISOString() }} />);
    expect(screen.getByRole("img", { name: "Online" })).toBeInTheDocument();
  });

  it("skips a dot render when a roster refresh changes another Fan", async () => {
    relayGet.mockResolvedValue({ ids: ["7"] });
    const onRender = vi.fn();
    const { queryClient } = renderWithProviders(
      <>
        <Profiler id="dot" onRender={onRender}><FanOnlineDot accountId={A} fanId={7} /></Profiler>
        <FanOnlineDot accountId={A} fanId={8} />
      </>,
    );
    expect(await screen.findByRole("img", { name: "Online" })).toBeInTheDocument();
    onRender.mockClear();
    relayGet.mockResolvedValue({ ids: ["7", "8"] });
    await act(() => queryClient.refetchQueries({ queryKey: onlineSubscribersKey(A) }));
    await vi.waitFor(() => expect(screen.getAllByRole("img", { name: "Online" })).toHaveLength(2));
    expect(onRender).not.toHaveBeenCalled();
  });

  it("turns green when a refresh puts the Fan on the list", async () => {
    const { queryClient } = renderWithProviders(<FanOnlineDot accountId={A} fanId={7} />);
    await vi.waitFor(() => expect(queryClient.getQueryState(onlineSubscribersKey(A))?.status).toBe("success"));
    expect(screen.getByRole("img", { name: "Offline" })).toBeInTheDocument();
    act(() => queryClient.setQueryData(onlineSubscribersKey(A), { ids: new Set(["7"]), hasMore: false }));
    expect(await screen.findByRole("img", { name: "Online" })).toBeInTheDocument();
  });
});

describe("useOnlineSubscribers", () => {
  function Count({ accountId }: { accountId: string }) {
    const q = useOnlineSubscribers(accountId);
    return <span>{q.roster ? onlineCountLabel(q.roster) : "…"}</span>;
  }

  it.each([
    [{ ids: ["1", "2"], capped: false }, "2"],
    [{ ids: ["1", "2", "3"], capped: true }, "3+"],
    [{}, "0"],
  ])("reads %j as %s", async (resp, label) => {
    relayGet.mockImplementation(async () => resp);
    renderWithProviders(<Count accountId={A} />);
    expect(await screen.findByText(label)).toBeInTheDocument();
    expect(relayGet).toHaveBeenCalledWith(ONLINE_IDS, { accountId: A, priority: "background" });
  });

  it.each([
    ["owner watcher on OnlyFans", { accounts: [], active_account_id: null, watchers: [
      { id: A, platform: "onlyfans", is_active: true, proxy_down: false, role: "watcher" as const },
    ] }, true],
    ["owner watcher on Fansly", { accounts: [], active_account_id: null, watchers: [
      { id: A, platform: "fansly", is_active: true, proxy_down: false, role: "watcher" as const },
    ] }, false],
    ["account absent from loaded roster", { accounts: [], active_account_id: null }, false],
    ["roster loading", undefined, true],
  ])("applies the same fallback rule for %s", (_, owner, expected) => {
    const row = findAccountRow({ owner, isOwner: true }, A);
    expect(canOrFallback(row, "onlyfans", "online_subscribers")).toBe(expected);
  });

  it("hides the previous count after a failed refresh", async () => {
    relayGet.mockResolvedValue({ ids: ["1"] });
    const { queryClient } = renderWithProviders(<Count accountId={A} />);
    expect(await screen.findByText("1")).toBeInTheDocument();
    relayGet.mockRejectedValue(new Error("HTTP 502"));
    await act(() => queryClient.refetchQueries({ queryKey: onlineSubscribersKey(A) }));
    expect(await screen.findByText("…")).toBeInTheDocument();
  });

  it("marks the roster unknown on pending and retries at the assigned slot", async () => {
    vi.useFakeTimers();
    relayGet.mockImplementation(async () => ({ ids: ["1", "2"], capped: false }));
    const { queryClient } = renderWithProviders(<Count accountId={A} />);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(screen.getByText("2")).toBeInTheDocument();
    relayGet.mockImplementation(async () => ({ pending: true, retry_after_s: 7 }));
    await act(() => queryClient.refetchQueries({ queryKey: onlineSubscribersKey(A) }));
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(queryClient.getQueryState(onlineSubscribersKey(A))?.status).toBe("success");
    expect(screen.getByText("…")).toBeInTheDocument();
    expect(relayGet.mock.calls.filter(([p]) => p === ONLINE_IDS)).toHaveLength(2);
    relayGet.mockImplementation(async () => ({ ids: ["3"] }));
    await act(() => vi.advanceTimersByTimeAsync(6998));
    expect(relayGet.mock.calls.filter(([p]) => p === ONLINE_IDS)).toHaveLength(2);
    await act(() => vi.advanceTimersByTimeAsync(3));
    expect(screen.getByText("1")).toBeInTheDocument();
  });
});
