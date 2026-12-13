import { beforeEach, describe, expect, it, vi } from "vitest";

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

  const tip = (id: string, ids: string[], generic = false, aid = "a"): Action => ({ type: "event", accountId: aid, id, ids, generic });
  it.each<[string, Action[], Outcome["kind"][]]>([
    ["badge card (no amount), then the toasts card: text fills it", [tip("m1", ["m1"], true), tip("900", ["900", "m1"])], ["show", "text"]],
    ["badge card, the toasts card, then the chat frame tying them: one card left", [tip("m1", ["m1"], true), tip("900", ["900"]), tip("900", ["900", "m1"])], ["show", "show", "merge"]],
    ["a later card of a filled badge card adds nothing", [tip("m1", ["m1"], true), tip("900", ["900", "m1"]), tip("900", ["900"])], ["show", "text", "none"]],
    ["a full card is never taken by another card's id list", [tip("m1", ["m1"]), tip("m2", ["m2", "900"]), tip("900", ["900", "m1"])], ["show", "show", "show"]],
    ["another Creator: two cards", [tip("m1", ["m1"], true), tip("900", ["900", "m1"], false, "b")], ["show", "show"]],
  ])("tip ids: %s", (_name, actions, want) => {
    expect(outs(actions)).toEqual(want);
  });

  it("merging drops the badge card and keeps the full one", () => {
    expect(run([tip("m1", ["m1"], true), tip("900", ["900"]), tip("900", ["900", "m1"])]).out)
      .toEqual({ kind: "merge", toastId: "pop:900", text: false, drop: ["pop:m1"] });
  });

  it("card ids live apart from DM toast ids", () => {
    expect(run([ev("a", "m5")]).out).toEqual({ kind: "show", toastId: "pop:m5" });
  });

  it("event list is bounded", () => {
    expect(run(Array.from({ length: SEEN_MAX + 5 }, (_, i) => ev("a", String(i)))).events).toHaveLength(SEEN_MAX);
  });
});

describe("eventCards: true when this event's content lands on screen", () => {
  beforeEach(() => { vi.resetModules(); });
  const buy = (id: string, ids: string[], generic = false) => ({ id, ids, generic });
  it.each<[string, ReturnType<typeof buy>[], boolean[]]>([
    ["new card", [buy("1", ["1"])], [true]],
    ["a badge card, then its full frame fills the text", [buy("m1", ["m1"], true), buy("m1", ["m1"])], [true, true]],
    ["two badge cards tied by one full frame: merged with its text", [buy("m1", ["m1"], true), buy("m2", ["m2"], true), buy("900", ["900", "m1", "m2"])], [true, true, true]],
    ["a merge that brings no new text", [buy("m1", ["m1"], true), buy("900", ["900"]), buy("900", ["900", "m1"])], [true, true, false]],
    ["the same frame twice", [buy("1", ["1"]), buy("1", ["1"])], [true, false]],
  ])("%s", async (_name, frames, want) => {
    const m = await import("./msgNotif");
    const off = m.ownMsgNotifScreen({ creatorOf: new Map([["a", "Ava"]]), platformAllowed: new Set(["a"]) });
    const card = m.eventCards();
    const got = frames.map(({ id, ids, generic }) => card({
      id, ids, accountId: "a", typeKey: "purchases", rawType: "purchases", user: { id: 7 }, text: "Unlocked", createdMs: Date.now(), href: null,
    }, Date.now(), generic));
    off();
    expect(got).toEqual(want);
  });
});

describe("Pro column picks which PopNotif cards show", () => {
  beforeEach(() => { vi.resetModules(); window.localStorage.clear(); });
  const save = (pro: Record<string, boolean>) => window.localStorage.setItem(
    "chatterly:notif-settings:v1", JSON.stringify({ pro, defaultsRound: 4 }),
  );
  const screen = { creatorOf: new Map([["a", "Ava"]]), platformAllowed: new Set(["a"]) };

  it.each<[string, Record<string, boolean>, string, boolean]>([
    ["nothing saved → purchases pop", {}, "purchases", true],
    ["nothing saved → tips pop", {}, "tip", true],
    ["nothing saved → subscribers stay quiet", {}, "subscribed", false],
    ["subscribers on → card", { subscribed: true }, "subscribed", true],
    ["purchases off → no card", { purchases: false }, "purchases", false],
    ["purchases off, tips still pop", { purchases: false }, "tip", true],
    ["subscribers off → no card", { subscribed: false }, "subscribed", false],
  ])("%s", async (_n, pro, typeKey, want) => {
    save(pro);
    const m = await import("./msgNotif");
    const off = m.ownMsgNotifScreen(screen);
    const got = m.eventCards()({
      id: "1", accountId: "a", typeKey, rawType: typeKey, user: { id: 7 }, text: "x", createdMs: Date.now(), href: null,
    } as Parameters<ReturnType<typeof m.eventCards>>[0], Date.now());
    off();
    expect(got).toBe(want);
  });

  it.each<[Record<string, boolean>, boolean]>([[{ message: true }, true], [{ message: false }, false], [{}, false]])("text %j → red DM card shown=%s", async (pro, want) => {
    save(pro);
    const m = await import("./msgNotif");
    const ts = await import("@/components/toastStore");
    const off = m.ownMsgNotifScreen(screen);
    m.arbitrateMsgNotif({ kind: "red", creator: "Ava", arrival: {
      aid: "a", messageId: "55", fanId: 7, user: { id: 7 }, text: "hi", typeKey: "message", hasText: true,
    } });
    off();
    expect(ts.hasToast("a", ts.chatMessageNotifId("55"))).toBe(want);
  });

  it("delivers the ordinary DM toast when Pro Messages is off and Toast Messages is on", async () => {
    save({ message: false });
    const m = await import("./msgNotif");
    const ts = await import("@/components/toastStore");
    const { readNotifSettings } = await import("@/lib/notifSettings");
    const off = m.ownMsgNotifScreen(screen);
    const settings = { ...readNotifSettings(), enabled: true, toast: { ...readNotifSettings().toast, message: true } };
    m.arbitrateMsgNotif({
      kind: "stream",
      settings,
      arrival: {
        id: "dm-77",
        accountId: "a",
        typeKey: "message",
        rawType: "message",
        user: { id: 7, name: "Fan" },
        text: "hello",
        createdMs: Date.now(),
        href: null,
      },
    });
    off();
    expect(ts.hasToast("a", "dm-77")).toBe(true);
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
