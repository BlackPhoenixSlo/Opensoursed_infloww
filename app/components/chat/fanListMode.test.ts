import { describe, expect, it } from "vitest";

import { aiRepliesShown, fanListModeReducer, initialFanListMode, type Action, type FanListMode } from "./fanListMode";

const run = (actions: Action[], from: FanListMode = initialFanListMode("all")) => actions.reduce(fanListModeReducer, from);
const unread = { kind: "builtin", key: "unread" } as const;

describe("fanListModeReducer", () => {
  it.each<[string, Action[], Partial<FanListMode>, ReadonlySet<string> | null]>([
    ["starts on All, AI off, no Select mode", [], { chip: { kind: "builtin", key: "all" }, aiRequested: false }, null],
    ["AI on leaves Select mode", [{ type: "selectStart" }, { type: "togglePick", key: "a" }, { type: "toggleAi" }],
      { aiRequested: true }, null],
    ["AI off again keeps the picks state as is", [{ type: "toggleAi" }, { type: "selectStart" }, { type: "toggleAi" }],
      { aiRequested: false }, new Set()],
    ["any chip click returns to the inbox", [{ type: "toggleAi" }, { type: "pickChip", chip: unread }],
      { aiRequested: false, chip: unread }, null],
    ["scope change clears the AI toggle", [{ type: "toggleAi" }, { type: "scopeChanged", scope: "acct-1" }],
      { aiRequested: false, scope: "acct-1" }, null],
    ["same scope keeps the AI toggle", [{ type: "toggleAi" }, { type: "scopeChanged", scope: "all" }],
      { aiRequested: true }, null],
    ["hiding the AI replies chip clears the toggle and keeps the rest",
      [{ type: "pickChip", chip: unread }, { type: "toggleAi" }, { type: "aiChipHidden" }], { aiRequested: false, chip: unread }, null],
    ["chip shown by the scope keeps AI as is", [{ type: "toggleAi" }, { type: "chipShown", chip: unread }],
      { aiRequested: true, chip: unread }, null],
    ["toggling a pick twice drops it", [{ type: "selectStart" }, { type: "togglePick", key: "a" }, { type: "togglePick", key: "b" },
      { type: "togglePick", key: "a" }], {}, new Set(["b"])],
    ["select all / pick only replace the picks", [{ type: "selectStart" }, { type: "togglePick", key: "a" },
      { type: "setPicks", keys: ["b", "c"] }], {}, new Set(["b", "c"])],
    ["done leaves Select mode", [{ type: "selectStart" }, { type: "setPicks", keys: ["b"] }, { type: "selectDone" }], {}, null],
  ])("%s", (_n, actions, want, picks) => {
    const s = run(actions);
    expect(s).toMatchObject(want);
    expect(s.picks).toEqual(picks);
  });

  it("no-op chipShown / scopeChanged keep the same state object", () => {
    const s = initialFanListMode("all");
    expect(fanListModeReducer(s, { type: "chipShown", chip: s.chip })).toBe(s);
    expect(fanListModeReducer(s, { type: "scopeChanged", scope: "all" })).toBe(s);
  });

  it.each<[boolean, boolean, boolean]>([
    [true, true, true],
    [true, false, false],
    [false, true, false],
  ])("AI replies shown: requested %s, Full AI %s -> %s", (requested, hasFullAi, want) => {
    expect(aiRepliesShown({ ...initialFanListMode("all"), aiRequested: requested }, hasFullAi)).toBe(want);
  });

  it("a poll without Full AI hides the AI list but a later one brings it back", () => {
    const s = run([{ type: "toggleAi" }]);
    expect([aiRepliesShown(s, false), aiRepliesShown(s, true)]).toEqual([false, true]);
  });
});
