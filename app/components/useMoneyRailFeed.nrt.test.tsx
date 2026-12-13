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
});
