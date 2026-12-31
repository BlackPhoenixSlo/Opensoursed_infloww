import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement, type ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

const readMoneyList = vi.fn();
vi.mock("@/lib/moneyLists", () => ({ readMoneyList: (...a: unknown[]) => readMoneyList(...a) }));
vi.mock("@/hooks/useOfReadGate", () => ({ useOfReadGate: () => () => "on" }));
vi.mock("@/hooks/useDeferredMount", () => ({ useDeferredMount: () => true }));
const relayGet = vi.hoisted(() => vi.fn(async () => ({})));
vi.mock("@/lib/relay", () => ({ relay: { get: relayGet } }));

import { appendNotifHistory, clearNotifHistory } from "@/lib/notifSettings";
import { patchQueryData } from "@/lib/cacheWrite";
import { installFrameNotify } from "@/lib/frameNotify";
import { SEEN_KEY } from "@/lib/moneyRailStorage";
import { dmArrival, mirrorNotification, oneTip, toastArrival } from "./toastStore";
import { useMoneyRailFeed } from "./useMoneyRailFeed";

const SETTINGS = { smallRows: 2, bigRows: 6, accounts: null, surfaces: null };
const ACCOUNTS = [
  { id: "a0", platform: "onlyfans" as const },
  { id: "a1", platform: "onlyfans" as const },
];

describe("useMoneyRailFeed scoped subscriptions (NRT)", () => {
  afterEach(() => {
    cleanup();
    clearNotifHistory();
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it("produces 0 re-renders on regular DM history and off-screen chats updates, while updating on money and rail payers", async () => {
    const payerRow = {
      __accountId: "a0",
      withUser: { id: 10, name: "Payer" },
      lastMessage: { id: 100, text: "thanks", createdAt: "2026-12-10T10:00:00.000Z", fromUser: { id: 10 } },
    };
    readMoneyList.mockImplementation(async (aid: string, type: string) =>
      aid === "a0" && type === "tip"
        ? [{ id: "tip-1", type: "tip", text: "Tipped $20", createdAt: "2026-12-10T10:00:00.000Z", user: { id: 10, name: "Payer" } }]
        : []);

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(["chats", "a0"], { pages: [{ rows: [payerRow] }] });
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client: qc }, children);

    let renders = 0;
    const { result } = renderHook(() => {
      renders += 1;
      return useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS, open: false });
    }, { wrapper });

    await waitFor(() => expect(result.current.merged).toHaveLength(1));
    await waitFor(() => expect(result.current.replyStates.get("a0:10")?.text).toBe("thanks"));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });

    const baselineRenders = renders;

    await act(async () => {
      for (let i = 0; i < 30; i++) {
        appendNotifHistory({
          id: `dm-${i}`,
          accountId: "a0",
          type: "message",
          typeKey: "message",
          user: { id: 500 + i, name: `Other ${i}` },
          text: `hello ${i}`,
          createdAt: new Date(Date.now() + i).toISOString(),
        });
        qc.setQueryData(["chats", "a0"], {
          pages: [{
            rows: [
              payerRow,
              {
                __accountId: "a0",
                withUser: { id: 500 + i, name: `Other ${i}` },
                lastMessage: { id: 200 + i, text: `msg ${i}`, createdAt: new Date().toISOString(), fromUser: { id: 500 + i } },
              },
            ],
          }],
        });
      }
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(renders - baselineRenders).toBe(0);

    await act(async () => {
      appendNotifHistory({
        id: "tip-2",
        accountId: "a1",
        type: "tip",
        typeKey: "tip",
        user: { id: 20, name: "New Payer" },
        text: "Tipped $50",
        createdAt: new Date(Date.now() + 1000).toISOString(),
      });
      await Promise.resolve();
      await Promise.resolve();
    });
    await waitFor(() => expect(result.current.merged).toHaveLength(2));

    await act(async () => {
      qc.setQueryData(["chats", "a0"], {
        pages: [{
          rows: [{
            ...payerRow,
            lastMessage: { id: 999, text: "just replied", createdAt: new Date().toISOString(), fromUser: { id: "a0" } },
          }],
        }],
      });
      await Promise.resolve();
      await Promise.resolve();
    });
    await waitFor(() => expect(result.current.replyStates.get("a0:10")?.text).toBe("just replied"));
  });

  it("updates replyStates and re-enables detail fetch when a >60s cached row is patched or dropped from chats", async () => {
    const payerRow = {
      __accountId: "a0",
      withUser: { id: 10, name: "Payer" },
      lastMessage: { id: 100, text: "old msg", createdAt: "2026-12-10T10:00:00.000Z", fromUser: { id: 10 } },
    };
    readMoneyList.mockImplementation(async (aid: string, type: string) =>
      aid === "a0" && type === "tip"
        ? [{ id: "tip-1", type: "tip", text: "Tipped $20", createdAt: "2026-12-10T10:00:00.000Z", user: { id: 10, name: "Payer" } }]
        : []);
    relayGet.mockClear();

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(["chats", "a0"], { pages: [{ rows: [payerRow] }] });
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client: qc }, children);

    const { result } = renderHook(
      () => useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS, open: false }),
      { wrapper },
    );

    await waitFor(() => expect(result.current.replyStates.get("a0:10")?.text).toBe("old msg"));
    const chatsQ = qc.getQueryCache().find({ queryKey: ["chats", "a0"] })!;
    chatsQ.state.dataUpdatedAt = Date.now() - 120_000;

    await act(async () => {
      patchQueryData(qc, ["chats", "a0"], () => ({
        pages: [{
          rows: [{
            ...payerRow,
            lastMessage: { id: 200, text: "aged patch reply", createdAt: "2026-12-10T10:05:00.000Z", fromUser: { id: "a0" } },
          }],
        }],
      }));
      await Promise.resolve();
      await Promise.resolve();
    });

    await waitFor(() => expect(result.current.replyStates.get("a0:10")?.text).toBe("aged patch reply"));
    expect(relayGet).toHaveBeenCalledWith(
      "/api/of/v2/chats/10",
      expect.objectContaining({ accountId: "a0" }),
      expect.any(AbortSignal),
    );

    qc.setQueryData(["chats", "a0"], { pages: [{ rows: [payerRow] }] });
    await waitFor(() => expect(result.current.replyStates.get("a0:10")?.text).toBe("old msg"));

    await act(async () => {
      qc.setQueryData(["chats", "a0"], { pages: [{ rows: [] }] });
      await Promise.resolve();
      await Promise.resolve();
    });

    await waitFor(() => expect(result.current.replyStates.get("a0:10")?.text).not.toBe("old msg"));
  });

  it("shows refreshed row fields the rail row reads (description, fromUser, username) for the same notification", async () => {
    let row: Record<string, unknown> = {
      id: "tip-9", type: "tip", description: "Tipped $5", createdAt: "2026-12-10T10:00:00.000Z",
      user: { id: 10, name: "Payer" }, fromUser: { id: 10, avatar: "a.jpg" },
    };
    readMoneyList.mockImplementation(async (aid: string, type: string) => (aid === "a0" && type === "tip" ? [row] : []));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client: qc }, children);
    const { result } = renderHook(
      () => useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS, open: false }),
      { wrapper },
    );
    await waitFor(() => expect(result.current.merged).toHaveLength(1));

    row = { ...row, description: "Tipped $50", user: { id: 10, name: "Payer", username: "payer" }, fromUser: { id: 10, avatar: "b.jpg" } };
    await act(async () => { await qc.refetchQueries(); });
    await waitFor(() => expect(result.current.merged[0].n.description).toBe("Tipped $50"));
    expect(result.current.merged[0].n.user?.username).toBe("payer");
    expect(result.current.merged[0].n.fromUser?.avatar).toBe("b.jpg");
  });

  it("emits money=true when a non-money append evicts a money history row", async () => {
    const events: boolean[] = [];
    const onEv = (e: Event) => { events.push(Boolean((e as CustomEvent<{ money?: boolean }>).detail?.money)); };
    window.addEventListener("chatterly:notif-history", onEv);
    try {
      const now = Date.now();
      appendNotifHistory({
        id: "old-tip",
        accountId: "a0",
        type: "tip",
        typeKey: "tip",
        user: { id: 10, name: "Payer" },
        text: "Tipped $10",
        createdAt: new Date(now - 60_000).toISOString(),
      });
      await Promise.resolve();
      events.length = 0;

      for (let i = 0; i < 100; i++) {
        appendNotifHistory({
          id: `dm-${i}`,
          accountId: "a0",
          type: "message",
          typeKey: "message",
          user: { id: 500 + i, name: `Fan ${i}` },
          text: `hi ${i}`,
          createdAt: new Date(now + i).toISOString(),
        });
      }
      await Promise.resolve();
      expect(events).toEqual([true]);
    } finally {
      window.removeEventListener("chatterly:notif-history", onEv);
    }
  });

  it("wakes and enables chat-detail once a quiet payer row ages past 60 s", async () => {
    vi.useFakeTimers();
    try {
      const payerRow = {
        __accountId: "a0",
        withUser: { id: 10, name: "Payer" },
        lastMessage: { id: 100, text: "quiet", createdAt: "2026-12-10T10:00:00.000Z", fromUser: { id: 10 } },
      };
      readMoneyList.mockImplementation(async (aid: string, type: string) =>
        aid === "a0" && type === "tip"
          ? [{ id: "tip-1", type: "tip", text: "Tipped $20", createdAt: "2026-12-10T10:00:00.000Z", user: { id: 10, name: "Payer" } }]
          : []);
      relayGet.mockClear();

      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      qc.setQueryData(["chats", "a0"], { pages: [{ rows: [payerRow] }] });
      const wrapper = ({ children }: { children: ReactNode }) =>
        createElement(QueryClientProvider, { client: qc }, children);

      renderHook(
        () => useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS, open: false }),
        { wrapper },
      );

      await act(async () => { await vi.advanceTimersByTimeAsync(100); });
      expect(relayGet).not.toHaveBeenCalledWith("/api/of/v2/chats/10", expect.anything(), expect.anything());

      await act(async () => { await vi.advanceTimersByTimeAsync(60_500); });
      expect(relayGet).toHaveBeenCalledWith(
        "/api/of/v2/chats/10",
        expect.objectContaining({ accountId: "a0" }),
        expect.any(AbortSignal),
      );
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("useMoneyRailFeed: a toast that pairs with a listed chat tip", () => {
  let offFrames: (() => void) | undefined;
  afterEach(() => {
    offFrames?.();
    offFrames = undefined;
    cleanup();
    clearNotifHistory();
    window.localStorage.clear();
  });

  const at = new Date().toISOString();
  const link = (fan: number) => `sent you a <a href="https://onlyfans.com/my/chats/chat/${fan}/">$10.00 tip</a>`;
  const see = (a: Parameters<typeof oneTip>[0]) => {
    const seen = oneTip(a, Date.now(), mirrorNotification);
    if (seen.id === a.id) mirrorNotification(seen);
  };
  const chat = (id: number, fan: number) =>
    see(dmArrival({ accountId: "a0", fanId: fan, fromId: fan, msg: { id, isTip: true, tipAmount: 10, createdAt: at } }, "onlyfans"));
  const toast = (id: number, fan: number, messageId?: number) =>
    see(toastArrival("a0", { id, type: "tip", text: link(fan), messageId, data: { relatedUser: { id: fan } } })!);

  async function rail(tips: readonly { mid: number; id: number; fan: number }[]) {
    window.localStorage.setItem(SEEN_KEY, JSON.stringify(Date.parse(at) - 60_000));
    for (const t of tips) chat(t.mid, t.fan);
    readMoneyList.mockImplementation(async (aid: string, type: string) => aid === "a0" && type === "tip"
      ? tips.map((t) => ({ id: t.id, type: "tip", text: link(t.fan), createdAt: at, user: { id: t.fan } })) : []);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    const lists = new Set<unknown>();
    const { result } = renderHook(() => {
      const feed = useMoneyRailFeed({ settings: { ...SETTINGS, smallRows: 0 }, activeAccounts: ACCOUNTS, open: false });
      lists.add(feed.merged);
      return feed;
    }, { wrapper });
    await waitFor(() => expect([result.current.merged.length, result.current.unseen]).toEqual([tips.length * 2, tips.length * 2]));
    return { result, lists };
  }

  it("leaves one row and one unseen; a frame that splits the pair brings the second back", async () => {
    const { result } = await rail([{ mid: 5700, id: 8700, fan: 777 }]);
    await act(async () => toast(8700, 777));
    expect([result.current.merged.length, result.current.unseen]).toEqual([1, 1]);
    await act(async () => toast(8701, 777, 5700));
    expect(result.current.merged.map((m) => String(m.n.id)).sort()).toEqual(["8700", "m5700"]);
    expect(result.current.unseen).toBe(2);
  });

  it("a burst in one frame is one event and one new list", async () => {
    offFrames = installFrameNotify();
    const tips = [1, 2, 3, 4, 5].map((i) => ({ mid: 5800 + i, id: 8800 + i, fan: 800 + i }));
    const { result, lists } = await rail(tips);
    await act(async () => { await new Promise((r) => setTimeout(r, 120)); });
    lists.clear();
    lists.add(result.current.merged);
    const told = vi.fn();
    window.addEventListener("chatterly:notif-history", told);
    try {
      await act(async () => {
        for (const t of tips) { toast(t.id, t.fan); await Promise.resolve(); }
        await new Promise((r) => setTimeout(r, 120));
      });
    } finally { window.removeEventListener("chatterly:notif-history", told); }
    expect(result.current.merged).toHaveLength(5);
    expect(told).toHaveBeenCalledTimes(1);
    expect(lists.size).toBe(2);
  });
});
