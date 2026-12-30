import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, cleanup, render, renderHook, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

const relayGet = vi.hoisted(() => vi.fn());
vi.mock("@/lib/relay", () => ({ relay: { get: relayGet } }));

import { KEYS } from "@/hooks/useAccountStateEvents";
import { useRecentChatsLocal } from "@/hooks/useRecentChatsLocal";
import { resyncInvalidate, resyncSkips } from "@/lib/resyncMark";
import type { OFChatItem, OFMessage } from "@/lib/relay";

const STATIC_KEYS: readonly (readonly unknown[])[] = [
  ["messages-local-seed", "acc-0", 1000, 30],
  ["of-online-subscribers", "acc-0"],
  ["of-online-subscribers", "acc-1"],
  ["sensitive-words", "acc-0"],
  ["saved-replies", "acc-0"],
  ["split-inbox", "acc-0"],
  ["account-config", "acc-0"],
  ["of-user", "acc-0", 1000],
];

const LIVE_KEYS: readonly (readonly unknown[])[] = [
  ["messages", "acc-0", 1000],
  ["chats", "model", "acc-0", null, null, null, 25],
  ["chats-local-seed", 100, "acc-0", true],
  ["accounts"],
  ["roster-counts", "u1"],
  ["of-user", "acc-0", 1000, "full"],
  ["saved-replies", "acc-0", "fan-sent", "1000"],
  ["fan-spend", "acc-0", "1000"],
];

afterEach(() => { cleanup(); relayGet.mockReset(); });

describe("resyncInvalidate gap backfill precision (NRT3)", () => {
  it("recovers missed fan messages while skipping static, local-seed, and non-SSE queries", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime: Infinity } } });
    const seedMsg: OFMessage = {
      id: 100, text: "before drop", createdAt: "2026-12-28T10:00:00Z", fromUser: { id: 1000, name: "Fan" }, media: [],
    };
    const missedMsg: OFMessage = {
      id: 101, text: "missed during WS gap", createdAt: "2026-12-28T10:00:15Z", fromUser: { id: 1000, name: "Fan" }, media: [],
    };
    let afterGap = false;
    const refetched: string[] = [];

    for (const key of [...STATIC_KEYS, ...LIVE_KEYS]) qc.setQueryData(key, key[0] === "messages" ? [seedMsg] : { ok: 1 });
    qc.setQueryData(["creator-freshness", "u1"], { "acc-0": { seq: 1 } });
    qc.setQueryData(["roster-bumps"], { pending: {} });
    for (let i = 0; i < 40; i++) qc.setQueryData(["of-user", "acc-0", 2000 + i], { id: 2000 + i, name: `F${i}` });

    function Surface() {
      for (const queryKey of [...STATIC_KEYS, ...LIVE_KEYS]) {
        // eslint-disable-next-line react-hooks/rules-of-hooks
        useQuery({
          queryKey,
          queryFn: async () => {
            refetched.push(queryKey.join(":"));
            if (queryKey[0] === "messages") return afterGap ? [seedMsg, missedMsg] : [seedMsg];
            return { ok: 2 };
          },
          staleTime: Infinity,
        });
      }
      return null;
    }

    render(createElement(QueryClientProvider, { client: qc }, createElement(Surface)));
    refetched.length = 0;
    afterGap = true;

    act(() => { resyncInvalidate(qc); });
    await waitFor(() => expect(qc.getQueryData<OFMessage[]>(["messages", "acc-0", 1000])).toHaveLength(2));

    expect(qc.getQueryData<OFMessage[]>(["messages", "acc-0", 1000])?.map((m) => m.id)).toEqual([100, 101]);
    for (const key of LIVE_KEYS) expect(refetched).toContain(key.join(":"));
    for (const key of STATIC_KEYS) {
      expect(refetched).not.toContain(key.join(":"));
      expect(qc.getQueryState(key)?.isInvalidated).toBe(false);
    }
    expect(qc.getQueryState(["creator-freshness", "u1"])?.isInvalidated).toBe(false);
    expect(qc.getQueryState(["roster-bumps"])?.isInvalidated).toBe(false);
    expect(qc.getQueryState(["of-user", "acc-0", 2005])?.isInvalidated).toBe(false);
  });

  it("refetches a static root whose last read failed, so a relay restart cannot strand it", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime: Infinity } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    let up = false;
    const { result } = renderHook(() => useQuery({
      queryKey: ["split-inbox", "acc-0"],
      queryFn: async () => {
        if (!up) throw new Error("relay restarting");
        return { config: null };
      },
    }), { wrapper });
    await waitFor(() => expect(result.current.isError).toBe(true));

    up = true;
    act(() => { resyncInvalidate(qc); });
    await waitFor(() => expect(result.current.data).toEqual({ config: null }));
  });

  it.each(Object.entries(KEYS))("resync never skips a key the live `%s` event refetches", (_type, keysFor) => {
    const bodies = [{}, { kind: "scheduled_send", status: "error" }, { kind: "full_ai_chat", status: "ok" }];
    const keys = bodies.flatMap((body) => [...keysFor("acc-0", body), ...keysFor(undefined, body)]);
    expect(keys.length).toBeGreaterThan(0);
    expect(keys.filter((key) => resyncSkips(key))).toEqual([]);
  });

  it("still honors an explicit queryKey targeting a skipped root", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime: Infinity } } });
    qc.setQueryData(["split-inbox", "acc-0"], { config: null });

    act(() => { resyncInvalidate(qc, { queryKey: ["split-inbox", "acc-0"] }); });
    expect(qc.getQueryState(["split-inbox", "acc-0"])?.isInvalidated).toBe(true);
  });

  it("refetches the Owe reply list on resync so a fan answered during a gap drops out", async () => {
    const fanRow = (id: number) => ({
      __accountId: "acc-0",
      withUser: { id, name: `Fan ${id}` },
      lastMessage: { id: 500 + id, text: "hey", fromUser: { id }, createdAt: "2026-12-29T10:00:00Z" },
    }) as unknown as OFChatItem;
    let answeredDuringGap = false;
    relayGet.mockImplementation(async (url: string) => {
      if (url.includes("owed=true")) {
        return { list: answeredDuringGap ? [fanRow(2002)] : [fanRow(2001), fanRow(2002)], source: "sqlite" };
      }
      return { list: [], source: "sqlite" };
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    const { result } = renderHook(
      () => useRecentChatsLocal({ enabled: true, owed: true, limit: 100, accountId: "acc-0" }),
      { wrapper },
    );

    await waitFor(() => expect(result.current.rows.map((r) => r.withUser.id)).toEqual([2001, 2002]));
    expect(relayGet).toHaveBeenCalledTimes(1);

    answeredDuringGap = true;
    act(() => { resyncInvalidate(qc); });

    await waitFor(() => expect(result.current.rows.map((r) => r.withUser.id)).toEqual([2002]));
    expect(relayGet).toHaveBeenCalledTimes(2);
  });
});
