import { describe, expect, it } from "vitest";

import {
  canExport, chatExportReducer, dollarsToCents, INITIAL_STATE, isPicked, MAX_PICKS, openFan, runText, type Action,
  type ChatExportState,
  type RankedRow,
} from "./chatExportState";

const run = (actions: Action[], from: ChatExportState = INITIAL_STATE) => actions.reduce(chatExportReducer, from);
const row = (fan: number): RankedRow => ({
  fan_id: fan, name: `F${fan}`, username: null, first_at: null, last_at: null, chat_cents: 1000, unverified_cents: 0,
  lifetime_cents: 1000, cut_at: null, made_cents: 1000, msgs: 3, history_complete: true, ai_sold: false,
  currency: "USD", pull: null, pull_result: null, rank: fan,
});
const A = "111";
const B = "222";
const edit = (field: "minText" | "maxText", value: string): Action => ({ type: "edit", field, value });

describe("dollarsToCents", () => {
  it.each<[string, number | null]>([
    ["10", 1000], ["$500", 50000], [" 12.5 ", 1250], ["0.99", 99], ["", null], ["-5", null], ["1.234", null], ["ten", null],
  ])("%s → %s", (text, want) => expect(dollarsToCents(text)).toBe(want));
});

describe("chatExportReducer", () => {
  it("defaults to $10–$500", () => {
    expect(INITIAL_STATE.range).toEqual({ min: 1000, max: 50000 });
  });

  it.each<[string, Action[], Partial<ChatExportState>]>([
    ["apply takes a valid range and resets page, open row and picks",
      [{ type: "page", offset: 50 }, { type: "togglePick", row: row(1), creator: A }, edit("minText", "20"), edit("maxText", "100"),
        { type: "apply" }],
      { range: { min: 2000, max: 10000 }, offset: 0, picks: [], rangeError: null }],
    ["bad number keeps the old range", [edit("minText", "x"), { type: "apply" }],
      { range: { min: 1000, max: 50000 }, rangeError: "Enter dollar amounts, like 10 or 500" }],
    ["max under min keeps the old range", [edit("minText", "600"), { type: "apply" }],
      { range: { min: 1000, max: 50000 }, rangeError: "Max must be at least min" }],
    ["fixing the input clears the error", [edit("minText", "x"), { type: "apply" }, edit("minText", "10"), { type: "apply" }],
      { range: { min: 1000, max: 50000 }, rangeError: null }],
    ["creator switch drops picks and page but keeps the range",
      [edit("maxText", "200"), { type: "apply" }, { type: "page", offset: 50 }, { type: "togglePick", row: row(1), creator: A },
        { type: "creator", id: B }],
      { range: { min: 1000, max: 20000 }, maxText: "200", offset: 0, picks: [], scope: B }],
    ["toggleOpen opens then closes", [{ type: "toggleOpen", fanId: 3, creator: A }, { type: "toggleOpen", fanId: 3, creator: A }], { open: null }],
    ["toggleOpen moves to another row", [{ type: "toggleOpen", fanId: 3, creator: A }, { type: "toggleOpen", fanId: "4", creator: A }], { open: "4" }],
    ["paging closes the open row", [{ type: "toggleOpen", fanId: 3, creator: A }, { type: "page", offset: 50 }], { open: null, offset: 50 }],
  ])("%s", (_name, actions, want) => {
    expect(run(actions)).toMatchObject(want);
  });

  it("picks and the open row belong to the creator they were made on", () => {
    const onA = run([{ type: "togglePick", row: row(1), creator: A }, { type: "toggleOpen", fanId: 1, creator: A }]);
    expect([onA.scope, isPicked(onA, A, 1), openFan(onA, A), canExport(onA, A)]).toEqual([A, true, 1, true]);
    expect([isPicked(onA, B, 1), openFan(onA, B), canExport(onA, B)]).toEqual([false, null, false]);
    const onB = run([{ type: "togglePick", row: row(2), creator: B }], onA);
    expect([onB.scope, onB.picks.map((r) => r.fan_id), onB.open]).toEqual([B, [2], null]);
    const switched = run([{ type: "creator", id: B }], onA);
    expect([switched.scope, switched.picks, switched.open]).toEqual([B, [], null]);
  });

  it("a running export ignores rows from another creator", () => {
    const busy = run([{ type: "togglePick", row: row(1), creator: A }, { type: "runStart", total: 1, need: 0 }]);
    for (const a of [{ type: "toggleOpen", fanId: 2, creator: B }, { type: "pickAll", rows: [row(2)], creator: B }] as Action[]) {
      expect(chatExportReducer(busy, a)).toBe(busy);
    }
    expect(run([{ type: "toggleOpen", fanId: 1, creator: A }], busy).open).toBe(1);
  });

  it("an apply that changes nothing keeps the same state object", () => {
    const s = run([{ type: "togglePick", row: row(1), creator: A }]);
    expect(chatExportReducer(s, { type: "apply" })).toBe(s);
  });

  it("togglePick adds then removes, matching string and number ids", () => {
    const s = run([{ type: "togglePick", row: row(1), creator: A }, { type: "togglePick", row: row(2), creator: A }]);
    expect(s.picks.map((r) => r.fan_id)).toEqual([1, 2]);
    expect(run([{ type: "togglePick", row: { ...row(1), fan_id: "1" }, creator: A }], s).picks.map((r) => r.fan_id)).toEqual([2]);
  });

  it(`caps picks at ${MAX_PICKS}, pickAll fills only the room left and skips duplicates`, () => {
    const many = Array.from({ length: 60 }, (_, i) => row(i + 1));
    const s = run([{ type: "togglePick", row: row(1), creator: A }, { type: "pickAll", rows: many, creator: A }]);
    expect(s.picks).toHaveLength(MAX_PICKS);
    expect(new Set(s.picks.map((r) => r.fan_id)).size).toBe(MAX_PICKS);
    expect(chatExportReducer(s, { type: "togglePick", row: row(99), creator: A })).toBe(s);
  });

  it("a running export freezes picks and the creator", () => {
    const picked = run([{ type: "togglePick", row: row(1), creator: A }, { type: "togglePick", row: row(2), creator: A }]);
    expect(canExport(picked, A)).toBe(true);
    for (const need of [0, 1]) {
      const busy = run([{ type: "runStart", total: 2, need }], picked);
      expect(canExport(busy, A)).toBe(false);
      for (const a of [{ type: "togglePick", row: row(3), creator: A }, { type: "clearPicks" }, { type: "creator", id: B },
        { type: "runDismiss" }, { type: "runStart", total: 1, need: 0 }] as Action[]) {
        expect(chatExportReducer(busy, a)).toBe(busy);
      }
    }
  });

  it.each<[string, Action[], string | null]>([
    ["idle", [], null],
    ["nothing to pull goes straight to exporting", [{ type: "runStart", total: 2, need: 0 }], "Exporting 1 of 2…"],
    ["pulls first when chats are incomplete", [{ type: "runStart", total: 3, need: 2 }], "Pulling full chats 0 of 2…"],
    ["names the chat being pulled",
      [{ type: "runStart", total: 3, need: 2 }, { type: "runPulling", settled: 1, current: "Mia" }], "Pulling full chats 1 of 2 · Mia…"],
    ["then exports", [{ type: "runStart", total: 3, need: 2 }, { type: "runStep", done: 1, current: "F2" }], "Exporting 2 of 3 · F2…"],
    ["runPulling after the pull phase is ignored",
      [{ type: "runStart", total: 2, need: 0 }, { type: "runPulling", settled: 1, current: "x" }], "Exporting 1 of 2…"],
    ["done with partial history",
      [{ type: "runStart", total: 2, need: 0 }, { type: "runDone", exported: 2, partial: 1, skipped: [] }],
      "Exported 2 chats · 1 with partial history"],
    ["done names skipped chats",
      [{ type: "runStart", total: 3, need: 1 }, { type: "runDone", exported: 1, partial: 0, skipped: ["Mia (deleted OnlyFans account)", "Kay (OnlyFans is busy, try again later)"] }],
      "Exported 1 chat · skipped 2: Mia (deleted OnlyFans account), Kay (OnlyFans is busy, try again later)"],
    ["nothing exported",
      [{ type: "runStart", total: 1, need: 1 }, { type: "runDone", exported: 0, partial: 0, skipped: ["Mia (deleted OnlyFans account)"] }],
      "No chats exported · skipped 1: Mia (deleted OnlyFans account)"],
    ["dismiss after done", [{ type: "runStart", total: 1, need: 0 }, { type: "runDone", exported: 1, partial: 0, skipped: [] },
      { type: "runDismiss" }], null],
    ["runDone while idle is ignored", [{ type: "runDone", exported: 1, partial: 0, skipped: [] }], null],
  ])("run: %s", (_name, actions, want) => {
    expect(runText(run(actions).run)).toBe(want);
  });

  it("cannot export with nothing picked", () => {
    expect(canExport(INITIAL_STATE, A)).toBe(false);
  });
});
