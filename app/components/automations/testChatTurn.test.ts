import { describe, expect, it } from "vitest";

import {
  buildPayload, canSubmit, canUnsend, nextPost, NO_LINES, turnLinesReducer,
  type LinePost, type Phase, type TurnLines, type TurnLinesAction,
} from "./testChatTurn";

const run = (actions: TurnLinesAction[], from: TurnLines = NO_LINES) => actions.reduce(turnLinesReducer, from);
const say = (text: string, phase: Phase): TurnLinesAction => ({ type: "say", text, phase });
const lines = (k: number) => Array.from({ length: k }, (_, i) => `l${i + 1}`);

describe("turnLinesReducer", () => {
  it.each<[string, TurnLinesAction[], TurnLines]>([
    ["say while idle posts now: nothing queued", [say("hey", "idle")], NO_LINES],
    ["say while her reply is still hidden posts now: nothing queued", [say("hey", "landing")], NO_LINES],
    ["say while the request is out queues it, trimmed", [say(" two ", "thinking")], { ...NO_LINES, queued: ["two"] }],
    ["a 3rd line queues behind the 2nd", [say("two", "thinking"), say("three", "thinking")],
      { ...NO_LINES, queued: ["two", "three"] }],
    ["a blank line never queues", [say("   ", "thinking")], NO_LINES],
    ["a 22nd queued line is refused: the Turn API takes 20 lead lines", lines(22).map((t) => say(t, "thinking")),
      { ...NO_LINES, queued: lines(21) }],
    ["take sends the whole queued burst at once", [say("two", "thinking"), say("three", "thinking"), { type: "take" }],
      NO_LINES],
    ["unsend marks the line", [{ type: "unsend", n: 2 }], { ...NO_LINES, unsending: 2 }],
    ["a 2nd unsend waits for the first", [{ type: "unsend", n: 2 }, { type: "unsend", n: 1 }], { ...NO_LINES, unsending: 2 }],
    ["unsent with nothing left to answer: no replan", [{ type: "unsend", n: 2 }, { type: "unsent", replan: false }], NO_LINES],
    ["unsent that stood her hidden reply down over his earlier lines: replan due",
      [{ type: "unsend", n: 2 }, { type: "unsent", replan: true }], { ...NO_LINES, replan: true }],
    ["take clears the replan", [{ type: "unsend", n: 2 }, { type: "unsent", replan: true }, { type: "take" }], NO_LINES],
    ["an unsent with no unsend out is ignored", [{ type: "unsent", replan: true }], NO_LINES],
    ["unsendFailed keeps the line and says why", [{ type: "unsend", n: 2 }, { type: "unsendFailed", error: "relay 503" }],
      { ...NO_LINES, error: "relay 503" }],
    ["a new say clears the old error", [{ type: "unsend", n: 2 }, { type: "unsendFailed", error: "x" }, say("hey", "idle")],
      NO_LINES],
  ])("%s", (_name, actions, want) => {
    expect(run(actions)).toEqual(want);
  });

  it("an action that changes nothing keeps the same object", () => {
    expect(turnLinesReducer(NO_LINES, say("hey", "idle"))).toBe(NO_LINES);
    expect(turnLinesReducer(NO_LINES, { type: "take" })).toBe(NO_LINES);
  });
});

describe("canSubmit", () => {
  it.each<[string, string, TurnLines, boolean]>([
    ["a line typed", "hey", NO_LINES, true],
    ["blank", "  ", NO_LINES, false],
    ["lines queued: more may queue", "three", { ...NO_LINES, queued: ["two"] }, true],
    ["20 queued: a 21st may queue", "x", { ...NO_LINES, queued: lines(20) }, true],
    ["21 queued (20 lead + 1): full", "x", { ...NO_LINES, queued: lines(21) }, false],
    ["an unsend out", "hey", { ...NO_LINES, unsending: 1 }, false],
    ["a replan due", "hey", { ...NO_LINES, replan: true }, false],
  ])("%s → %s", (_n, text, s, want) => {
    expect(canSubmit(text, s)).toBe(want);
  });
});

describe("canUnsend", () => {
  it.each<[string, TurnLines, Phase, boolean]>([
    ["idle", NO_LINES, "idle", true],
    ["her reply still hidden", NO_LINES, "landing", true],
    ["request out", NO_LINES, "thinking", false],
    ["lines queued", { ...NO_LINES, queued: ["two"] }, "idle", false],
    ["another unsend out", { ...NO_LINES, unsending: 1 }, "idle", false],
    ["a replan due", { ...NO_LINES, replan: true }, "idle", false],
  ])("%s → %s", (_n, s, phase, want) => {
    expect(canUnsend(s, phase)).toBe(want);
  });
});

describe("buildPayload / nextPost", () => {
  it.each<[string, string, Phase, LinePost | null]>([
    ["idle: a plain line", " hey ", "idle", { text: "hey", lead: [], overtakes: false, replan: false }],
    ["her reply still hidden: it overtakes that reply", "wait", "landing",
      { text: "wait", lead: [], overtakes: true, replan: false }],
    ["request out: nothing posts now (it queues)", "two", "thinking", null],
    ["blank: nothing", "  ", "idle", null],
  ])("buildPayload %s", (_n, text, phase, want) => {
    expect(buildPayload(text, phase)).toEqual(want);
  });

  it.each<[string, TurnLines, Phase, LinePost | null]>([
    ["nothing owed", NO_LINES, "landing", null],
    ["a queued burst while her reply is still hidden: one Turn, the earlier lines lead, it overtakes",
      { ...NO_LINES, queued: ["two", "three"] }, "landing", { text: "three", lead: ["two"], overtakes: true, replan: false }],
    ["a queued burst after her reply showed: one plain Turn", { ...NO_LINES, queued: ["two", "three", "four"] }, "idle",
      { text: "four", lead: ["two", "three"], overtakes: false, replan: false }],
    ["one queued line", { ...NO_LINES, queued: ["two"] }, "idle", { text: "two", lead: [], overtakes: false, replan: false }],
    ["a full queue: 20 lead lines, the API limit", { ...NO_LINES, queued: lines(21) }, "landing",
      { text: "l21", lead: lines(20), overtakes: true, replan: false }],
    ["request still out: nothing posts", { ...NO_LINES, queued: ["two"] }, "thinking", null],
    ["a replan: no line of his, the server rebuilds the Turn", { ...NO_LINES, replan: true }, "idle",
      { text: "", lead: [], overtakes: false, replan: true }],
  ])("nextPost %s", (_n, s, phase, want) => {
    expect(nextPost(s, phase)).toEqual(want);
  });
});
