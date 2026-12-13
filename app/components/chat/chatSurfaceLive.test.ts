import { describe, expect, it } from "vitest";

import type { OFChatItem } from "@/lib/relay";
import { makeTestQueryClient } from "@/test-utils";
import { chatsKeyCoversAccount, chatsKeyCoversAnyAccount, findLiveChat, sameChatSurfaceRow } from "./chatSurfaceLive";

const row = (over: Partial<OFChatItem> = {}): OFChatItem => ({
  __accountId: "a1",
  withUser: { id: 42, name: "Fan", username: "fan42", displayName: null, notice: null },
  lastReadMessageId: 100,
  countPinnedMessages: 0,
  canSendMessage: true,
  canNotSendReason: null,
  lastMessage: { id: 101, text: "hi" },
  ...over,
} as unknown as OFChatItem);

describe("sameChatSurfaceRow", () => {
  it.each<[string, OFChatItem | null, OFChatItem | null, boolean, boolean]>([
    ["both null", null, null, false, true],
    ["null to row", null, row(), false, false],
    ["lastMessage bump ignored once thread has messages", row(), row({ lastMessage: { id: 102, text: "sent" } as OFChatItem["lastMessage"] }), false, true],
    ["lastMessage bump detected while loading preview", row(), row({ lastMessage: { id: 102, text: "sent" } as OFChatItem["lastMessage"] }), true, false],
    ["lastReadMessageId change detected", row(), row({ lastReadMessageId: 102 }), false, false],
    ["countPinnedMessages change detected", row(), row({ countPinnedMessages: 1 }), false, false],
    ["canSendMessage change detected", row(), row({ canSendMessage: false }), false, false],
    ["canNotSendReason change detected", row(), row({ canNotSendReason: "blocked" }), false, false],
    ["withUser displayName change detected", row(), row({ withUser: { ...row().withUser, displayName: "VIP" } }), false, false],
    ["withUser customNickname change detected", row(), row({ withUser: { ...row().withUser, customNickname: "Whale" } }), false, false],
    ["different fanId detected", row(), row({ withUser: { ...row().withUser, id: 99 } }), false, false],
    ["different accountId detected", row(), row({ __accountId: "a2" }), false, false],
    ["tempId settle detected while loading preview", row({ lastMessage: { id: 101, text: "hi", _tempId: -1 } as OFChatItem["lastMessage"] }), row({ lastMessage: { id: 101, text: "hi" } as OFChatItem["lastMessage"] }), true, false],
    ["lastMessage price change detected while loading preview", row({ lastMessage: { id: 101, text: "hi" } as OFChatItem["lastMessage"] }), row({ lastMessage: { id: 101, text: "hi", price: 10 } as OFChatItem["lastMessage"] }), true, false],
    ["lastMessage isTip change detected while loading preview", row({ lastMessage: { id: 101, text: "hi" } as OFChatItem["lastMessage"] }), row({ lastMessage: { id: 101, text: "hi", isTip: true } as OFChatItem["lastMessage"] }), true, false],
    ["lastMessage mediaCount change detected while loading preview", row({ lastMessage: { id: 101, text: "hi", mediaCount: 0 } as OFChatItem["lastMessage"] }), row({ lastMessage: { id: 101, text: "hi", mediaCount: 1 } as OFChatItem["lastMessage"] }), true, false],
    ["lastMessage fromUser change detected while loading preview", row({ lastMessage: { id: 101, text: "hi" } as OFChatItem["lastMessage"] }), row({ lastMessage: { id: 101, text: "hi", fromUser: { id: 42 } } as OFChatItem["lastMessage"] }), true, false],
    ["lastMessage isFree change detected while loading preview", row({ lastMessage: { id: 101, text: "hi", isFree: true } as OFChatItem["lastMessage"] }), row({ lastMessage: { id: 101, text: "hi", isFree: false } as OFChatItem["lastMessage"] }), true, false],
    ["unreadMessagesCount change ignored by ChatSurface", row({ unreadMessagesCount: 0 }), row({ unreadMessagesCount: 3 }), false, true],
  ])("%s", (_name, a, b, needPreview, want) => {
    expect(sameChatSurfaceRow(a, b, needPreview)).toBe(want);
  });
});

describe("chatsKeyCoversAccount", () => {
  it.each<[string, readonly unknown[], string, boolean]>([
    ["matching model key", ["chats", "model", "a1", null], "a1", true],
    ["other model key", ["chats", "model", "a2", null], "a1", false],
    ["cell-mode model key matching", ["chats", "model", "a1,@u:1:2", null], "a1", true],
    ["cell-mode model key other account", ["chats", "model", "a2,@u:1:2", null], "a1", false],
    ["all key containing account", ["chats", "all", "a1,a2", null], "a1", true],
    ["all key excluding account", ["chats", "all", "a2,a3", null], "a1", false],
    ["cell-mode all key containing account", ["chats", "all", "a1,a2,@u:1:2", null], "a1", true],
    ["cell-mode all key excluding account", ["chats", "all", "a2,a3,@u:1:2", null], "a1", false],
    ["bare chats prefix", ["chats"], "a1", true],
    ["non-chats key", ["messages", "a1"], "a1", false],
  ])("%s", (_name, key, acct, want) => {
    expect(chatsKeyCoversAccount(key, acct)).toBe(want);
  });
});

describe("chatsKeyCoversAnyAccount", () => {
  it("matches Cell-mode model and all keys for any tracked account", () => {
    const accounts = new Set(["a1", "a3"]);
    expect(chatsKeyCoversAnyAccount(["chats", "model", "a1,@u:1:2", null], accounts)).toBe(true);
    expect(chatsKeyCoversAnyAccount(["chats", "model", "a2,@u:1:2", null], accounts)).toBe(false);
    expect(chatsKeyCoversAnyAccount(["chats", "all", "a2,a3,@u:1:2", null], accounts)).toBe(true);
    expect(chatsKeyCoversAnyAccount(["chats", "all", "a2,a4,@u:1:2", null], accounts)).toBe(false);
  });
});

describe("findLiveChat", () => {
  it("prefers the freshest cached chats query when copies disagree", () => {
    const qc = makeTestQueryClient();
    qc.setQueryData(
      ["chats", "model", "a1", "unread", null, null, 20],
      { pages: [{ rows: [row({ canSendMessage: false, canNotSendReason: "blocked" })], hasMore: false }], pageParams: [0] },
      { updatedAt: 1_000 },
    );
    qc.setQueryData(
      ["chats", "model", "a1", null, null, null, 20],
      { pages: [{ rows: [row({ canSendMessage: true, canNotSendReason: null })], hasMore: false }], pageParams: [0] },
      { updatedAt: 2_000 },
    );

    expect(findLiveChat(qc, "a1", 42)?.canSendMessage).toBe(true);
  });

  it("prefers a newer filtered page over a stale retained page two after head-page poll", () => {
    const qc = makeTestQueryClient();
    qc.setQueryData(
      ["chats", "model", "a1", null, null, null, 20],
      {
        pages: [
          { rows: [row({ withUser: { ...row().withUser, id: 99 } })], hasMore: true, askedSeq: 50, askedAt: 5_000 },
          { rows: [row({ canSendMessage: false, canNotSendReason: "blocked" })], hasMore: false, askedSeq: 10, askedAt: 1_000 },
        ],
        pageParams: [0, 20],
      },
      { updatedAt: 5_000 },
    );
    qc.setQueryData(
      ["chats", "model", "a1", "unread", null, null, 20],
      {
        pages: [
          { rows: [row({ canSendMessage: true, canNotSendReason: null })], hasMore: false, askedSeq: 30, askedAt: 3_000 },
        ],
        pageParams: [0],
      },
      { updatedAt: 3_000 },
    );

    expect(findLiveChat(qc, "a1", 42)?.canSendMessage).toBe(true);
  });
});
