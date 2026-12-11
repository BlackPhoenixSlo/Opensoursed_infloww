import { afterEach, describe, expect, it, vi } from "vitest";

const relayGet = vi.hoisted(() => vi.fn(async (_path: string, _ctx?: { accountId?: string }, _signal?: AbortSignal): Promise<unknown> => ({})));
vi.mock("@/lib/relay", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/relay")>()),
  relay: { get: (path: string, ctx?: { accountId?: string }, signal?: AbortSignal) => relayGet(path, ctx, signal) },
}));

import { Profiler } from "react";
import { act, cleanup, screen } from "@testing-library/react";

import { rowIn } from "@/hooks/useAccountRow";
import { canOrFallback } from "@/hooks/useCan";
import {
  ONLINE_DOT_FRESH_MS, onlineCountLabel, onlineSubscribersKey, useOnlineRosters, useOnlineSubscribers,
} from "@/hooks/useOnlineSubscribers";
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
  const rosterClient = () => {
    const client = makeTestQueryClient();
    client.setQueryDefaults(["of-online-subscribers"], { gcTime: 15 * 60_000 });
    return client;
  };
  const seed = (client: ReturnType<typeof makeTestQueryClient>, accountId: string, ids: string[], updatedAt?: number) =>
    client.setQueryData(onlineSubscribersKey(accountId), { ids: new Set(ids), fans: [], hasMore: false, writtenAt: updatedAt ?? Date.now() });

  it("never reads the online list; each dot lights from its Creator's cached list, snowflake ids kept as text", async () => {
    const client = rosterClient();
    seed(client, A, ["200000001", SNOWFLAKE]);
    renderWithProviders(
      <>
        <span data-testid="one"><FanOnlineDot accountId={A} fanId={200000001} /></span>
        <span data-testid="snow"><FanOnlineDot accountId={A} fanId={SNOWFLAKE} /></span>
        <span data-testid="off"><FanOnlineDot accountId={A} fanId={200000003} /></span>
        <span data-testid="other"><FanOnlineDot accountId={B} fanId={200000001} /></span>
      </>,
      client,
    );
    expect(screen.getByTestId("one").firstElementChild).toHaveAccessibleName("Online");
    expect(screen.getByTestId("snow").firstElementChild).toHaveAccessibleName("Online");
    expect(screen.getByTestId("off").firstElementChild).toHaveAccessibleName("Offline");
    expect(screen.getByTestId("other").firstElementChild).toHaveAccessibleName("Offline");
    await act(() => new Promise((r) => setTimeout(r, 20)));
    expect(relayGet).not.toHaveBeenCalled();
  });

  it("stays grey and asks nothing with no Creator or no cached list", async () => {
    renderWithProviders(<><FanOnlineDot accountId={null} fanId={1} /><FanOnlineDot accountId={A} fanId={1} /></>);
    expect(screen.getAllByRole("img", { name: "Offline" })).toHaveLength(2);
    await act(() => new Promise((r) => setTimeout(r, 20)));
    expect(relayGet).not.toHaveBeenCalled();
  });

  it("skips the OF roster for a Fansly Creator", () => {
    const client = rosterClient();
    client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: A, platform: "fansly" }]);
    renderWithProviders(<FanOnlineDot accountId={A} fanId={1} />, client);
    expect(screen.getByRole("img", { name: "Offline" })).toBeInTheDocument();
    expect(relayGet).not.toHaveBeenCalled();
  });

  it("falls back to a last-seen under 5 minutes when the list does not hold the Fan", () => {
    renderWithProviders(<FanOnlineDot accountId={null} fanId={1} profile={{ lastSeen: new Date(Date.now() - 60_000).toISOString() }} />);
    expect(screen.getByRole("img", { name: "Online" })).toBeInTheDocument();
  });

  it("ignores a list read more than 5 minutes ago, and goes grey when the list it lit from turns 5 minutes old", async () => {
    vi.useFakeTimers();
    const client = rosterClient();
    seed(client, A, ["7"], Date.now() - ONLINE_DOT_FRESH_MS - 1);
    seed(client, B, ["7"]);
    renderWithProviders(
      <>
        <span data-testid="old"><FanOnlineDot accountId={A} fanId={7} /></span>
        <span data-testid="fresh"><FanOnlineDot accountId={B} fanId={7} /></span>
      </>,
      client,
    );
    expect(screen.getByTestId("old").firstElementChild).toHaveAccessibleName("Offline");
    expect(screen.getByTestId("fresh").firstElementChild).toHaveAccessibleName("Online");
    await act(() => vi.advanceTimersByTimeAsync(ONLINE_DOT_FRESH_MS - 1));
    expect(screen.getByTestId("fresh").firstElementChild).toHaveAccessibleName("Online");
    await act(() => vi.advanceTimersByTimeAsync(2));
    expect(screen.getByTestId("fresh").firstElementChild).toHaveAccessibleName("Offline");
    expect(relayGet).not.toHaveBeenCalled();
  });

  it("skips an off-list dot's render when a roster refresh changes another Fan", async () => {
    const client = rosterClient();
    seed(client, A, ["7"]);
    const onRender = vi.fn();
    renderWithProviders(
      <>
        <FanOnlineDot accountId={A} fanId={7} />
        <Profiler id="dot" onRender={onRender}><FanOnlineDot accountId={A} fanId={8} /></Profiler>
        <FanOnlineDot accountId={A} fanId={9} />
      </>,
      client,
    );
    expect(screen.getAllByRole("img", { name: "Online" })).toHaveLength(1);
    onRender.mockClear();
    act(() => { seed(client, A, ["7", "9"]); });
    await vi.waitFor(() => expect(screen.getAllByRole("img", { name: "Online" })).toHaveLength(2));
    expect(onRender).not.toHaveBeenCalled();
  });

  it("lights from a kept list only for what is left of its 5 minutes", async () => {
    vi.useFakeTimers();
    const client = rosterClient();
    client.setQueryData(onlineSubscribersKey(A), { ids: new Set(["7"]), fans: [], hasMore: false, writtenAt: Date.now() - 290_000 });
    client.setQueryData(onlineSubscribersKey(B), { ids: new Set(["7"]), fans: [], hasMore: false, writtenAt: Date.now() - 301_000 });
    renderWithProviders(
      <>
        <span data-testid="kept"><FanOnlineDot accountId={A} fanId={7} /></span>
        <span data-testid="old"><FanOnlineDot accountId={B} fanId={7} /></span>
      </>,
      client,
    );
    expect(screen.getByTestId("kept").firstElementChild).toHaveAccessibleName("Online");
    expect(screen.getByTestId("old").firstElementChild).toHaveAccessibleName("Offline");
    await act(() => vi.advanceTimersByTimeAsync(10_001));
    expect(screen.getByTestId("kept").firstElementChild).toHaveAccessibleName("Offline");
  });

  it("50 dots share one cache listener and one expiry timer; a refresh re-renders only the Fan that changed", async () => {
    vi.useFakeTimers();
    const client = rosterClient();
    const fans = Array.from({ length: 50 }, (_, i) => String(i + 1));
    const writtenAt = Date.now();
    seed(client, A, fans, writtenAt);
    const spy = vi.spyOn(globalThis, "setTimeout");
    const rendered: string[] = [];
    renderWithProviders(
      <>{fans.map((f) => (
        <span key={f} data-testid={`fan-${f}`}>
          <Profiler id={f} onRender={(id) => rendered.push(id)}><FanOnlineDot accountId={A} fanId={f} /></Profiler>
        </span>
      ))}</>,
      client,
    );
    const expiryTimers = () => spy.mock.calls.filter(([, ms]) => (ms ?? 0) > 1000).length;
    expect(screen.getAllByRole("img", { name: "Online" })).toHaveLength(50);
    expect(client.getQueryCache().find({ queryKey: onlineSubscribersKey(A), exact: true })!.getObserversCount()).toBe(0);
    expect(expiryTimers()).toBe(1);

    rendered.length = 0;
    act(() => { seed(client, A, fans.slice(1), writtenAt); });
    expect(screen.getByTestId("fan-1").firstElementChild).toHaveAccessibleName("Offline");
    expect(rendered).toEqual(["1"]);
    expect(screen.getAllByRole("img", { name: "Online" })).toHaveLength(49);
    expect(expiryTimers()).toBe(1);

    rendered.length = 0;
    await act(() => vi.advanceTimersByTimeAsync(ONLINE_DOT_FRESH_MS - 1));
    expect(screen.getAllByRole("img", { name: "Online" })).toHaveLength(49);
    expect(rendered).toEqual([]);
    await act(() => vi.advanceTimersByTimeAsync(2));
    expect(screen.getAllByRole("img", { name: "Offline" })).toHaveLength(50);
    expect(rendered.sort()).toEqual(fans.slice(1).sort());
    spy.mockRestore();
  });

  it("a re-render of 50 subscribed dots reads the kept list, not the query cache", () => {
    const client = rosterClient();
    const fans = Array.from({ length: 50 }, (_, i) => String(i + 1));
    seed(client, A, fans.slice(0, 25));
    const dots = (cls: string) => <>{fans.map((f) => <FanOnlineDot key={f} accountId={A} fanId={f} className={cls} />)}</>;
    const { rerender } = renderWithProviders(dots("a"), client);
    const find = vi.spyOn(client.getQueryCache(), "find");
    rerender(dots("b"));
    expect(screen.getAllByRole("img", { name: "Online" })).toHaveLength(25);
    expect(find).not.toHaveBeenCalled();
  });

  it("turns green when a refresh puts the Fan on the list", async () => {
    const client = rosterClient();
    renderWithProviders(<FanOnlineDot accountId={A} fanId={7} />, client);
    expect(screen.getByRole("img", { name: "Offline" })).toBeInTheDocument();
    act(() => { seed(client, A, ["7"]); });
    expect(await screen.findByRole("img", { name: "Online" })).toBeInTheDocument();
  });
});

describe("useOnlineSubscribers", () => {
  function Count({ accountId }: { accountId: string }) {
    const q = useOnlineSubscribers(accountId);
    return <span>{q.roster ? onlineCountLabel(q.roster) : "…"}</span>;
  }

  it.each([
    [{ ids: ["1", "2"], capped: false, age_s: 0 }, "2"],
    [{ ids: ["1", "2", "3"], capped: true, age_s: 0 }, "3+"],
    [{ age_s: 0 }, "0"],
    [{ ids: ["1", "2"], partial: true, stale: true, age_s: 30, retry_after_s: 2 }, "2+"],
  ])("reads %j as %s", async (resp, label) => {
    relayGet.mockImplementation(async () => resp);
    renderWithProviders(<Count accountId={A} />);
    expect(await screen.findByText(label)).toBeInTheDocument();
    expect(relayGet).toHaveBeenCalledWith(ONLINE_IDS, { accountId: A, priority: "background" }, expect.any(AbortSignal));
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
    const row = rowIn({ kind: "owner", userId: undefined }, owner, A);
    expect(canOrFallback(row, "onlyfans", "online_subscribers")).toBe(expected);
  });

  it("reports unavailable when a completed reply omits its age", async () => {
    relayGet.mockResolvedValue({ ids: ["7"] });
    const { queryClient } = renderWithProviders(<Count accountId={A} />);
    await vi.waitFor(() => expect(queryClient.getQueryState(onlineSubscribersKey(A))?.status).toBe("error"));
    expect(screen.getByText("…")).toBeInTheDocument();
  });

  it("hides the previous count after a failed refresh", async () => {
    relayGet.mockResolvedValue({ ids: ["1"], age_s: 0 });
    const { queryClient } = renderWithProviders(<Count accountId={A} />);
    expect(await screen.findByText("1")).toBeInTheDocument();
    relayGet.mockRejectedValue(new Error("HTTP 502"));
    await act(() => queryClient.refetchQueries({ queryKey: onlineSubscribersKey(A) }));
    expect(await screen.findByText("…")).toBeInTheDocument();
  });

  it("marks the roster unknown on pending and retries at the assigned slot", async () => {
    vi.useFakeTimers();
    relayGet.mockImplementation(async () => ({ ids: ["1", "2"], capped: false, age_s: 0 }));
    const { queryClient } = renderWithProviders(<Count accountId={A} />);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(screen.getByText("2")).toBeInTheDocument();
    relayGet.mockImplementation(async () => ({ pending: true, retry_after_s: 7 }));
    await act(() => queryClient.refetchQueries({ queryKey: onlineSubscribersKey(A) }));
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(queryClient.getQueryState(onlineSubscribersKey(A))?.status).toBe("success");
    expect(screen.getByText("…")).toBeInTheDocument();
    expect(relayGet.mock.calls.filter(([p]) => p === ONLINE_IDS)).toHaveLength(2);
    relayGet.mockImplementation(async () => ({ ids: ["3"], age_s: 0 }));
    await act(() => vi.advanceTimersByTimeAsync(6998));
    expect(relayGet.mock.calls.filter(([p]) => p === ONLINE_IDS)).toHaveLength(2);
    await act(() => vi.advanceTimersByTimeAsync(3));
    expect(screen.getByText("1")).toBeInTheDocument();
  });

  it("reads once with no fixed polling unless the caller asks for a rate", async () => {
    vi.useFakeTimers();
    relayGet.mockImplementation(async () => ({ ids: ["1"], capped: false, age_s: 0 }));
    renderWithProviders(<Count accountId={A} />);
    await act(() => vi.advanceTimersByTimeAsync(10 * 60_000));
    expect(relayGet.mock.calls.filter(([p]) => p === ONLINE_IDS)).toHaveLength(1);
  });
});

describe("useOnlineRosters", () => {
  const IDS = ["100000011", "100000012", "100000013", "100000014", "100000015", "100000016"];
  function Rosters({ ids }: { ids: readonly string[] }) {
    const rosters = useOnlineRosters(ids);
    return <ul>{rosters.map((r) => <li key={r.accountId}>{r.accountId}:{r.roster ? r.roster.fans.map((f) => f.name).join(",") : "…"}</li>)}</ul>;
  }

  it("reads at most 4 Creators at once, each Creator's Fans landing as its read answers; a closed panel drops the queued reads", async () => {
    const held = new Map<string, () => void>();
    let inFlight = 0;
    let peak = 0;
    relayGet.mockImplementation((path, ctx) => {
      if (path !== ONLINE_IDS) return Promise.resolve({});
      inFlight++;
      peak = Math.max(peak, inFlight);
      return new Promise((resolve) => held.set(ctx!.accountId!, () => {
        inFlight--;
        resolve({ ids: ["1"], fans: [{ id: "1", name: `fan of ${ctx!.accountId}` }], capped: false, age_s: 0 });
      }));
    });
    const { rerender } = renderWithProviders(
      <><FanOnlineDot accountId={IDS[5]} fanId={1} /><Rosters ids={IDS} /></>,
    );
    await vi.waitFor(() => expect(held.size).toBe(4));
    act(() => held.get(IDS[0])!());
    expect(await screen.findByText(`${IDS[0]}:fan of ${IDS[0]}`)).toBeInTheDocument();
    await vi.waitFor(() => expect(held.size).toBe(5));
    expect(peak).toBe(4);

    rerender(<><FanOnlineDot accountId={IDS[5]} fanId={1} /></>);
    await vi.waitFor(() => expect(relayGet.mock.calls.find(([, ctx]) => ctx?.accountId === IDS[4])?.[2]?.aborted).toBe(true));
    for (const aid of IDS.slice(1, 5)) await act(async () => held.get(aid)!());
    await act(() => new Promise((r) => setTimeout(r, 20)));
    expect(held.size).toBe(5);
  });
});
