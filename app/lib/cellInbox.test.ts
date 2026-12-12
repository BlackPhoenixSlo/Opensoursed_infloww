import { describe, expect, it } from "vitest";

import type { OFChatItem } from "@/lib/relayTypes";
import {
  accountsWithoutToken, actorOfToken, answeredAccounts, bundleChats, cellsReducer, cellToken, compareCellChats, FOLLOW_UP_MS, followUps, greyAccounts, groupByCell, INITIAL_CELLS, loadingAccounts, rereadingAccounts,
  mergeCellRows, spliceHead, tokenOf, type Action, type CellMap, type CellsState,
} from "./cellInbox";

const row = (account: string, fan: string, at?: string): OFChatItem =>
  ({ __accountId: account, withUser: { id: fan }, lastMessage: at ? { createdAt: at } : undefined }) as unknown as OFChatItem;
const keys = (rows: OFChatItem[]) => rows.map((c) => `${c.__accountId}:${c.withUser.id}`);
const run = (actions: Action[], from: CellsState = INITIAL_CELLS) => actions.reduce(cellsReducer, from);
const ask = (cell: string, accounts: string[], scope = "@u:1:1"): Extract<Action, { type: "ask" }> => ({ type: "ask", offset: 0, scope, cell, accounts });

const MAP: CellMap = {
  actor: "chatter:c1", grant_gen: 7, placement_gen: 3, cells: ["s03"],
  accounts: [
    { platform: "onlyfans", account_id: "20", cell: "s03" },
    { platform: "onlyfans", account_id: "10", cell: "s02" },
    { platform: "onlyfans", account_id: "11", cell: "s02" },
  ],
};

describe("compareCellChats", () => {
  it.each<[string, OFChatItem[], string[]]>([
    ["missing time first", [row("1", "5", "2026-11-26T10:00:00Z"), row("1", "6")], ["1:6", "1:5"]],
    ["newest first", [row("1", "5", "2026-11-26T09:00:00Z"), row("2", "6", "2026-11-26T10:00:00Z")], ["2:6", "1:5"]],
    ["time tie → account", [row("20", "1", "2026-11-26T10:00:00Z"), row("3", "1", "2026-11-26T10:00:00Z")], ["3:1", "20:1"]],
    ["time + account tie → fan", [row("3", "100", "2026-11-26T10:00:00Z"), row("3", "99", "2026-11-26T10:00:00Z")],
      ["3:99", "3:100"]],
    ["two missing times → account then fan", [row("2", "1"), row("1", "9"), row("1", "8")], ["1:8", "1:9", "2:1"]],
  ])("%s", (_n, rows, want) => {
    expect(keys([...rows].sort(compareCellChats))).toEqual(want);
    expect(keys([...rows].reverse().sort(compareCellChats))).toEqual(want);
  });
});

describe("mergeCellRows", () => {
  it.each<[string, OFChatItem[][], string[]]>([
    ["same fan on Creators in two Cells → two rows", [[row("10", "7", "2026-11-26T10:00:00Z")],
      [row("20", "7", "2026-11-26T10:00:00Z")]], ["10:7", "20:7"]],
    ["one account:fan twice across answers → one row, first kept", [[row("10", "7", "2026-11-26T10:00:00Z")],
      [row("10", "7", "2026-11-26T08:00:00Z"), row("20", "8", "2026-11-26T09:00:00Z")]], ["10:7", "20:8"]],
    ["empty answers", [[], []], []],
  ])("%s", (_n, lists, want) => {
    const out = mergeCellRows(lists);
    expect(keys(out)).toEqual(want);
    if (want[0] === "10:7" && lists[1].length === 2) expect(out[0].lastMessage?.createdAt).toBe("2026-11-26T10:00:00Z");
  });
});

describe("cellsReducer", () => {
  const late = (cell: string): Action => ({ type: "late", offset: 0, scope: "@u:1:1", cell });
  const up = (cell: string): Extract<Action, { type: "up" }> => ({ type: "up", scope: "@u:1:1", cell });
  it.each<[string, Action[], string[], string[]?]>([
    ["asking greys nothing", [ask("s02", ["10", "11"]), ask("s03", ["20"])], []],
    ["answered ok greys nothing", [ask("s02", ["10"]), { type: "answered", offset: 0, scope: "@u:1:1", cell: "s02", asked: ["10", "11", "12", "20"], failed: [], retryable: [] }], []],
    ["timed out greys only that Cell", [ask("s02", ["10", "11"]), ask("s03", ["20"]),
      { type: "timedOut", offset: 0, scope: "@u:1:1", cell: "s02" }, { type: "answered", offset: 0, scope: "@u:1:1", cell: "s03", asked: ["10", "11", "12", "20"], failed: [], retryable: [] }],
      ["10", "11"]],
    ["failed greys that Cell", [ask("s03", ["20"]), { type: "failed", offset: 0, scope: "@u:1:1", cell: "s03" }], ["20"]],
    ["partial is loading, not grey, while its follow-up is due", [ask("s02", ["10", "11"]),
      { type: "answered", offset: 0, scope: "@u:1:1", cell: "s02", asked: ["11"], failed: [], retryable: ["11"] }], [], ["11"]],
    ["a failed read greys at once; a late one is loading", [ask("s02", ["10", "11", "12"]),
      { type: "answered", offset: 0, scope: "@u:1:1", cell: "s02", asked: ["11", "12"], retryable: ["11"], failed: ["12"] }], ["12"], ["11"]],
    ["terminal partial greys only named accounts", [ask("s02", ["10", "11"]),
      { type: "answered", offset: 0, scope: "@u:1:1", cell: "s02", asked: ["10", "11"], retryable: [], failed: ["11"] }], ["11"]],
    ["past the wait while still asking is loading, not grey", [ask("s02", ["10", "11"]), late("s02")], [], ["10", "11"]],
    ["late then answered clears loading", [ask("s02", ["10"]), late("s02"),
      { type: "answered", offset: 0, scope: "@u:1:1", cell: "s02", asked: ["10", "11", "12", "20"], failed: [], retryable: [] }], []],
    ["late then timed out greys", [ask("s02", ["10"]), late("s02"), { type: "timedOut", offset: 0, scope: "@u:1:1", cell: "s02" }],
      ["10"]],
    ["late after the answer is ignored", [ask("s02", ["10"]),
      { type: "answered", offset: 0, scope: "@u:1:1", cell: "s02", asked: ["10", "11", "12", "20"], failed: [], retryable: [] }, late("s02")], []],
    ["re-ask keeps grey until it answers", [ask("s02", ["10"]), { type: "timedOut", offset: 0, scope: "@u:1:1", cell: "s02" },
      ask("s02", ["10"])], ["10"]],
    ["re-ask past the wait of a down Cell stays grey", [ask("s02", ["10"]), { type: "failed", offset: 0, scope: "@u:1:1", cell: "s02" },
      ask("s02", ["10"]), late("s02")], ["10"]],
    ["recovery clears grey", [ask("s02", ["10"]), { type: "failed", offset: 0, scope: "@u:1:1", cell: "s02" }, ask("s02", ["10"]),
      { type: "answered", offset: 0, scope: "@u:1:1", cell: "s02", asked: ["10", "11", "12", "20"], failed: [], retryable: [] }], []],
    ["Cell back up alone keeps grey until it is asked again", [ask("s02", ["10"]), { type: "failed", offset: 0, scope: "@u:1:1", cell: "s02" },
      up("s02")], ["10"]],
    ["re-ask after the Cell is back up is loading, not grey", [ask("s02", ["10"]), { type: "timedOut", offset: 0, scope: "@u:1:1", cell: "s02" },
      up("s02"), ask("s02", ["10"])], [], ["10"]],
    ["a second re-ask while the first is in flight stays loading", [ask("s02", ["10"]), { type: "failed", offset: 0, scope: "@u:1:1", cell: "s02" },
      up("s02"), ask("s02", ["10"]), ask("s02", ["10"])], [], ["10"]],
    ["re-ask after up that fails again greys", [ask("s02", ["10"]), { type: "failed", offset: 0, scope: "@u:1:1", cell: "s02" },
      up("s02"), ask("s02", ["10"]), { type: "failed", offset: 0, scope: "@u:1:1", cell: "s02" }], ["10"]],
    ["up for another Cell or scope changes nothing", [ask("s02", ["10"]), { type: "failed", offset: 0, scope: "@u:1:1", cell: "s02" },
      up("s03"), { ...up("s02"), scope: "@u:2:1" }, ask("s02", ["10"])], ["10"]],
    ["up for an answered Cell changes nothing", [ask("s02", ["10"]), { type: "answered", offset: 0, scope: "@u:1:1", cell: "s02", asked: ["10"], failed: ["10"], retryable: [] },
      up("s02"), ask("s02", ["10"])], ["10"]],
    ["a new scope drops old Cells", [ask("s02", ["10"]), { type: "failed", offset: 0, scope: "@u:1:1", cell: "s02" },
      ask("s03", ["20"], "@u:2:1")], []],
    ["a stale scope's answer is ignored", [ask("s02", ["10"], "@u:2:1"),
      { type: "failed", offset: 0, scope: "@u:1:1", cell: "s02" }], []],
    ["an answer for a Cell never asked is ignored", [{ type: "failed", offset: 0, scope: "", cell: "s09" }], []],
  ])("%s", (_n, actions, want, loading = []) => {
    const s = run(actions);
    expect([[...greyAccounts(s)].sort(), [...loadingAccounts(s)].sort()]).toEqual([want, loading]);
  });

  const S = "@u:1:1";
  const answered = (partial: string[], refreshing: string[] = [], failed: string[] = []): Extract<Action, { type: "answered" }> =>
    ({ type: "answered", offset: 0, scope: S, cell: "s02", asked: ["10", "11", "12"], retryable: partial, refreshing, failed });
  const followed = (asked: string[], partial: string[], refreshing: string[] = [], failed: string[] = []): Action =>
    ({ type: "followedUp", offset: 0, scope: S, cell: "s02", asked, retryable: partial, refreshing, failed });
  const failed: Action = { type: "followUpFailed", asked: ["10", "11", "12"], offset: 0, scope: S, cell: "s02" };
  const rep = (a: Action | Action[], n: number = FOLLOW_UP_MS.length): Action[] => Array.from({ length: n }).flatMap(() => a);
  const view = (s: CellsState) => ({
    grey: [...greyAccounts(s)].sort(), loading: [...loadingAccounts(s)].sort(), accounts: s.cells.s02?.[0]?.accounts,
    due: followUps(s).map((f) => `${f.cell}:${[...f.accounts].sort()}@${f.delayMs}`),
  });
  it.each<[string, Action[], ReturnType<typeof view>]>([
    ["a partial answer is loading and due at the first follow-up", [ask("s02", ["10", "11", "12"]), answered(["11"])],
      { grey: [], loading: ["11"], accounts: ["10", "11", "12"], due: [`s02:11@${FOLLOW_UP_MS[0]}`] }],
    ["a failed read is grey at once and still followed up", [ask("s02", ["10", "11"]), answered(["11"], [], ["11"])],
      { grey: ["11"], loading: [], accounts: ["10", "11"], due: [`s02:11@${FOLLOW_UP_MS[0]}`] }],
    ["a held (refreshing) answer is loading until its follow-up, never grey", [ask("s02", ["10", "11"]), answered([], ["10"])],
      { grey: [], loading: ["10"], accounts: ["10", "11"], due: [`s02:10@${FOLLOW_UP_MS[0]}`] }],
    ["a held answer whose follow-ups all fail → grey once spent",
      [ask("s02", ["10", "11"]), answered([], ["10"]), ...rep(failed)],
      { grey: ["10"], loading: [], accounts: ["10", "11"], due: [] }],
    ["a follow-up that loads clears it and keeps the Cell's accounts",
      [ask("s02", ["10", "11", "12"]), answered(["11", "12"]), followed(["11", "12"], [])],
      { grey: [], loading: [], accounts: ["10", "11", "12"], due: [] }],
    ["a follow-up answering one of two keeps the other loading and due next",
      [ask("s02", ["10", "11", "12"]), answered(["11", "12"]), followed(["11", "12"], ["12"])],
      { grey: [], loading: ["12"], accounts: ["10", "11", "12"], due: [`s02:12@${FOLLOW_UP_MS[1]}`] }],
    ["a follow-up whose read fails greys only that account",
      [ask("s02", ["10", "11", "12"]), answered(["11", "12"]), followed(["11", "12"], ["11", "12"], [], ["12"])],
      { grey: ["12"], loading: ["11"], accounts: ["10", "11", "12"], due: [`s02:11,12@${FOLLOW_UP_MS[1]}`] }],
    ["a follow-up that loads a failed read clears its grey",
      [ask("s02", ["10", "11"]), answered(["11"], [], ["11"]), followed(["11"], [])],
      { grey: [], loading: [], accounts: ["10", "11"], due: [] }],
    ["a follow-up never touches an account it did not ask",
      [ask("s02", ["10", "11"]), answered(["11"]), followed(["11"], ["10", "11"])],
      { grey: [], loading: ["11"], accounts: ["10", "11"], due: [`s02:11@${FOLLOW_UP_MS[1]}`] }],
    ["a failed follow-up keeps loading and backs off", [ask("s02", ["10", "11"]), answered(["11"]), failed],
      { grey: [], loading: ["11"], accounts: ["10", "11"], due: [`s02:11@${FOLLOW_UP_MS[1]}`] }],
    ["follow-ups run out → grey",
      [ask("s02", ["10", "11"]), answered(["11"]), followed(["11"], ["11"]), failed, ...rep(followed(["11"], ["11"]), FOLLOW_UP_MS.length - 2)],
      { grey: ["11"], loading: [], accounts: ["10", "11"], due: [] }],
    ["follow-ups run out, then a full ask still late → still grey, no more follow-ups",
      [ask("s02", ["10", "11"]), answered(["11"]), ...rep(followed(["11"], ["11"])),
        ask("s02", ["10", "11"]), answered(["11"])],
      { grey: ["11"], loading: [], accounts: ["10", "11"], due: [] }],
    ["a terminal answer cannot reset a spent budget",
      [ask("s02", ["10", "11"]), answered(["11"]), ...rep(failed), ask("s02", ["10", "11"]),
        answered([], [], ["11"]), ask("s02", ["10", "11"]), answered(["11"])],
      { grey: ["11"], loading: [], accounts: ["10", "11"], due: [] }],
    ["follow-ups run out, then it loads → cleared", [ask("s02", ["10", "11"]), answered(["11"]), ...rep(failed),
      ask("s02", ["10", "11"]), answered([])],
      { grey: [], loading: [], accounts: ["10", "11"], due: [] }],
    ["follow-ups run out, then a follow-up loads it → cleared", [ask("s02", ["10", "11"]), answered(["11"]), ...rep(failed), ask("s02", ["10", "11"]), answered(["11"]), followed(["11"], [])],
      { grey: [], loading: [], accounts: ["10", "11"], due: [] }],
    ["follow-ups run out, then an explicit Retry → loading again", [ask("s02", ["10", "11"]), answered(["11"]), ...rep(failed), { type: "ask", offset: 0, scope: S, cell: "s02", accounts: ["10", "11"], retry: true }],
      { grey: [], loading: ["11"], accounts: ["10", "11"], due: [] }],
    ["a subset ask cannot clear another Creator's retry",
      [ask("s02", ["10", "11"]), answered(["11"]), ask("s02", ["10"]), { ...answered([]), asked: ["10"] }],
      { grey: [], loading: ["11"], accounts: ["10", "11"], due: [`s02:11@${FOLLOW_UP_MS[0]}`] }],
    ["an explicit full retry resets the follow-ups", [ask("s02", ["10", "11"]), answered(["11"]), ...rep(failed),
      { ...ask("s02", ["10", "11"]), retry: true }, answered(["11"])],
      { grey: [], loading: ["11"], accounts: ["10", "11"], due: [`s02:11@${FOLLOW_UP_MS[0]}`] }],
    ["a re-ask still late spends a follow-up", [ask("s02", ["10", "11"]), answered(["11"]), ask("s02", ["10", "11"]),
      answered(["11"])],
      { grey: [], loading: ["11"], accounts: ["10", "11"], due: [`s02:11@${FOLLOW_UP_MS[1]}`] }],
    ["re-asks alone run the budget out → grey", [ask("s02", ["10", "11"]), answered(["11"]),
      ...rep([ask("s02", ["10", "11"]), answered(["11"])])],
      { grey: ["11"], loading: [], accounts: ["10", "11"], due: [] }],
    ["a failed read stays grey past the wait of a re-ask", [ask("s02", ["10", "11"]), answered(["11"], [], ["11"]),
      ask("s02", ["10", "11"]), { type: "late", offset: 0, scope: S, cell: "s02" }],
      { grey: ["11"], loading: ["10"], accounts: ["10", "11"], due: [] }],
    ["a failed read then a late answer with tries left → loading", [ask("s02", ["10", "11"]), answered(["11"], [], ["11"]),
      ask("s02", ["10", "11"]), answered(["11"])],
      { grey: [], loading: ["11"], accounts: ["10", "11"], due: [`s02:11@${FOLLOW_UP_MS[1]}`] }],
    ["a failed read then a late follow-up with tries left → loading", [ask("s02", ["10", "11"]), answered(["11"], [], ["11"]),
      followed(["11"], ["11"])],
      { grey: [], loading: ["11"], accounts: ["10", "11"], due: [`s02:11@${FOLLOW_UP_MS[1]}`] }],
    ["each Creator gets its own follow-ups: a head poll missing both greys only the spent one",
      [ask("s02", ["10", "11", "12"]), answered(["11"]), ...rep(followed(["11"], ["11"]), FOLLOW_UP_MS.length - 1),
        ask("s02", ["10", "11", "12"]), answered(["11", "12"])],
      { grey: ["11"], loading: ["12"], accounts: ["10", "11", "12"], due: [`s02:12@${FOLLOW_UP_MS[0]}`] }],
    ["held rows on every follow-up → grey once spent", [ask("s02", ["10", "11"]), answered([], ["10"]),
      ...rep(followed(["10"], [], ["10"]))],
      { grey: ["10"], loading: [], accounts: ["10", "11"], due: [] }],
    ["nothing is due while a full ask is in flight; partial stays loading",
      [ask("s02", ["10", "11"]), answered(["11"]), ask("s02", ["10", "11"])],
      { grey: [], loading: ["11"], accounts: ["10", "11"], due: [] }],
    ["a failed read stays grey while a full ask is in flight",
      [ask("s02", ["10", "11"]), answered(["11"], [], ["11"]), ask("s02", ["10", "11"])],
      { grey: ["11"], loading: [], accounts: ["10", "11"], due: [] }],
    ["a timed-out Cell has no follow-up (the probe owns it)", [ask("s02", ["10", "11"]), answered(["11"]),
      { type: "timedOut", offset: 0, scope: S, cell: "s02" }], { grey: ["10", "11"], loading: [], accounts: ["10", "11"], due: [] }],
    ["a follow-up after the Cell timed out is ignored", [ask("s02", ["10", "11"]),
      { type: "timedOut", offset: 0, scope: S, cell: "s02" }, followed(["10", "11"], [])],
      { grey: ["10", "11"], loading: [], accounts: ["10", "11"], due: [] }],
  ])("follow-up: %s", (_n, actions, want) => {
    expect(view(run(actions))).toEqual(want);
  });

  it.each<[string, Action[], string[]]>([
    ["asking only → none", [ask("s02", ["10", "11"])], []],
    ["clean answer → its accounts", [ask("s02", ["10", "11"]), answered([])], ["10", "11"]],
    ["failed and late accounts are not clean", [ask("s02", ["10", "11", "12"]), answered(["11"], [], ["12"])], ["10"]],
    ["a held answer is not clean", [ask("s02", ["10", "11"]), answered([], ["10"])], ["11"]],
    ["a down Cell is not clean", [ask("s02", ["10"]), { type: "failed", offset: 0, scope: S, cell: "s02" }], []],
    ["a re-ask keeps the last clean answer", [ask("s02", ["10", "11"]), answered([]), ask("s02", ["10", "11"])], ["10", "11"]],
    ["another page's answer does not count", [{ ...ask("s02", ["10"]), offset: 25 }, { ...answered([]), offset: 25 }], []],
  ])("answeredAccounts: %s", (_n, actions, want) => {
    expect([...answeredAccounts(run(actions), 0)].sort()).toEqual(want);
  });

  it("keeps each page's warning and retry budget separate", () => {
    const s = run([ask("s02", ["10", "11"]), answered(["11"]), failed, failed,
      { ...ask("s02", ["10", "11"]), offset: 25 }, { ...answered([], ["11"]), offset: 25 }]);
    expect(followUps(s).map(({ offset, accounts, delayMs }) => [offset, accounts, delayMs])).toEqual([
      [0, ["11"], FOLLOW_UP_MS[2]], [25, ["11"], FOLLOW_UP_MS[0]],
    ]);
    const next = cellsReducer(s, { ...answered([]), offset: 25 });
    expect([...loadingAccounts(next, 0)]).toEqual(["11"]);
    expect([...loadingAccounts(next, 25)]).toEqual([]);
  });

  it("only Creators answered from a restored window count as re-read; deadline and 429 retries do not", () => {
    const s = run([ask("s02", ["10", "11", "12"]),
      { type: "answered", offset: 0, scope: S, cell: "s02", asked: ["10", "11", "12"], failed: [], retryable: ["11", "12"], refreshing: ["10"] }]);
    expect([[...loadingAccounts(s)].sort(), [...rereadingAccounts(s)]]).toEqual([["10", "11", "12"], ["10"]]);
    const next = cellsReducer(s, { type: "followedUp", offset: 0, scope: S, cell: "s02", asked: ["10"], failed: [], retryable: ["10"] });
    expect([[...loadingAccounts(next)].sort(), [...rereadingAccounts(next)]]).toEqual([["10", "11", "12"], []]);
  });

  it("a follow-up for another scope keeps the same state object", () => {
    const s = run([ask("s02", ["10", "11"]), answered(["11"])]);
    expect(cellsReducer(s, { type: "followedUp", offset: 0, scope: "@other", cell: "s02", asked: ["11"], failed: [], retryable: [] })).toBe(s);
    expect(cellsReducer(s, { type: "followUpFailed", asked: ["10", "11", "12"], offset: 0, scope: "@other", cell: "s02" })).toBe(s);
  });

  it("an ignored action keeps the same state object", () => {
    const s = run([ask("s02", ["10"])]);
    expect(cellsReducer(s, { type: "answered", offset: 0, scope: "@other", cell: "s02", asked: ["10", "11", "12", "20"], failed: [], retryable: [] })).toBe(s);
  });
});

describe("plan", () => {
  it("groups granted accounts by Cell and drops ungranted ones", () => {
    expect(groupByCell(["20", "10", "11", "99"], MAP)).toEqual([["s02", ["10", "11"]], ["s03", ["20"]]]);
  });

  it("token carries actor, grant generation and Placement generation", () => {
    expect(cellToken(MAP)).toBe("@chatter:c1:7:3");
    expect(tokenOf("10,11,@chatter:c1:7:3")).toBe("@chatter:c1:7:3");
    expect(tokenOf("10,11")).toBe("");
    expect(cellToken({ ...MAP, grant_gen: 8 })).not.toBe(cellToken(MAP));
    expect(cellToken({ ...MAP, placement_gen: 4 })).not.toBe(cellToken(MAP));
    expect(actorOfToken("10,11,@chatter:c1:7:3")).toBe("@chatter:c1");
    expect(actorOfToken("10,@owner:1:")).toBe("@owner");
    expect(actorOfToken("10,11")).toBe("");
    expect(accountsWithoutToken("10,@chatter:c1:7:3")).toBe("10");
    expect(accountsWithoutToken("10,11,@chatter:c1:7:3")).toBe("10,11");
    expect(accountsWithoutToken("10,11")).toBe("10,11");
  });
});

describe("bundleChats", () => {
  it("splits chats answers, refusals and partial", () => {
    const got = bundleChats({
      answers: [
        { accountId: null, read: "accounts", body: {} },
        { accountId: "10", read: "notificationCounts", body: {} },
        { accountId: "10", read: "chats", body: { list: [], hasMore: false } },
        { accountId: "11", read: "chats", status: 504, detail: { upstream_status: "bundle_deadline" } },
        { accountId: "12", read: "*", status: 404, detail: "Bundle does not include this Creator" },
        { accountId: "13", read: "chats", status: 404, detail: { error: "unknown_account", message: "Unknown account_id '13'" } },
        { accountId: "14", read: "chats", status: 404, detail: "Not Found" },
      ],
      partial: ["onlyfans:11", "onlyfans:12"],
    });
    expect(got).toEqual({ chats: [{ accountId: "10", body: { list: [], hasMore: false } }], failed: ["11", "12", "13", "14"],
      retryable: ["11"], expired: [], partial: ["11", "12"], refreshing: [], gone: ["13"], unsupported: ["12"] });
  });

  it.each<[string, unknown[], string[], string[], string[]]>([
    ["counts late, chats on time → not partial",
      [{ accountId: "10", read: "notificationCounts", status: 504, detail: { upstream_status: "bundle_deadline" } },
        { accountId: "10", read: "chats", body: { list: [] } }], [], [], []],
    ["chats late → partial", [{ accountId: "10", read: "notificationCounts", body: {} },
      { accountId: "10", read: "chats", status: 504, detail: { upstream_status: "bundle_deadline" } }], ["10"], ["10"], []],
    ["chats held while OF is late → rows, refreshing, not partial",
      [{ accountId: "10", read: "chats", body: { list: [] }, refreshing: true }], [], [], ["10"]],
    ["both late → partial", [{ accountId: "10", read: "notificationCounts", status: 504, detail: {} },
      { accountId: "10", read: "chats", status: 504, detail: {} }], ["10"], ["10"], []],
  ])("%s", (_n, answers, partial, failed, refreshing) => {
    const got = bundleChats({ answers, partial: ["onlyfans:10"] });
    expect([got.partial, got.failed, got.refreshing]).toEqual([partial, failed, refreshing]);
  });

  it("retries deadlines and held pages but skips an expired session", () => {
    const got = bundleChats({ answers: [
      { accountId: "10", read: "chats", status: 502, detail: { upstream_status: 401 } },
      { accountId: "11", read: "chats", status: 504, detail: { upstream_status: "bundle_deadline" } },
      { accountId: "12", read: "chats", body: { list: [] }, refreshing: true },
      { accountId: "13", read: "chats", status: 503, detail: { upstream_status: 429 } },
      { accountId: "14", read: "chats", status: 429, detail: "rate limited" },
    ] });
    expect(got.retryable).toEqual(["11", "13", "14"]);
    expect(got.expired).toEqual(["10"]);
    expect(got.refreshing).toEqual(["12"]);
  });

  it("a junk body is no rows, nothing failed", () => {
    expect(bundleChats(null)).toEqual({ chats: [], failed: [], retryable: [], expired: [], partial: [], refreshing: [], gone: [], unsupported: [] });
  });
});

describe("spliceHead", () => {
  const page0 = {
    rows: [row("10", "1", "2026-11-26T10:00:00Z"), row("20", "2", "2026-11-26T09:00:00Z"), row("20", "3", "2026-11-26T08:00:00Z")],
    hasMore: true, moreAccounts: ["10", "20"], scanned: 3, partial: true, missing: ["20"], askedSeq: 4,
  };
  it("replaces only the down Creators' rows, keeps the rest and the page stamps", () => {
    const head = { rows: [row("20", "9", "2026-11-26T11:00:00Z")], hasMore: false, moreAccounts: [], scanned: 1 };
    const out = spliceHead(page0, head, new Set(["20"]));
    expect(keys(out.rows)).toEqual(["20:9", "10:1"]);
    expect(out.moreAccounts).toEqual(["10"]);
    expect(out.hasMore).toBe(true);
    expect(out.partial).toBeUndefined();
    expect(out.missing).toBeUndefined();
    expect(out.askedSeq).toBe(4);
  });
  it("a still-failing Cell stays missing and keeps its last rows", () => {
    const head = { rows: [], hasMore: false, moreAccounts: [], scanned: 0, partial: true, missing: ["20"] };
    const out = spliceHead(page0, head, new Set(["20"]));
    expect(keys(out.rows)).toEqual(["10:1", "20:2", "20:3"]);
    expect(out.missing).toEqual(["20"]);
  });
  it("does not keep paging a Creator whose retry has no next cursor", () => {
    const tail = { ...page0, moreAccounts: ["20"], cellCursors: { "20": 25 } };
    const expired = { rows: [], hasMore: false, moreAccounts: [], scanned: 0, missing: ["20"], cellCursors: {} };
    const out = spliceHead(tail, expired, new Set(["20"]));
    expect(out.missing).toEqual(["20"]);
    expect(out.hasMore).toBe(false);
    expect(out.cellCursors).toEqual({});
  });

});

it("keeps a missing Creator at its cursor while healthy Creators advance", async () => {
  const { nextCellCursors } = await import("./cellInbox");
  expect(nextCellCursors({
    rows: [], hasMore: true, moreAccounts: ["10", "20"], scanned: 1, missing: ["20"],
  }, 50, 10)).toEqual({ "10": 60, "20": 50 });
});
