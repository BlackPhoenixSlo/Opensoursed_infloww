import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn(), post: vi.fn() }, prefetchScreenBundle: vi.fn() }));

import { vaultHistoryKey } from "@/hooks/useFanVaultHistory";
import { BOUGHT_RETRY_MS, boughtTargets, useIdleFanBought, type OpenChat } from "@/hooks/useIdleFanBought";
import { PREFETCH_QUIET_MS } from "@/hooks/useUnreadMessagesPrefetch";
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
const run = (targets: OpenChat[]) =>
  renderHook((p: { targets: OpenChat[] }) => useIdleFanBought(p.targets), { wrapper, initialProps: { targets } });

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
  it("checks open chats one at a time while idle and stores the answer", async () => {
    let land = () => {};
    post.mockImplementationOnce(() => new Promise((r) => { land = () => r(BOUGHT); }));
    run([chat(1), chat(2)]);
    expect(checked()).toEqual([]);
    await wait(STEP);
    expect(post.mock.calls[0].slice(0, 3)).toEqual([
      "/admin/vault/fan-history/sync", { account_id: "acct-a", fan_id: 1, bought_only: true }, { accountId: "acct-a", priority: "background" },
    ]);
    await wait(STEP * 3);
    expect(checked()).toEqual([1]);
    land();
    await wait(STEP);
    expect(checked()).toEqual([1, 2]);
    expect(client.getQueryData(vaultHistoryKey("acct-a", 1))).toMatchObject(BOUGHT.history);
  });

  it("does nothing while the chatter types or the page is hidden", async () => {
    run([chat(1)]);
    for (let i = 0; i < 5; i++) {
      await wait(PREFETCH_QUIET_MS - 100);
      input("keydown");
    }
    expect(checked()).toEqual([]);
    visibility(true);
    await wait(STEP * 4);
    expect(checked()).toEqual([]);
    visibility(false);
    await wait(STEP);
    expect(checked()).toEqual([1]);
  });

  it("asks again only after the retry time, also after a failure", async () => {
    post.mockRejectedValueOnce(new Error("offline"));
    run([chat(1)]);
    await wait(STEP);
    expect(client.getQueryData(vaultHistoryKey("acct-a", 1))).toBeUndefined();
    await wait(BOUGHT_RETRY_MS - STEP * 2);
    expect(checked()).toEqual([1]);
    await wait(STEP * 3);
    expect(checked()).toEqual([1, 1]);
  });

  it("picks up a newly opened chat and stops on unmount", async () => {
    const h = run([chat(1)]);
    await wait(STEP);
    h.rerender({ targets: [chat(5), chat(1)] });
    await wait(STEP);
    expect(checked()).toEqual([1, 5]);
    h.rerender({ targets: [chat(6)] });
    h.unmount();
    await wait(STEP * 3);
    expect(checked()).toEqual([1, 5]);
  });
});
