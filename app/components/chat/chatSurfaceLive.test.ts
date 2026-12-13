import { describe, expect, it } from "vitest";

import type { OFChatItem } from "@/lib/relay";
import { sameChatSurfaceRow } from "./chatSurfaceLive";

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
    ["unreadMessagesCount change ignored by ChatSurface", row({ unreadMessagesCount: 0 }), row({ unreadMessagesCount: 3 }), false, true],
  ])("%s", (_name, a, b, needPreview, want) => {
    expect(sameChatSurfaceRow(a, b, needPreview)).toBe(want);
  });
});
