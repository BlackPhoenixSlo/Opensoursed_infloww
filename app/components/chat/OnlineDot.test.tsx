import { afterEach, describe, expect, it, vi } from "vitest";

const relayGet = vi.hoisted(() => vi.fn(async (_path: string, _ctx?: { accountId?: string }): Promise<unknown> => ({})));
vi.mock("@/lib/relay", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/relay")>()),
  relay: { get: (path: string, ctx?: { accountId?: string }) => relayGet(path, ctx) },
}));

import { act, cleanup, screen } from "@testing-library/react";

import { onlineCountLabel, onlineSubscribersKey, useOnlineSubscribers } from "@/hooks/useOnlineSubscribers";
import { renderWithProviders } from "@/test-utils";
import { FanOnlineDot, OnlineDot } from "./OnlineDot";

const A = "100000001";
const B = "100000002";
const SNOWFLAKE = "900000000000000321";
const ONLINE_IDS = "/api/of/v2/subscribers/online-ids";

afterEach(() => {
  cleanup();
  relayGet.mockReset().mockImplementation(async () => ({}));
});

describe("OnlineDot", () => {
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

  it("falls back to a last-seen under 5 minutes when the list does not hold the Fan", () => {
    renderWithProviders(<FanOnlineDot accountId={null} fanId={1} profile={{ lastSeen: new Date(Date.now() - 60_000).toISOString() }} />);
    expect(screen.getByRole("img", { name: "Online" })).toBeInTheDocument();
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
    return <span>{q.data ? onlineCountLabel(q.data) : "…"}</span>;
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
});
