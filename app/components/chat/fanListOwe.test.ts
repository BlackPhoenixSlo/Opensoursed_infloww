import { describe, expect, it } from "vitest";

import { owesReply } from "@/lib/chatUnread";
import type { OFChatItem } from "@/lib/relay";
import { mergeOwed } from "./fanListOwe";

type Row = { fan: number; acct?: string; owed: boolean; src: "live" | "db" };
const row = ({ fan, acct = "7", owed, src }: Row) => ({
  withUser: { id: fan },
  lastMessage: { id: fan, text: src, fromUser: { id: owed ? fan : Number(acct) } },
  hasUnread: false,
  unreadMessagesCount: 0,
  __accountId: acct,
}) as unknown as OFChatItem;
const live = (fan: number, owed: boolean, acct?: string) => row({ fan, acct, owed, src: "live" });
const db = (fan: number, acct?: string) => row({ fan, acct, owed: true, src: "db" });
const owes = (c: OFChatItem) => owesReply(c, c.__accountId);
const acct = (c: OFChatItem) => c.__accountId ?? "";
const shown = (rows: OFChatItem[]) => rows.map((c) => `${c.__accountId}:${c.withUser.id}:${c.lastMessage?.text}`);

describe("mergeOwed", () => {
  it.each<[string, OFChatItem[], OFChatItem[], string[]]>([
    ["live owed twin wins", [live(1, true)], [db(1)], ["7:1:live"]],
    ["live not-owed drops DB row", [live(1, false)], [db(1)], []],
    ["DB row beyond the scan stays", [live(1, true), live(2, false)], [db(1), db(3)], ["7:1:live", "7:3:db"]],
    ["empty live shows every DB row", [], [db(1), db(2)], ["7:1:db", "7:2:db"]],
    ["no DB rows keeps live owed only", [live(1, true), live(2, false)], [], ["7:1:live"]],
    ["DB row no longer owed (our reply patched in) leaves", [], [row({ fan: 1, owed: false, src: "db" })], []],
    ["same fan on another Creator is not a twin", [live(1, false, "8")], [db(1)], ["7:1:db"]],
  ])("%s", (_name, l, d, want) => {
    expect(shown(mergeOwed(l, d, owes, acct))).toEqual(want);
  });

  it("matches live rows without __accountId through accountOf", () => {
    const bare = { ...live(1, false), __accountId: undefined } as OFChatItem;
    expect(mergeOwed([bare], [db(1)], () => true, (c) => c.__accountId ?? "7")).toEqual([bare]);
  });
});

describe("mergeOwed identity", () => {
  it("keeps live rows as the same objects, so FanList can tell live rows from DB rows", () => {
    const l = live(1, true);
    const merged = mergeOwed([l], [db(2)], owes, acct);
    expect(merged[0]).toBe(l);
    expect(merged.filter((c) => c === l)).toHaveLength(1);
  });
});
