import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";

import { bumpChatPages, commitChatPages, fanRowMatcher, patchChatCaches, type ChatPages } from "@/lib/chatsCache";
import type { OFChatItem } from "@/lib/relay";

const row = (aid: string, fid: number, msgId: number): OFChatItem => ({
  __accountId: aid,
  withUser: { id: fid, name: `Fan ${fid}` },
  hasUnread: false,
  unreadMessagesCount: 0,
  lastMessage: { id: msgId, text: `m${msgId}`, createdAt: "2026-12-28T10:00:00.000Z", fromUser: { id: fid } },
}) as unknown as OFChatItem;

describe("chatsCache O(1) burst indexing and journal (NRT3)", () => {
  it("incurs 0 QueryCache.findAll scans across a 200-event burst after indexing while keeping replay accurate", () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime: Infinity } } });
    for (let i = 0; i < 600; i++) qc.setQueryData(["of-user", "acc-0", i], { id: i, name: `U${i}` });

    const key = ["chats", "model", "acc-0", null, null, null, 25] as const;
    const init: ChatPages = {
      pages: [
        { rows: Array.from({ length: 25 }, (_, i) => row("acc-0", 100 + i, 1)), hasMore: true },
        { rows: Array.from({ length: 25 }, (_, i) => row("acc-0", 125 + i, 1)), hasMore: false },
      ],
      pageParams: [0, 25],
    };
    qc.setQueryData(key, init);

    patchChatCaches(qc, "acc-0", (d) => d);
    const findAllSpy = vi.spyOn(qc.getQueryCache(), "findAll");

    for (let i = 0; i < 200; i++) {
      const fid = 100 + (i % 50);
      const nextMsgId = 1000 + i;
      patchChatCaches(qc, "acc-0", (data) => {
        const pages = bumpChatPages(data.pages, fanRowMatcher("acc-0", fid), (existing) =>
          existing ? { ...existing, hasUnread: true, lastMessage: { ...existing.lastMessage!, id: nextMsgId } } : null);
        return pages === data.pages ? data : { ...data, pages };
      });
    }

    expect(findAllSpy).toHaveBeenCalledTimes(0);

    const out = qc.getQueryData<ChatPages>(key)!;
    expect(out.pages[0].rows[0].withUser.id).toBe(149);
    expect(out.pages[0].rows[0].lastMessage?.id).toBe(1199);

    const addedKey = ["chats", "model", "acc-1", null, null, null, 25] as const;
    qc.setQueryData(addedKey, { pages: [{ rows: [row("acc-1", 500, 1)], hasMore: false }], pageParams: [0] });
    patchChatCaches(qc, "acc-1", (data) => ({
      ...data,
      pages: bumpChatPages(data.pages, fanRowMatcher("acc-1", 500), (e) => (e ? { ...e, hasUnread: true } : null)),
    }));
    expect((qc.getQueryData<ChatPages>(addedKey)!).pages[0].rows[0].hasUnread).toBe(true);

    const freshSnapshot: ChatPages = {
      pages: [{ rows: [row("acc-1", 500, 1)], hasMore: false }],
      pageParams: [0],
    };
    const committed = commitChatPages(qc, addedKey, (_p, n) => n)(undefined, freshSnapshot) as ChatPages;
    expect(committed.pages[0].rows[0].hasUnread).toBe(true);

    qc.removeQueries({ queryKey: addedKey, exact: true });
    patchChatCaches(qc, "acc-1", (data) => data);
    expect(qc.getQueryData(addedKey)).toBeUndefined();
  });
});
