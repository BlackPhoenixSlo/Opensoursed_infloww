import { describe, expect, it } from "vitest";

import {
  INITIAL_MSG_NOTIF, RATE_MAX, RATE_WINDOW_MS, SEEN_MAX, TIP_PAIR_MS, canPop, creatorLabels, moreLabel, msgNotifReducer, type Action, type MsgNotifState,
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

describe("msgNotifReducer: event cards", () => {
  const ev = (aid: string, id: string, generic = false): Action => ({ type: "event", accountId: aid, id, generic });
  it.each<[string, Action[], Outcome["kind"][]]>([
    ["first event shows", [ev("a", "1")], ["show"]],
    ["same event on a second lane is one card", [ev("a", "1"), ev("a", "1")], ["show", "none"]],
    ["badge-only tip then its full frame: text fills the card", [ev("a", "m1", true), ev("a", "m1")], ["show", "text"]],
    ["full frame then badge: nothing more", [ev("a", "m1"), ev("a", "m1", true)], ["show", "none"]],
    ["no rate cap, no collapse", [ev("a", "1"), ev("a", "2"), ev("a", "3"), ev("a", "4")], ["show", "show", "show", "show"]],
    ["beside a live DM card: its own card, never +1 more", [dm("a", "1", 0), ev("a", "2"), dm("a", "3", 1)], ["show", "show", "more"]],
    ["an event never marks its DM key seen", [ev("a", "m1"), dm("a", "1", 0)], ["show", "show"]],
  ])("%s", (_name, actions, want) => {
    expect(outs(actions)).toEqual(want);
  });

  const tip = (id: string, at: number, cents: number | null, fan = "7", generic = false, aid = "a"): Action =>
    ({ type: "event", accountId: aid, id, generic, tip: { fan, cents, at } });
  it.each<[string, Action[], Outcome["kind"][]]>([
    ["chat tip card, then its toasts card naming no message: one card", [tip("m1", 0, 1500), tip("900", 2_000, 1500)], ["show", "none"]],
    ["toasts card first, then the chat card: one card", [tip("900", 0, 1500), tip("m1", 2_000, 1500)], ["show", "none"]],
    ["badge card (no amount), then the toasts card: text fills it", [tip("m1", 0, null, "7", true), tip("900", 1_000, 1500)], ["show", "text"]],
    ["toasts card, badge, chat frame: one card", [tip("900", 0, 1500), tip("m1", 500, null, "7", true), tip("m1", 900, 1500)], ["show", "none", "none"]],
    ["another fan: two cards", [tip("m1", 0, 1500), tip("900", 1_000, 1500, "8")], ["show", "show"]],
    ["another amount: two cards", [tip("m1", 0, 1500), tip("900", 1_000, 500)], ["show", "show"]],
    ["another Creator: two cards", [tip("m1", 0, 1500), tip("900", 1_000, 1500, "7", false, "b")], ["show", "show"]],
    ["past the pairing window: two cards", [tip("m1", 0, 1500), tip("900", TIP_PAIR_MS + 1, 1500)], ["show", "show"]],
    ["two chat tips never pair", [tip("m1", 0, 1500), tip("m2", 1_000, 1500)], ["show", "show"]],
    ["two toasts tips never pair", [tip("900", 0, 1500), tip("901", 1_000, 1500)], ["show", "show"]],
    ["a paired card takes no third tip", [tip("m1", 0, 1500), tip("900", 1_000, 1500), tip("901", 2_000, 1500)], ["show", "none", "show"]],
  ])("tip pairing: %s", (_name, actions, want) => {
    expect(outs(actions)).toEqual(want);
  });

  it("a paired tip patches the first card's id", () => {
    expect(run([tip("m1", 0, null, "7", true), tip("900", 1_000, 1500)]).out).toEqual({ kind: "text", toastId: "pop:m1" });
  });

  it("card ids live apart from DM toast ids", () => {
    expect(run([ev("a", "m5")]).out).toEqual({ kind: "show", toastId: "pop:m5" });
  });

  it("event list is bounded", () => {
    expect(run(Array.from({ length: SEEN_MAX + 5 }, (_, i) => ev("a", String(i)))).events).toHaveLength(SEEN_MAX);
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
