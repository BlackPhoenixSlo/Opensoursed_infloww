import { describe, expect, it } from "vitest";

import { countsAsUnread, excludedFromBadges, isUnreadChat, nextUnread, owesReply, unreadTargets } from "@/lib/chatUnread";
import type { OFChatItem } from "@/lib/relay";

const row = (withUser: Record<string, unknown>, extra: Record<string, unknown> = {}) =>
  ({ withUser: { id: 1, ...withUser }, hasUnread: true, unreadMessagesCount: 1, ...extra }) as unknown as OFChatItem;

describe("excludedFromBadges / countsAsUnread", () => {
  it.each([
    { case: "badgeExcluded stamp", c: row({ badgeExcluded: true }), excluded: true, counts: false },
    { case: "isRestricted alone", c: row({ isRestricted: true }), excluded: false, counts: true },
    { case: "canSendMessage false without stamp: the app holds no rule",
      c: row({}, { canSendMessage: false, canNotSendReason: "only_friends" }), excluded: false, counts: true },
    { case: "both stamps", c: row({ isRestricted: true, badgeExcluded: true }), excluded: true, counts: false },
    { case: "muted", c: row({}, { isMutedNotifications: true }), excluded: false, counts: false },
    { case: "muted and badgeExcluded", c: row({ badgeExcluded: true }, { isMutedNotifications: true }),
      excluded: true, counts: false },
    { case: "neither", c: row({}), excluded: false, counts: true },
  ])("$case", ({ c, excluded, counts }) => {
    expect(excludedFromBadges(c)).toBe(excluded);
    expect(countsAsUnread(c)).toBe(counts);
  });

  it("a read row never counts", () => {
    expect(countsAsUnread(row({}, { hasUnread: false, unreadMessagesCount: 0 }))).toBe(false);
  });

  it("a muted unread row is still unread for mark-read and sorting", () => {
    expect(isUnreadChat(row({}, { isMutedNotifications: true }))).toBe(true);
  });
});

describe("owesReply (the Relay's amber_count rule)", () => {
  const ME = 999;
  const chat = (extra: Record<string, unknown> = {}, from: number = 5) =>
    ({ withUser: { id: 5 }, hasUnread: false, unreadMessagesCount: 0, isMutedNotifications: false,
      lastMessage: { fromUser: { id: from } }, ...extra }) as unknown as OFChatItem;
  it.each([
    { case: "read, Fan spoke last", c: chat(), owed: true },
    { case: "unread Fan-last: red, never amber", c: chat({ unreadMessagesCount: 2 }), owed: false },
    { case: "hasUnread alone", c: chat({ hasUnread: true }), owed: false },
    { case: "Creator spoke last", c: chat({}, ME), owed: false },
    { case: "no last message", c: chat({ lastMessage: null }), owed: false },
    { case: "muted", c: chat({ isMutedNotifications: true }), owed: false },
    { case: "mute field absent", c: chat({ isMutedNotifications: undefined }), owed: true },
    { case: "badge-excluded", c: chat({ withUser: { id: 5, badgeExcluded: true } }), owed: false },
  ])("$case", ({ c, owed }) => {
    expect(owesReply(c, String(ME))).toBe(owed);
  });
});

describe("nextUnread", () => {
  const chat = (aid: string | undefined, fan: number, extra: Record<string, unknown> = {}) =>
    ({ __accountId: aid, withUser: { id: fan }, unreadMessagesCount: 1, ...extra }) as unknown as OFChatItem;
  const read = { unreadMessagesCount: 0, hasUnread: false };

  it.each([
    { case: "first unread in list order", rows: [chat("a", 1, read), chat("a", 2), chat("a", 3)], open: null, fan: 2 },
    { case: "skips the open chat", rows: [chat("a", 1), chat("a", 2)], open: { accountId: "a", fanId: "1" }, fan: 2 },
    { case: "same fan id on another Creator is not the open chat",
      rows: [chat("b", 1), chat("a", 2)], open: { accountId: "a", fanId: 1 }, fan: 1 },
    { case: "skips badge-excluded and account-less rows",
      rows: [chat("a", 1, { withUser: { id: 1, badgeExcluded: true } }), chat(undefined, 2), chat("a", 3)], open: null, fan: 3 },
    { case: "muted unread still counts", rows: [chat("a", 4, { isMutedNotifications: true })], open: null, fan: 4 },
    { case: "nothing unread", rows: [chat("a", 1, read)], open: null, fan: null },
    { case: "only the open chat is unread", rows: [chat("a", 1)], open: { accountId: "a", fanId: 1 }, fan: null },
  ])("$case", ({ rows, open, fan }) => {
    const next = nextUnread(rows, open);
    expect(next?.fanId ?? null).toBe(fan);
    if (next) expect(next.chat.withUser.id).toBe(fan);
  });

  it("unreadTargets: every unread, badge-counted, Creator-tagged row in list order, open chat included", () => {
    const rows = [chat("a", 1), chat("a", 2, read), chat(undefined, 3), chat("b", 4, { withUser: { id: 4, badgeExcluded: true } }), chat("b", 5)];
    expect([...unreadTargets(rows)].map((t) => [t.accountId, t.fanId])).toEqual([["a", 1], ["b", 5]]);
  });
});
