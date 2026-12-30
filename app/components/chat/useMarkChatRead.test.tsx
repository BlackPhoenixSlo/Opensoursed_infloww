import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider, type InfiniteData } from "@tanstack/react-query";

vi.mock("@/lib/relay", () => ({ relay: { post: vi.fn(async () => ({ cleared: true })) } }));
const owner = vi.hoisted(() => ({ value: null as null | { user: { user_id: string } | null; loading?: boolean } }));
vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/UserContext")>()),
  useOptionalUser: () => owner.value,
}));

import { relay, type OFChatItem } from "@/lib/relay";
import { commitChatPages } from "@/lib/chatsCache";
import { shareChatPages } from "@/hooks/useChatList";
import { flipCachedReadState } from "@/hooks/useAccountStateEvents";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { patchChatListAfterSend } from "@/hooks/useSendMessage";
import { MARK_MAX_AGE_MS, useMarkChatRead } from "./useMarkChatRead";
import { createPressHold } from "./pressHold";
import { accountInlineUrl, ROSTER_COUNTS_PATH, threadHeadPath } from "@/lib/bootPaths";
import { inlineKey, resetInline, seedInline, takeInline } from "@/lib/inlineBoot";

type Page = { rows: OFChatItem[]; hasMore: boolean };
const KEY = ["chats", "model", "acct-a", null, null, null, 25];
const unread = { __accountId: "acct-a", withUser: { id: 7 }, hasUnread: true, unreadMessagesCount: 2 } as unknown as OFChatItem;

afterEach(() => { cleanup(); owner.value = null; });

const ACCOUNTS = ["chatter", "self", "accounts"];
const onlyFansClient = (...args: ConstructorParameters<typeof QueryClient>) => {
  const c = new QueryClient(...args);
  c.setQueryData(ACCOUNTS, [{ account_id: "acct-a", platform: "onlyfans" }]);
  return c;
};

describe("useMarkChatRead", () => {
  it("a chat-list refetch in flight lands, and its older rows do not bring the blue dot back", async () => {
    const client = onlyFansClient({ defaultOptions: { queries: { retry: false } } });
    let answer: ((p: Page) => void) | null = null;
    const opts = {
      queryKey: KEY,
      initialPageParam: 0,
      getNextPageParam: () => undefined,
      queryFn: () => (answer ? new Promise<Page>((r) => { answer = r; }) : Promise.resolve({ rows: [unread], hasMore: false })),
      structuralSharing: commitChatPages(client, KEY, shareChatPages),
    };
    await client.fetchInfiniteQuery(opts);
    answer = () => {};
    void client.refetchQueries({ queryKey: KEY });
    await waitFor(() => expect(client.getQueryState(KEY)?.fetchStatus).toBe("fetching"));

    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper });
    const row = () => client.getQueryData<InfiniteData<Page>>(KEY)!.pages[0].rows[0];
    await waitFor(() => expect(row().hasUnread).toBe(false));

    (answer as (p: Page) => void)({ rows: [unread], hasMore: false });
    await new Promise((r) => setTimeout(r, 20));
    expect(row().hasUnread).toBe(false);
    expect(row().unreadMessagesCount).toBe(0);
    expect(client.getQueryState(KEY)?.fetchStatus).toBe("idle");
  });

  it.each([true, false, undefined])("OF refusal restores unread when hasUnread is %s", async (hasUnread) => {
    const client = onlyFansClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(KEY, { pages: [{ rows: [{ ...unread, hasUnread }], hasMore: false }], pageParams: [0] });
    (relay.post as unknown as ReturnType<typeof vi.fn>).mockImplementation(async (path: string) => {
      if (path.endsWith("/mark-as-read")) throw Object.assign(new Error("relay 502"), { status: 502 });
      return { cleared: true };
    });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper });
    const row = () => client.getQueryData<InfiniteData<Page>>(KEY)!.pages[0].rows[0];
    await waitFor(() => expect(row().unreadMessagesCount).toBe(1));
    expect(row().hasUnread).toBe(true);
    expect(relay.post).toHaveBeenCalledWith("/api/of/v2/chats/7/mark-as-read", undefined, { accountId: "acct-a" });
  });

  it("a later read flip supersedes a failed optimistic read", async () => {
    const client = onlyFansClient();
    client.setQueryData(KEY, { pages: [{ rows: [unread], hasMore: false }], pageParams: [0] });
    let refuse!: (err: Error) => void;
    (relay.post as unknown as ReturnType<typeof vi.fn>).mockImplementation((path: string) =>
      path.endsWith("/mark-as-read") ? new Promise((_ok, reject) => { refuse = reject; }) : Promise.resolve({}),
    );
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper });
    const row = () => client.getQueryData<InfiniteData<Page>>(KEY)!.pages[0].rows[0];
    expect(row().unreadMessagesCount).toBe(0);
    await act(async () => {});
    flipCachedReadState(client, "acct-a", { fanId: 7, unread: false, at: null });
    refuse(new Error("relay 502"));
    await Promise.resolve();
    expect(row().unreadMessagesCount).toBe(0);
  });

  it.each([["privacy", false], ["onlyfans", true]])("a %s Creator's open marks read on the platform: %s", async (platform, onPlatform) => {
    const client = new QueryClient();
    client.setQueryData(ACCOUNTS, [{ account_id: "acct-p", platform }]);
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockResolvedValue({});
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useMarkChatRead({ accountId: "acct-p", fanId: 9, markRead: "onOpen", platformReady: true }), { wrapper });
    await act(async () => {});
    const paths = post.mock.calls.map(([p]) => p);
    expect(paths).toContain("/admin/messages/acct-p/9/mark-read");
    expect(paths.includes("/api/of/v2/chats/9/mark-as-read")).toBe(onPlatform);
  });

  it.each([["privacy", false], ["onlyfans", true]])("an open before the accounts list lands: %s reads on the platform once it lands: %s", async (platform, onPlatform) => {
    const client = new QueryClient();
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockResolvedValue({});
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useMarkChatRead({ accountId: "acct-p", fanId: 9, markRead: "onOpen", platformReady: true }), { wrapper });
    const paths = () => post.mock.calls.map(([p]) => p);
    expect(paths()).toEqual(["/admin/messages/acct-p/9/mark-read"]);
    act(() => client.setQueryData(ACCOUNTS, [{ account_id: "acct-p", platform }]));
    await waitFor(() => expect(paths().includes("/api/of/v2/chats/9/mark-as-read")).toBe(onPlatform));
    expect(paths()).toHaveLength(onPlatform ? 2 : 1);
  });

  it.each([["onlyfans", ["9", "11"]], ["privacy", ["9"]]])("chat A then another Creator's chat B (%s) open before the accounts list lands: each platform mark fires once it lands", async (bPlatform, marked) => {
    const client = new QueryClient();
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockResolvedValue({});
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const a = renderHook(() => useMarkChatRead({ accountId: "acct-p", fanId: 9, markRead: "onOpen", platformReady: true }), { wrapper });
    a.unmount();
    const b = renderHook(() => useMarkChatRead({ accountId: "acct-q", fanId: 11, markRead: "onOpen", platformReady: true }), { wrapper });
    const ofReads = () => post.mock.calls.filter(([p]) => String(p).endsWith("/mark-as-read")).map(([p]) => String(p).split("/")[5]);
    expect(ofReads()).toEqual([]);
    act(() => client.setQueryData(ACCOUNTS, [{ account_id: "acct-p", platform: "onlyfans" }, { account_id: "acct-q", platform: bPlatform }]));
    await waitFor(() => expect(ofReads()).toEqual(marked));
    b.rerender();
    await new Promise((r) => setTimeout(r, 20));
    expect(ofReads()).toEqual(marked);
  });

  it.each([["onlyfans", 1], ["privacy", 0]])("an owner's roster lands without the Creator, a later refetch adds a %s row: OF mark-as-read fires %s times", async (platform, fired) => {
    owner.value = { user: { user_id: "u1" } };
    const OWNER = ["accounts", "u1"];
    const client = new QueryClient();
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockResolvedValue({});
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const ofReads = () => post.mock.calls.filter(([p]) => String(p).endsWith("/mark-as-read"));
    const other = { id: "acct-x", platform: "onlyfans" };
    act(() => client.setQueryData(OWNER, { accounts: [other] }));
    const { rerender } = renderHook(() => useMarkChatRead({ accountId: "acct-late", fanId: 5, markRead: "onOpen", platformReady: true }), { wrapper });
    await new Promise((r) => setTimeout(r, 20));
    expect(ofReads()).toEqual([]);
    act(() => client.setQueryData(OWNER, { accounts: [other, { id: "acct-late", platform }] }));
    await new Promise((r) => setTimeout(r, 20));
    act(() => client.setQueryData(OWNER, { accounts: [other, { id: "acct-late", platform }], watchers: [] }));
    rerender();
    await new Promise((r) => setTimeout(r, 20));
    expect(ofReads()).toHaveLength(fired);
  });

  it.each([["just inside", MARK_MAX_AGE_MS - 1, 1], ["past", MARK_MAX_AGE_MS + 1, 0]])("a Creator's row lands %s the queued mark's max age", async (_when, after, fired) => {
    vi.useFakeTimers();
    try {
      const client = new QueryClient();
      const post = relay.post as unknown as ReturnType<typeof vi.fn>;
      post.mockReset();
      post.mockResolvedValue({});
      const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
      renderHook(() => useMarkChatRead({ accountId: "acct-old", fanId: 3, markRead: "onOpen", platformReady: true }), { wrapper });
      await act(async () => { await vi.advanceTimersByTimeAsync(after); });
      act(() => client.setQueryData(ACCOUNTS, [{ account_id: "acct-old", platform: "onlyfans" }]));
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      expect(post.mock.calls.filter(([p]) => String(p).endsWith("/mark-as-read"))).toHaveLength(fired);
    } finally {
      vi.useRealTimers();
    }
  });

  it("no roster row within the max age: warns, keeps the local read, skips the platform mark", async () => {
    vi.useFakeTimers();
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      const client = new QueryClient();
      const key = ["chats", "model", "acct-slow", null, null, null, 25];
      client.setQueryData(key, { pages: [{ rows: [{ ...unread, __accountId: "acct-slow" }], hasMore: false }], pageParams: [0] });
      const post = relay.post as unknown as ReturnType<typeof vi.fn>;
      post.mockReset();
      post.mockResolvedValue({});
      const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
      renderHook(() => useMarkChatRead({ accountId: "acct-slow", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper });
      const row = () => client.getQueryData<InfiniteData<Page>>(key)!.pages[0].rows[0];
      expect(row().hasUnread).toBe(false);
      await act(async () => { await vi.advanceTimersByTimeAsync(MARK_MAX_AGE_MS + 1); });
      expect(row().hasUnread).toBe(false);
      expect(warn).toHaveBeenCalledWith("[mark-as-read] no roster row in time; platform mark skipped", "acct-slow");
      expect(post.mock.calls.filter(([p]) => String(p).endsWith("/mark-as-read"))).toHaveLength(0);
    } finally {
      warn.mockRestore();
      vi.useRealTimers();
    }
  });

  it.each([["after", false], ["before", true]])("an owner's open during boot probing: roster lands %s the user resolves, exactly 1 OF mark-as-read", async (_when, rosterFirst) => {
    owner.value = { user: null, loading: true };
    const OWNER = ["accounts", "u1"];
    const client = new QueryClient();
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockResolvedValue({});
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const ofReads = () => post.mock.calls.filter(([p]) => String(p).endsWith("/mark-as-read"));
    const { rerender } = renderHook(() => useMarkChatRead({ accountId: "acct-o", fanId: 6, markRead: "onOpen", platformReady: true }), { wrapper });
    act(() => client.setQueryData(ACCOUNTS, [{ account_id: "acct-o", platform: "privacy" }]));
    if (rosterFirst) act(() => client.setQueryData(OWNER, { accounts: [{ id: "acct-o", platform: "onlyfans" }] }));
    await new Promise((r) => setTimeout(r, 20));
    expect(ofReads()).toEqual([]);
    owner.value = { user: { user_id: "u1" }, loading: false };
    rerender();
    if (!rosterFirst) act(() => client.setQueryData(OWNER, { accounts: [{ id: "acct-o", platform: "onlyfans" }] }));
    await new Promise((r) => setTimeout(r, 20));
    rerender();
    await new Promise((r) => setTimeout(r, 20));
    expect(ofReads()).toHaveLength(1);
  });

  it("a chatter roster row without a platform key reads as OnlyFans: OF mark-as-read fires", async () => {
    const client = new QueryClient();
    client.setQueryData(ACCOUNTS, [{ account_id: "acct-n" }]);
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockResolvedValue({});
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useMarkChatRead({ accountId: "acct-n", fanId: 4, markRead: "onOpen", platformReady: true }), { wrapper });
    await waitFor(() => expect(post.mock.calls.map(([p]) => p)).toContain("/api/of/v2/chats/4/mark-as-read"));
  });

  it("an open marks the chat read on OF even when the row says read", async () => {
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockImplementation(async () => ({ cleared: false }));
    const client = onlyFansClient();
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper });
    await waitFor(() => expect(post).toHaveBeenCalledWith("/api/of/v2/chats/7/mark-as-read", undefined, { accountId: "acct-a" }));
  });

  it("opening an unread chat leaves roster-counts unchanged; a re-render posts no second pair", async () => {
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockImplementation(async () => ({ cleared: true }));
    const client = onlyFansClient();
    const ROSTER = ["roster-counts", "anon"];
    const counts = { counts: { "acct-a": { unread: 3, owe_reply: 1 } } };
    client.setQueryData(ROSTER, counts);
    const before = client.getQueryState(ROSTER)!.dataUpdatedAt;
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const { rerender } = renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper });
    await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
    rerender();
    rerender();
    await new Promise((r) => setTimeout(r, 20));
    expect(post).toHaveBeenCalledTimes(2);
    expect(client.getQueryData(ROSTER)).toBe(counts);
    expect(client.getQueryState(ROSTER)!.dataUpdatedAt).toBe(before);
  });

  it("a read row stays read when OF refuses the mark-as-read", async () => {
    const client = onlyFansClient({ defaultOptions: { queries: { retry: false } } });
    const read = { ...unread, hasUnread: false, unreadMessagesCount: 0 } as OFChatItem;
    client.setQueryData(KEY, { pages: [{ rows: [read], hasMore: false }], pageParams: [0] });
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    let refused = false;
    post.mockImplementation(async (path: string) => {
      if (path.endsWith("/mark-as-read")) { refused = true; throw Object.assign(new Error("relay 502"), { status: 502 }); }
      return { cleared: false };
    });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper });
    await waitFor(() => expect(refused).toBe(true));
    await new Promise((r) => setTimeout(r, 20));
    const row = client.getQueryData<InfiniteData<Page>>(KEY)!.pages[0].rows[0];
    expect(row.hasUnread).toBe(false);
    expect(row.unreadMessagesCount).toBe(0);
  });

  it("a click and a first send each read the chat on OF, whatever the row says; Focus marks nothing on open", async () => {
    const client = onlyFansClient({ defaultOptions: { queries: { retry: false } } });
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockImplementation(async () => ({ cleared: true }));
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const ofReads = () => post.mock.calls.filter(([p]) => String(p).endsWith("/mark-as-read"));

    const focus = renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "afterFirstSend", platformReady: true }), { wrapper });
    await new Promise((r) => setTimeout(r, 20));
    expect(post).not.toHaveBeenCalled();
    focus.result.current("failed");
    focus.result.current("sent");
    focus.result.current("sent");
    await waitFor(() => expect(ofReads()).toHaveLength(1));

    renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper });
    await waitFor(() => expect(ofReads()).toHaveLength(2));
    expect(post).toHaveBeenCalledWith("/api/of/v2/chats/7/mark-as-read", undefined, { accountId: "acct-a" });
  });

  it.each([
    ["onlyfans", ["/admin/messages/acct-a/7/mark-read", "/api/of/v2/chats/7/mark-as-read"]],
    ["fansly", ["/admin/messages/acct-a/7/mark-read", "/api/of/v2/chats/7/mark-as-read"]],
    ["fanvue", []],
    ["not yet loaded", []],
  ] as const)("a Focus send on a %s Creator posts %j", async (platform, paths) => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    if (platform !== "not yet loaded") client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "acct-a", platform }]);
    client.setQueryData(KEY, { pages: [{ rows: [unread], hasMore: false }], pageParams: [0] });
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockImplementation(async () => ({ cleared: true }));
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;

    const focus = renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "afterFirstSend", platformReady: true }), { wrapper });
    focus.result.current("sent");
    await new Promise((r) => setTimeout(r, 20));
    expect(post.mock.calls.map(([p]) => p)).toEqual(paths);
    const row = client.getQueryData<InfiniteData<Page>>(KEY)!.pages[0].rows[0];
    expect(row.unreadMessagesCount).toBe(paths.length ? 0 : 2);
  });

  it.each([
    ["before", -60_000, 0],
    ["after", 60_000, 2],
  ] as const)("a Fanvue send clears only a badge from %s it, through the send's own list bump", async (_when, offset, left) => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "acct-a", platform: "fanvue" }]);
    const dm = { ...unread, lastMessage: { id: 70, text: "hey", createdAt: new Date(Date.now() + offset).toISOString() } } as OFChatItem;
    client.setQueryData(KEY, { pages: [{ rows: [dm], hasMore: false }], pageParams: [0] });
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;

    patchChatListAfterSend(client, "acct-a", 7, { fromUserId: "acct-a", fromUserName: "", text: "back", mediaCount: 0, price: 0 });
    renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "afterFirstSend", platformReady: true }), { wrapper }).result.current("sent");
    await new Promise((r) => setTimeout(r, 20));
    expect(post).not.toHaveBeenCalled();
    expect(client.getQueryData<InfiniteData<Page>>(KEY)!.pages[0].rows[0].unreadMessagesCount).toBe(left);
  });

  it("defers the platform mark-as-read until platformReady flips while clearing local immediately", async () => {
    const client = onlyFansClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(KEY, { pages: [{ rows: [unread], hasMore: false }], pageParams: [0] });
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockResolvedValue({ cleared: true });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;

    const hook = renderHook(
      ({ ready }: { ready: boolean }) => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: ready }),
      { wrapper, initialProps: { ready: false } },
    );
    await act(async () => {});
    expect(post.mock.calls.map(([p]) => p)).toEqual(["/admin/messages/acct-a/7/mark-read"]);
    expect(client.getQueryData<InfiniteData<Page>>(KEY)!.pages[0].rows[0].hasUnread).toBe(false);

    hook.rerender({ ready: true });
    await waitFor(() => expect(post.mock.calls.map(([p]) => p)).toEqual([
      "/admin/messages/acct-a/7/mark-read",
      "/api/of/v2/chats/7/mark-as-read",
    ]));
  });

  it("switching chats before the thread settles flushes the old chat's mark under its own key and defers the new one", async () => {
    vi.useFakeTimers();
    try {
      const client = onlyFansClient();
      const post = relay.post as unknown as ReturnType<typeof vi.fn>;
      post.mockReset();
      post.mockResolvedValue({ cleared: true });
      const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
      const ofMarks = () => post.mock.calls.map(([p]) => String(p)).filter((p) => p.endsWith("/mark-as-read"));
      const hook = renderHook(
        ({ fanId, ready }: { fanId: number; ready: boolean }) => useMarkChatRead({ accountId: "acct-a", fanId, markRead: "onOpen", platformReady: ready }),
        { wrapper, initialProps: { fanId: 7, ready: false } },
      );
      await act(async () => { await vi.advanceTimersByTimeAsync(100); });
      expect(ofMarks()).toEqual([]);

      hook.rerender({ fanId: 8, ready: false });
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      expect(ofMarks()).toEqual(["/api/of/v2/chats/7/mark-as-read"]);
      expect(post).toHaveBeenCalledWith("/api/of/v2/chats/7/mark-as-read", undefined, { accountId: "acct-a" });

      hook.rerender({ fanId: 8, ready: true });
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      expect(ofMarks()).toEqual(["/api/of/v2/chats/7/mark-as-read", "/api/of/v2/chats/8/mark-as-read"]);
      await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
      expect(ofMarks()).toHaveLength(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it.each([
    ["a held open that unmounts marks nothing", false, []],
    ["a held open marks once on release; unmount still flushes the deferred OF mark", true, [
      "/admin/messages/acct-a/7/mark-read", "/api/of/v2/chats/7/mark-as-read",
    ]],
  ])("%s", async (_n, release, want) => {
    const client = onlyFansClient();
    client.setQueryData(KEY, { pages: [{ rows: [unread], hasMore: false }], pageParams: [0] });
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockResolvedValue({ cleared: true });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const hook = renderHook(
      ({ held }: { held: boolean }) => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: false, held }),
      { wrapper, initialProps: { held: true } },
    );
    await act(async () => {});
    expect(post).not.toHaveBeenCalled();
    expect(client.getQueryData<InfiniteData<Page>>(KEY)!.pages[0].rows[0].hasUnread).toBe(true);
    if (release) {
      hook.rerender({ held: false });
      hook.rerender({ held: false });
      await act(async () => {});
      expect(post.mock.calls.map(([p]) => p)).toEqual(["/admin/messages/acct-a/7/mark-read"]);
    }
    hook.unmount();
    await new Promise((r) => setTimeout(r, 20));
    expect(post.mock.calls.map(([p]) => p)).toEqual(want);
  });

  it("a press hold marks once on release without a re-render", async () => {
    const client = onlyFansClient();
    client.setQueryData(KEY, { pages: [{ rows: [unread], hasMore: false }], pageParams: [0] });
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockResolvedValue({ cleared: true });
    const hold = createPressHold();
    hold.set(true);
    let renders = 0;
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => {
      renders++;
      return useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true, hold });
    }, { wrapper });
    await act(async () => {});
    expect(post).not.toHaveBeenCalled();
    const before = renders;
    await act(async () => { hold.set(false); hold.set(true); hold.set(false); });
    await vi.waitFor(() => expect(post.mock.calls.map(([p]) => p)).toEqual(["/admin/messages/acct-a/7/mark-read", "/api/of/v2/chats/7/mark-as-read"]));
    expect(renders).toBe(before);
  });

  it("the thread never settles: the platform mark fires after 400 ms", async () => {
    vi.useFakeTimers();
    try {
      const client = onlyFansClient();
      const post = relay.post as unknown as ReturnType<typeof vi.fn>;
      post.mockReset();
      post.mockResolvedValue({ cleared: true });
      const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
      const ofMarks = () => post.mock.calls.map(([p]) => String(p)).filter((p) => p.endsWith("/mark-as-read"));
      renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: false }), { wrapper });
      await act(async () => { await vi.advanceTimersByTimeAsync(399); });
      expect(ofMarks()).toEqual([]);
      await act(async () => { await vi.advanceTimersByTimeAsync(1); });
      expect(ofMarks()).toEqual(["/api/of/v2/chats/7/mark-as-read"]);
      await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
      expect(ofMarks()).toHaveLength(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("skips platform mark-as-read when the cached row is already read and live thread confirms no newer fan message", async () => {
    const client = onlyFansClient({ defaultOptions: { queries: { retry: false } } });
    const read = {
      ...unread, hasUnread: false, unreadMessagesCount: 0,
      lastMessage: { id: 500, text: "seen", fromUser: { id: 7 } },
    } as unknown as OFChatItem;
    client.setQueryData(KEY, { pages: [{ rows: [read], hasMore: false }], pageParams: [0] });
    client.setQueryData(["messages", "acct-a", 7], [{ id: 500, text: "seen", fromUser: { id: 7 } }]);
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockResolvedValue({ cleared: false });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper });
    await act(async () => {});
    expect(post.mock.calls.map(([p]) => p)).toEqual(["/admin/messages/acct-a/7/mark-read"]);
  });

  it("still posts platform mark-as-read when a read row is stale and live thread has a newer fan message", async () => {
    const client = onlyFansClient({ defaultOptions: { queries: { retry: false } } });
    const staleRead = {
      ...unread, hasUnread: false, unreadMessagesCount: 0,
      lastMessage: { id: 500, text: "old", fromUser: { id: 7 } },
    } as unknown as OFChatItem;
    client.setQueryData(KEY, { pages: [{ rows: [staleRead], hasMore: false }], pageParams: [0] });
    client.setQueryData(["messages", "acct-a", 7], [
      { id: 500, text: "old", fromUser: { id: 7 } },
      { id: 501, text: "new fan msg", fromUser: { id: 7 } },
    ]);
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockResolvedValue({ cleared: true });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper });
    await waitFor(() => expect(post).toHaveBeenCalledWith("/api/of/v2/chats/7/mark-as-read", undefined, { accountId: "acct-a" }));
  });

  it("still posts platform mark-as-read when the creator replied after a newer unread fan message", async () => {
    const client = onlyFansClient({ defaultOptions: { queries: { retry: false } } });
    const staleRead = {
      ...unread, hasUnread: false, unreadMessagesCount: 0,
      lastMessage: { id: 500, text: "old", fromUser: { id: 7 } },
    } as unknown as OFChatItem;
    client.setQueryData(KEY, { pages: [{ rows: [staleRead], hasMore: false }], pageParams: [0] });
    client.setQueryData(["messages", "acct-a", 7], [
      { id: 500, text: "old", fromUser: { id: 7 } },
      { id: 501, text: "new fan msg", fromUser: { id: 7 } },
      { id: 502, text: "bot reply", fromUser: { id: "acct-a" } },
    ]);
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockResolvedValue({ cleared: true });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper });
    await waitFor(() => expect(post).toHaveBeenCalledWith("/api/of/v2/chats/7/mark-as-read", undefined, { accountId: "acct-a" }));
  });

  it("skips platform mark-as-read when only creator messages follow readLastMessageId", async () => {
    const client = onlyFansClient({ defaultOptions: { queries: { retry: false } } });
    const read = {
      ...unread, hasUnread: false, unreadMessagesCount: 0,
      lastMessage: { id: 500, text: "seen", fromUser: { id: 7 } },
    } as unknown as OFChatItem;
    client.setQueryData(KEY, { pages: [{ rows: [read], hasMore: false }], pageParams: [0] });
    client.setQueryData(["messages", "acct-a", 7], [
      { id: 500, text: "seen", fromUser: { id: 7 } },
      { id: 502, text: "creator follow-up", fromUser: { id: "acct-a" } },
    ]);
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockResolvedValue({ cleared: false });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper });
    await act(async () => {});
    expect(post.mock.calls.map(([p]) => p)).toEqual(["/admin/messages/acct-a/7/mark-read"]);
  });

  it.each([
    ["no list holds counts: the document's unread answer is dropped", false, true],
    ["a mounted list is reading them: its inline answer stays", true, false],
  ])("opening a chat while %s", async (_when, listReading, dropped) => {
    resetInline();
    seedInline({ [ROSTER_COUNTS_PATH]: Promise.resolve({ status: 200, body: "{}" }) });
    const client = onlyFansClient();
    const answer = listReading ? takeInline(ROSTER_COUNTS_PATH) : null;
    if (listReading) void client.fetchQuery({ queryKey: ["roster-counts", "u1"], queryFn: () => new Promise(() => {}) });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper });
    await act(async () => {});
    expect(await (answer ?? takeInline(ROSTER_COUNTS_PATH)) === null).toBe(dropped);
    resetInline();
  });

  it.each([["served from the server's peek read", 1, true], ["read by the browser", 0, false]])("a read row whose fresh head was %s: OF mark-as-read fires %s time(s) over two opens", async (_how, fired, inlined) => {
    resetInline();
    const headKey = accountInlineUrl(threadHeadPath(7, true), "acct-a");
    if (inlined) {
      seedInline({ [inlineKey(headKey)]: Promise.resolve({ status: 200, body: "{\"list\":[]}" }) });
      await takeInline(headKey);
    }
    const client = onlyFansClient({ defaultOptions: { queries: { retry: false } } });
    const read = {
      ...unread, hasUnread: false, unreadMessagesCount: 0,
      lastMessage: { id: 500, text: "seen", fromUser: { id: 7 } },
    } as unknown as OFChatItem;
    client.setQueryData(KEY, { pages: [{ rows: [read], hasMore: false }], pageParams: [0] });
    client.setQueryData(["messages", "acct-a", 7], [{ id: 500, text: "seen", fromUser: { id: 7 } }]);
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockResolvedValue({ cleared: false });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const ofMarks = () => post.mock.calls.filter(([p]) => String(p).endsWith("/mark-as-read"));
    renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper }).unmount();
    await act(async () => {});
    renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper });
    await act(async () => {});
    expect(post.mock.calls.filter(([p]) => String(p).endsWith("/mark-read"))).toHaveLength(2);
    expect(ofMarks()).toHaveLength(fired);
    resetInline();
  });

  it("still posts platform mark-as-read when the cached thread is older than 15 s", async () => {
    const client = onlyFansClient({ defaultOptions: { queries: { retry: false } } });
    const read = {
      ...unread, hasUnread: false, unreadMessagesCount: 0,
      lastMessage: { id: 500, text: "seen", fromUser: { id: 7 } },
    } as unknown as OFChatItem;
    client.setQueryData(KEY, { pages: [{ rows: [read], hasMore: false }], pageParams: [0] });
    client.setQueryData(["messages", "acct-a", 7], [{ id: 500, text: "seen", fromUser: { id: 7 } }], {
      updatedAt: Date.now() - 16_000,
    });
    const post = relay.post as unknown as ReturnType<typeof vi.fn>;
    post.mockReset();
    post.mockResolvedValue({ cleared: false });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    renderHook(() => useMarkChatRead({ accountId: "acct-a", fanId: 7, markRead: "onOpen", platformReady: true }), { wrapper });
    await waitFor(() => expect(post).toHaveBeenCalledWith("/api/of/v2/chats/7/mark-as-read", undefined, { accountId: "acct-a" }));
  });
});
