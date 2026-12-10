import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { dehydrate, hydrate, QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn() } }));
vi.mock("@/lib/events", () => ({ eventBus: { isConnected: () => false, onStateChange: () => () => {} } }));

import { mergeTopPage, prefetchChatMessages, useChatMessages } from "@/hooks/useChatMessages";
import {
  headReplacesSeed, mapRows, partialSeedFits, seedQueryOptions, seedThreadHeads, useChatMessagesLocal,
  useSeedIntoThread, type ThreadHead,
} from "@/hooks/useChatMessagesLocal";
import { snapshotOptions, trimRestored } from "@/lib/persistPolicy";
import { relay, type OFChatItem, type OFMessage } from "@/lib/relay";

const A = "acct1";

function head(id: number | string, at: string, over: Partial<ThreadHead["messages"][number]> = {}) {
  return {
    message_id: id, direction: "in" as const, sender_name: "Fan", body: `m${id}`, media_count: 0, price_cents: 0,
    is_tip: false, is_paid: false, created_at: at, ...over,
  };
}

const chatRow = (fanId: number | string): OFChatItem => ({ withUser: { id: fanId }, __accountId: A }) as OFChatItem;

const wrap = (qc: QueryClient) => function Wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
};

const fresh = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });

type Seed = { messages: ReturnType<typeof head>[]; limit: number; next_before_id: null; partial?: true };
const seedOf = (qc: QueryClient, fanId: number | string) => qc.getQueryData<Seed>(seedQueryOptions(A, fanId).queryKey);

afterEach(() => {
  cleanup();
  (relay.get as Mock).mockReset();
});

describe("headReplacesSeed", () => {
  const older = [head(2, "2026-12-10T10:00:00")];
  const newer = [head(3, "2026-12-10T10:05:00")];
  it.each<[string, Seed | undefined, ReturnType<typeof head>[], boolean]>([
    ["no seed cached", undefined, newer, true],
    ["empty head", undefined, [], false],
    ["full seed cached, never replaced", { messages: older, limit: 30, next_before_id: null }, newer, false],
    ["older partial", { messages: older, limit: 1, next_before_id: null, partial: true }, newer, true],
    ["same partial", { messages: newer, limit: 1, next_before_id: null, partial: true }, newer, false],
    ["newer partial kept against an older head", { messages: newer, limit: 1, next_before_id: null, partial: true }, older, false],
  ])("%s", (_n, prev, rows, want) => {
    expect(headReplacesSeed(prev, rows)).toBe(want);
  });
});

describe("seedThreadHeads", () => {
  it("seeds the seed key under the row's own fan id, as a partial page", () => {
    const qc = fresh();
    const rows = [head(11, "2026-12-10T10:01:00"), head(10, "2026-12-10T10:00:00")];
    seedThreadHeads(qc, A, [chatRow(42), chatRow("7700000000000000001")], [
      { fan_id: 42, messages: rows }, { fan_id: "7700000000000000001", messages: [head(5, "2026-12-10T09:00:00")] },
    ]);
    expect(seedOf(qc, 42)).toEqual({ messages: rows, limit: 2, next_before_id: null, partial: true });
    expect(seedOf(qc, "7700000000000000001")?.messages).toHaveLength(1);
  });

  it("matches a numeric row id to a string head id without forking the key", () => {
    const qc = fresh();
    seedThreadHeads(qc, A, [chatRow(42)], [{ fan_id: "42", messages: [head(1, "2026-12-10T10:00:00")] }]);
    expect(seedOf(qc, 42)?.partial).toBe(true);
    expect(seedOf(qc, "42")).toBeUndefined();
  });

  it("skips fans not in the page and threads already cached", () => {
    const qc = fresh();
    qc.setQueryData<OFMessage[]>(["messages", A, 43], [{ id: 9 } as OFMessage]);
    seedThreadHeads(qc, A, [chatRow(43)], [
      { fan_id: 43, messages: [head(1, "2026-12-10T10:00:00")] }, { fan_id: 99, messages: [head(2, "2026-12-10T10:00:00")] },
    ]);
    expect(seedOf(qc, 43)).toBeUndefined();
    expect(seedOf(qc, 99)).toBeUndefined();
  });

  it("never overwrites a full seed; a newer head replaces an older partial", () => {
    const qc = fresh();
    const full: Seed = { messages: [head(1, "2026-12-10T09:00:00")], limit: 30, next_before_id: null };
    qc.setQueryData(seedQueryOptions(A, 44).queryKey, full);
    seedThreadHeads(qc, A, [chatRow(44), chatRow(45)], [
      { fan_id: 44, messages: [head(2, "2026-12-10T10:00:00")] }, { fan_id: 45, messages: [head(3, "2026-12-10T10:00:00")] },
    ]);
    expect(seedOf(qc, 44)).toBe(full);
    seedThreadHeads(qc, A, [chatRow(45)], [{ fan_id: 45, messages: [head(2, "2026-12-10T09:59:00")] }]);
    expect(seedOf(qc, 45)?.messages.map((m) => m.message_id)).toEqual([3]);
    seedThreadHeads(qc, A, [chatRow(45)], [{ fan_id: 45, messages: [head(4, "2026-12-10T10:02:00")] }]);
    expect(seedOf(qc, 45)?.messages.map((m) => m.message_id)).toEqual([4]);
  });

  it("seeded rows map to the thread shape: oldest first, sides, media count, price", () => {
    const rows = [
      head(12, "2026-12-10T10:02:00", { direction: "out", sender_name: "Me", media_count: 2, price_cents: 1500 }),
      head(11, "2026-12-10T10:01:00", { is_tip: true, price_cents: 500 }),
    ];
    const out = mapRows(rows, A, 42) as (OFMessage & { _side: string })[];
    expect(out.map((m) => [m.id, m._side, m.fromUser.id, m.mediaCount, m.price, m.isTip, m.media])).toEqual([
      [11, "left", 42, 0, 5, true, []],
      [12, "right", A, 2, 15, false, []],
    ]);
    expect(out[0].createdAt).toBe("2026-12-10T10:01:00.000Z");
  });
});

describe("partialSeedFits", () => {
  const rows = [{ id: 5 }, { id: "6" }] as OFMessage[];
  it.each<[string, number | string | null | undefined, boolean]>([
    ["no last message on the row", undefined, true],
    ["row's last message in the seed", 6, true],
    ["row moved past the seed", 7, false],
  ])("%s", (_n, last, want) => expect(partialSeedFits(rows, last)).toBe(want));
});

describe("useChatMessagesLocal with a partial seed", () => {

  it("paints the partial rows at once, then fetches the full seed", async () => {
    const qc = fresh();
    qc.setQueryData(seedQueryOptions(A, 42).queryKey,
      { messages: [head(1, "2026-12-10T10:00:00")], limit: 1, next_before_id: null, partial: true });
    let land: (v: unknown) => void = () => {};
    (relay.get as Mock).mockReturnValue(new Promise((r) => { land = r; }));
    const { result } = renderHook(() => useChatMessagesLocal({ accountId: A, fanId: 42 }), { wrapper: wrap(qc) });
    expect(result.current.rows.map((m) => [m.id, m._head])).toEqual([[1, true]]);
    expect(result.current.partial).toBe(true);
    await waitFor(() => expect(relay.get).toHaveBeenCalledTimes(1));
    land({ messages: [head(2, "2026-12-10T10:01:00"), head(1, "2026-12-10T10:00:00")], limit: 30, next_before_id: null });
    await waitFor(() => expect(result.current.partial).toBe(false));
    expect(result.current.rows.map((m) => [m.id, m._head])).toEqual([[1, undefined], [2, undefined]]);
  });

  it("a full cached seed is not refetched on mount", async () => {
    const qc = fresh();
    qc.setQueryData(seedQueryOptions(A, 42).queryKey,
      { messages: [head(1, "2026-12-10T10:00:00")], limit: 30, next_before_id: null });
    const { result } = renderHook(() => useChatMessagesLocal({ accountId: A, fanId: 42 }), { wrapper: wrap(qc) });
    expect(result.current.rows).toHaveLength(1);
    await new Promise((r) => setTimeout(r, 20));
    expect(relay.get).not.toHaveBeenCalled();
  });
});

const live = (id: number, at: string) =>
  ({ id, text: `m${id}`, fromUser: { id: 42 }, createdAt: at, media: [] }) as unknown as OFMessage;

describe("provisional head rows", () => {
  it("the first live page replaces them: kept rows take the live copy, omitted ones drop", () => {
    const prev = [
      { ...live(10, "2026-12-10T10:00:00.000Z"), _head: true as const },
      { ...live(11, "2026-12-10T10:01:00.000Z"), _head: true as const },
    ];
    const out = mergeTopPage(prev, [live(9, "2026-12-10T09:59:00.000Z"), live(10, "2026-12-10T10:00:00.000Z")]);
    expect(out.map((m) => [m.id, m._head])).toEqual([[9, undefined], [10, undefined]]);
  });

  const open = (qc: QueryClient, fanId: number, lastId: number) => renderHook(() => {
    const seed = useChatMessagesLocal({ accountId: A, fanId });
    useSeedIntoThread(seed, A, fanId, lastId);
    return useChatMessages({ accountId: A, fanId });
  }, { wrapper: wrap(qc) });
  const pending = () => new Promise(() => {});
  const threadGets = (fanId: number) => (relay.get as Mock).mock.calls.map((c) => String(c[0]))
    .filter((u) => u.startsWith(`/api/of/v2/chats/${fanId}/messages`));

  const reload = (before: QueryClient) => {
    const qc = fresh();
    hydrate(qc, JSON.parse(JSON.stringify(dehydrate(before, snapshotOptions(before.getQueryCache(), () => Date.now())))));
    trimRestored(qc);
    return qc;
  };
  const localGets = () => (relay.get as Mock).mock.calls.map((c) => String(c[0])).filter((u) => u.startsWith("/admin/messages/"));

  it.each<[string, number, boolean]>([["live GET first", 46, true], ["full local GET first", 48, false]])(
    "closed mid-open, reloaded through the persist policy, opened (%s): no read before open, live GET fires, the omitted head row goes",
    async (_n, fan, liveFirst) => {
      const before = fresh();
      seedThreadHeads(before, A, [chatRow(fan)], [{ fan_id: fan, messages: [
        head(12, "2026-12-10T10:02:00"), head(11, "2026-12-10T10:01:00"),
      ] }]);
      (relay.get as Mock).mockImplementation(pending);
      const first = open(before, fan, 12);
      await waitFor(() => expect(first.result.current.data?.map((m) => m.id)).toEqual([11, 12]));
      first.unmount();

      const qc = reload(before);
      expect(qc.getQueryData(["messages", A, fan])).toBeUndefined();
      expect(seedOf(qc, fan)?.partial).toBe(true);
      (relay.get as Mock).mockReset();
      await new Promise((r) => setTimeout(r, 20));
      expect(relay.get).not.toHaveBeenCalled();

      let landLive: (v: unknown) => void = () => {};
      let landLocal: (v: unknown) => void = () => {};
      (relay.get as Mock).mockImplementation((url: string) => new Promise((r) => {
        if (url.startsWith(`/api/of/v2/chats/${fan}/messages`)) landLive = r; else landLocal = r;
      }));
      const { result } = open(qc, fan, 12);
      await waitFor(() => expect(result.current.data?.map((m) => [m.id, m._head])).toEqual([[11, true], [12, true]]));
      await waitFor(() => expect(threadGets(fan)).toHaveLength(1));
      expect(threadGets(fan)[0]).not.toContain("peek");
      await waitFor(() => expect(localGets()).toHaveLength(1));
      const liveResp = { list: [live(11, "2026-12-10T10:01:00.000Z")], hasMore: false };
      const localResp = { messages: [head(11, "2026-12-10T10:01:00")], limit: 30, next_before_id: null };
      if (liveFirst) {
        landLive(liveResp);
        await waitFor(() => expect(result.current.data?.map((m) => m.id)).toEqual([11]));
        landLocal(localResp);
      } else {
        landLocal(localResp);
        await waitFor(() => expect(seedOf(qc, fan)?.partial).toBeUndefined());
        landLive(liveResp);
      }
      await waitFor(() => expect(seedOf(qc, fan)?.partial).toBeUndefined());
      await waitFor(() => expect(result.current.data?.map((m) => [m.id, m._head])).toEqual([[11, undefined]]));
    },
  );

  it("a warm GET that landed before the open keeps head rows out of the thread", async () => {
    const qc = fresh();
    (relay.get as Mock).mockImplementation((url: string) => (url.startsWith("/api/of/v2/chats/47/messages")
      ? Promise.resolve({ list: [live(11, "2026-12-10T10:01:00.000Z")], hasMore: false }) : pending()));
    await prefetchChatMessages(qc, A, 47, { yieldOnOpen: false });
    qc.setQueryData(seedQueryOptions(A, 47).queryKey,
      { messages: [head(12, "2026-12-10T10:02:00"), head(11, "2026-12-10T10:01:00")], limit: 2, next_before_id: null, partial: true });
    const { result } = open(qc, 47, 12);
    await new Promise((r) => setTimeout(r, 20));
    expect(result.current.data?.map((m) => m.id)).toEqual([11]);
  });
});
