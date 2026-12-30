import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn(), post: vi.fn() }, prefetchScreenBundle: vi.fn() }));

import { vaultHistoryKey } from "@/hooks/useFanVaultHistory";
import { BOUGHT_ANSWERED_MS, BOUGHT_BUSY_MS, BOUGHT_OPEN_MS, BOUGHT_RETRY_MS, boughtTargets, useIdleFanBought, type OpenChat } from "@/hooks/useIdleFanBought";
import { PREFETCH_QUIET_MS } from "@/lib/idle";
import { relay } from "@/lib/relay";

const post = relay.post as unknown as Mock;
const chat = (fanId: number, accountId = "acct-a"): OpenChat => ({ accountId, fanId });
const checked = () => post.mock.calls.map(([, body]) => (body as { fan_id: number }).fan_id);
const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const input = (type: string) => act(() => { window.dispatchEvent(new Event(type)); });
const visibility = (h: boolean) => act(() => { hidden = h; document.dispatchEvent(new Event("visibilitychange")); });
const STEP = PREFETCH_QUIET_MS + 10;
const BOUGHT = { history: { by_media: { 7: { was_purchased: true } } } };

let client: QueryClient;
let hidden = false;
const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
type Props = { selected: OpenChat | null; tabs: OpenChat[] };
const run = (selected: OpenChat | null, tabs: OpenChat[] = []) =>
  renderHook((p: Props) => useIdleFanBought(p.selected, boughtTargets(p.selected, p.tabs, () => true)), {
    wrapper, initialProps: { selected, tabs },
  });
const held = () => {
  const land: (() => void)[] = [];
  post.mockImplementation(() => new Promise((r) => { land.push(() => r(BOUGHT)); }));
  return land;
};

beforeEach(() => {
  vi.useFakeTimers();
  client = new QueryClient();
  hidden = false;
  vi.spyOn(document, "hidden", "get").mockImplementation(() => hidden);
  post.mockReset();
  post.mockResolvedValue(BOUGHT);
  vi.stubGlobal("requestIdleCallback", (cb: IdleRequestCallback) => setTimeout(() => cb({ didTimeout: false, timeRemaining: () => 50 }), 0));
  vi.stubGlobal("cancelIdleCallback", (id: number) => clearTimeout(id));
});
afterEach(() => {
  cleanup();
  client.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("boughtTargets", () => {
  it("puts the open chat first, then tabs newest first, once each, allowed Creators only", () => {
    expect(boughtTargets(chat(2), [chat(1), chat(2), chat(9, "no"), chat(3)], (id) => id !== "no")).toEqual([chat(2), chat(3), chat(1)]);
    expect(boughtTargets(null, [], () => true)).toEqual([]);
  });
});

describe("useIdleFanBought", () => {
  it("checks the chat on screen 3 s after it opens, while the chatter types, and stores the answer", async () => {
    run(chat(1), [chat(2)]);
    for (let i = 0; i < 29; i++) {
      await wait(100);
      input("keydown");
    }
    expect(checked()).toEqual([]);
    await wait(100);
    expect(post.mock.calls.map((c) => c.slice(0, 3))).toEqual([[
      "/admin/vault/fan-history/sync", { account_id: "acct-a", fan_id: 1, bought_only: true }, { accountId: "acct-a", priority: "background" },
    ]]);
    expect(client.getQueryData(vaultHistoryKey("acct-a", 1))).toMatchObject(BOUGHT.history);
    for (let i = 0; i < 50; i++) {
      await wait(100);
      input("scroll");
    }
    expect(checked()).toEqual([1]);
    await wait(STEP);
    expect(checked()).toEqual([1, 2]);
  });

  it("sends nothing for chats left within 3 s", async () => {
    const h = run(chat(1));
    for (const fan of [2, 3, 4]) {
      await wait(BOUGHT_OPEN_MS - 10);
      h.rerender({ selected: chat(fan), tabs: [] });
    }
    expect(checked()).toEqual([]);
    await wait(BOUGHT_OPEN_MS);
    expect(checked()).toEqual([4]);
  });

  it("does not restart the 3 s when only the tabs change", async () => {
    const h = run(chat(1));
    await wait(BOUGHT_OPEN_MS - 10);
    h.rerender({ selected: chat(1), tabs: [chat(8, "acct-b")] });
    await wait(10);
    expect(checked()).toContain(1);
  });

  it("runs tabs of different Creators at once, one per Creator, and keeps a slot for the chat on screen", async () => {
    const land = held();
    const tabs = [chat(5, "e"), chat(4, "d"), chat(3, "c"), chat(2, "b"), chat(1, "b")];
    const h = run(null, tabs);
    await wait(STEP);
    expect(checked()).toEqual([1, 3, 4]);
    h.rerender({ selected: chat(6, "f"), tabs });
    await wait(BOUGHT_OPEN_MS);
    expect(checked()).toEqual([1, 3, 4, 6]);
    land[0]();
    await wait(STEP);
    expect(checked()).toEqual([1, 3, 4, 6]);
    land[1]();
    await wait(STEP);
    expect(checked()).toEqual([1, 3, 4, 6, 5]);
  });

  it("leaves a quiet gap between two tabs of one Creator", async () => {
    run(null, [chat(1), chat(2)]);
    await wait(STEP);
    expect(checked()).toEqual([2]);
    await wait(PREFETCH_QUIET_MS - 100);
    expect(checked()).toEqual([2]);
    await wait(200);
    expect(checked()).toEqual([2, 1]);
  });

  it("asks a busy chat again within seconds", async () => {
    post.mockResolvedValueOnce({ ...BOUGHT, busy: true });
    run(chat(1));
    await wait(BOUGHT_OPEN_MS);
    await wait(BOUGHT_BUSY_MS - 10);
    expect(checked()).toEqual([1]);
    await wait(BOUGHT_BUSY_MS + 20);
    expect(checked()).toEqual([1, 1]);
    await wait(BOUGHT_BUSY_MS * 4);
    expect(checked()).toEqual([1, 1]);
  });

  it("does nothing for tabs while the chatter types, and nothing at all while the page is hidden", async () => {
    const h = run(null, [chat(1)]);
    for (let i = 0; i < 5; i++) {
      await wait(PREFETCH_QUIET_MS - 100);
      input("keydown");
    }
    expect(checked()).toEqual([]);
    visibility(true);
    h.rerender({ selected: chat(2, "acct-b"), tabs: [chat(1)] });
    await wait(STEP * 4);
    expect(checked()).toEqual([]);
    visibility(false);
    await wait(STEP);
    expect(checked()).toEqual([2, 1]);
  });

  it("asks again only after the retry time, also after a failure", async () => {
    post.mockRejectedValueOnce(new Error("offline"));
    run(chat(1));
    await wait(BOUGHT_OPEN_MS);
    expect(client.getQueryData(vaultHistoryKey("acct-a", 1))).toBeUndefined();
    await wait(BOUGHT_RETRY_MS - 10);
    expect(checked()).toEqual([1]);
    await wait(20);
    expect(checked()).toEqual([1, 1]);
  });

  it.each([{ synced: true, cached: false }, { synced: false, cached: true }])("an answered chat is not asked again for a day (%o)", async (answer) => {
    post.mockResolvedValue({ ...BOUGHT, ...answer, busy: false });
    run(chat(1));
    await wait(BOUGHT_OPEN_MS);
    await wait(BOUGHT_ANSWERED_MS - 10);
    expect(checked()).toEqual([1]);
    await wait(20);
    expect(checked()).toEqual([1, 1]);
  });

  it("keeps retrying a check the server says failed", async () => {
    post.mockResolvedValue({ ...BOUGHT, synced: false, cached: false, busy: false });
    run(chat(1));
    await wait(BOUGHT_OPEN_MS);
    await wait(BOUGHT_RETRY_MS * 2 + 10);
    expect(checked()).toEqual([1, 1, 1]);
  });

  it("stops on unmount", async () => {
    const h = run(chat(1), [chat(2, "acct-b")]);
    h.unmount();
    await wait(STEP * 3);
    expect(checked()).toEqual([]);
  });
});
