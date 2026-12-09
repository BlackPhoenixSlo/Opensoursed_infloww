import { describe, expect, it } from "vitest";

import {
  INITIAL_MSG_NOTIF, RATE_MAX, RATE_WINDOW_MS, SEEN_MAX, canPop, creatorLabels, moreLabel, msgNotifReducer, type Action, type MsgNotifState,
  type Outcome,
} from "./msgNotif";

const TTL = 8_000;
const run = (actions: Action[], from: MsgNotifState = INITIAL_MSG_NOTIF) => actions.reduce(msgNotifReducer, from);
const dm = (aid: string, mid: string, at: number, hasText = true): Action =>
  ({ type: "arrived", accountId: aid, messageId: mid, hasText, at, ttlMs: TTL });
const outs = (actions: Action[]): Outcome["kind"][] => {
  const kinds: Outcome["kind"][] = [];
  actions.reduce((s, a) => { const n = msgNotifReducer(s, a); kinds.push(n.out.kind); return n; }, INITIAL_MSG_NOTIF);
  return kinds;
};

describe("msgNotifReducer", () => {
  it.each<[string, Action[], Outcome["kind"][]]>([
    ["first DM shows", [dm("a", "1", 0)], ["show"]],
    ["same message twice is one toast", [dm("a", "1", 0), dm("a", "1", 10)], ["show", "none"]],
    ["badge frame then message frame: text fills the badge toast", [dm("a", "1", 0, false), dm("a", "1", 20)], ["show", "text"]],
    ["message frame then badge frame: nothing more", [dm("a", "1", 0), dm("a", "1", 20, false)], ["show", "none"]],
    ["same creator inside the toast's life collapses", [dm("a", "1", 0), dm("a", "2", 100), dm("a", "3", 200)], ["show", "more", "more"]],
    ["same creator after the toast expired shows again", [dm("a", "1", 0), dm("a", "2", TTL)], ["show", "show"]],
    ["other creators each get a toast", [dm("a", "1", 0), dm("b", "2", 1), dm("c", "3", 2)], ["show", "show", "show"]],
    ["global rate limit drops past RATE_MAX in the window",
      [dm("a", "1", 0), dm("b", "2", 1), dm("c", "3", 2), dm("d", "4", 3)], ["show", "show", "show", "limited"]],
    ["rate window slides", [dm("a", "1", 0), dm("b", "2", 1), dm("c", "3", 2), dm("d", "4", RATE_WINDOW_MS)],
      ["show", "show", "show", "show"]],
    ["dismissed toast: next DM of that creator shows fresh",
      [dm("a", "1", 0), { type: "gone", accountId: "a" }, dm("a", "2", 100)], ["show", "none", "show"]],
    ["text never refills a collapsed toast", [dm("a", "1", 0, false), dm("a", "2", 10, false), dm("a", "1", 20)],
      ["show", "more", "none"]],
    ["same message id on two creators is two messages", [dm("a", "1", 0), dm("b", "1", 1)], ["show", "show"]],
  ])("%s", (_name, actions, want) => {
    expect(outs(actions)).toEqual(want);
  });

  it("collapse counts and keeps the first toast id", () => {
    const s = run([dm("a", "1", 0), dm("a", "2", 1), dm("a", "3", 2)]);
    expect(s.out).toEqual({ kind: "more", toastId: "m1", more: 2 });
  });

  it("rate-limited DM is still claimed: its late frame does not pop", () => {
    const s = run([dm("a", "1", 0), dm("b", "2", 1), dm("c", "3", 2), dm("d", "4", 3, false), dm("d", "4", 4)]);
    expect(s.out.kind).toBe("none");
    expect(s.shown).toHaveLength(RATE_MAX);
  });

  it("seen list is bounded", () => {
    const actions = Array.from({ length: SEEN_MAX + 5 }, (_, i) => dm("a", String(i), i * TTL));
    expect(run(actions).seen).toHaveLength(SEEN_MAX);
  });

  it("gone on an unknown creator keeps the same state object", () => {
    const s = run([dm("a", "1", 0)]);
    expect(msgNotifReducer(s, { type: "gone", accountId: "b" })).toBe(s);
  });
});

describe("canPop", () => {
  const base = { visible: true, chatOpen: false };
  it.each<[string, Partial<typeof base>, boolean]>([
    ["all clear", {}, true],
    ["window in background", { visible: false }, false],
    ["chat already open", { chatOpen: true }, false],
  ])("%s", (_name, patch, want) => {
    expect(canPop({ ...base, ...patch })).toBe(want);
  });
});

describe("moreLabel", () => {
  it.each<[number, string]>([[0, "Ava"], [3, "Ava · +3 more"]])("%i", (more, want) => {
    expect(moreLabel("Ava", more)).toBe(want);
  });
});

describe("creatorLabels", () => {
  const isa = { id: "1", nickname: "Nora Rae", platform: "onlyfans" };
  it.each([
    ["unique names: no mark", [isa, { id: "2", name: "Ava", platform: "fansly" }], { 1: "Nora Rae", 2: "Ava" }],
    ["shared display name: platform mark", [isa, { id: "2", name: "Nora Rae", platform: "fansly" }],
      { 1: "Nora Rae · OnlyFans", 2: "Nora Rae · Fansly" }],
    ["nickname beats name", [isa, { id: "2", nickname: "Isa P", name: "Nora Rae", platform: "privacy" }],
      { 1: "Nora Rae", 2: "Isa P" }],
    ["no name: the id", [{ id: "3" }], { 3: "3" }],
  ] as const)("%s", (_l, accounts, want) => {
    expect(Object.fromEntries(creatorLabels(accounts))).toEqual(want);
  });
});
