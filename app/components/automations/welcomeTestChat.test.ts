import { describe, expect, it } from "vitest";

import {
  buildTurnPayload, canSend, endLine, factsLine, FAN_TEXT_MAX, initWelcomeTest, paceLine, pickLine, progressLine,
  settingsLine,
  welcomeTestReducer, type TurnMeta, type TurnResponse, type WelcomeTestAction, type WelcomeTestState,
} from "./welcomeTestChat";

const run = (s: WelcomeTestState, ...actions: WelcomeTestAction[]) => actions.reduce(welcomeTestReducer, s);
const start: WelcomeTestAction = { type: "start", chatId: "c1" };
const typed = (text: string): WelcomeTestAction => ({ type: "edit", text });
const reply = (parts: string[], over: Partial<TurnResponse> = {}): TurnResponse =>
  ({ done: false, parts, fan_state: { turn_counter: 1 }, facts: {}, fan_msg_n: 0, cutoff: 10, ...over } as TurnResponse);
const PPV = { text: "a lil gift", price_cents: 1500, media_ids: [11] };
const closed = (ppv: typeof PPV | null): TurnResponse =>
  ({ done: true, reason: "cutoff", closing_ppv: ppv, fan_state: {}, facts: { real_name: "Mike" }, fan_msg_n: 10, cutoff: 10 });
const result = (s: WelcomeTestState, r: TurnResponse, chatId = "c1"): WelcomeTestAction =>
  ({ type: "result", chatId, seq: s.seq, result: r });
const opened = () => {
  const s = run(initWelcomeTest(), start);
  return run(s, result(s, reply(["heyy", "who's this?"])));
};

describe("welcomeTestReducer", () => {
  it("start opens a fresh chat in flight with no messages (the AI speaks first)", () => {
    const s = run(initWelcomeTest(), typed("x"), start);
    expect(s).toMatchObject({ chatId: "c1", messages: [], inFlight: true, text: "", seq: 1, ended: null });
    expect(buildTurnPayload(s, "acc")).toEqual({ account_id: "acc", chat_id: "c1", messages: [], fan_state: {} });
  });

  it("the opener's parts become AI bubbles and its fan_state is kept", () => {
    const s = opened();
    expect(s.messages).toEqual([{ dir: "out", text: "heyy" }, { dir: "out", text: "who's this?" }]);
    expect(s.inFlight).toBe(false);
    expect(s.fanState).toEqual({ turn_counter: 1 });
  });

  it("send appends his trimmed line and the payload carries the whole transcript and state", () => {
    const s = run(opened(), typed("  im mike "), { type: "send" });
    expect(s.messages.at(-1)).toEqual({ dir: "in", text: "im mike" });
    expect(s.text).toBe("");
    expect(s.inFlight).toBe(true);
    expect(buildTurnPayload(s, "acc")?.messages).toHaveLength(3);
    expect(buildTurnPayload(s, "acc")?.fan_state).toEqual({ turn_counter: 1 });
  });

  it("a done result ends the chat with the closing PPV; nothing more can be sent", () => {
    const s0 = run(opened(), typed("hey"), { type: "send" });
    const s = run(s0, result(s0, closed(PPV)), typed("more"));
    expect(s.ended).toEqual({ reason: "cutoff", ppv: PPV });
    expect(endLine(s)).toBe("Chat ended — your team takes over");
    expect(canSend(s)).toBe(false);
    expect(welcomeTestReducer(s, { type: "send" })).toBe(s);
  });

  it("a done result with no PPV set says so", () => {
    const s0 = run(opened(), typed("hey"), { type: "send" });
    expect(endLine(run(s0, result(s0, closed(null))))).toBe("Chat ended (no closing PPV set)");
  });

  it("a failure shows the error; Retry resends the same transcript under a new seq", () => {
    const s0 = run(opened(), typed("hey"), { type: "send" });
    const failed = run(s0, { type: "failed", chatId: "c1", seq: s0.seq, error: "relay 502" });
    expect(failed).toMatchObject({ inFlight: false, error: "relay 502" });
    expect(canSend(run(failed, typed("again")))).toBe(false);
    const retried = run(failed, { type: "retry" });
    expect(retried).toMatchObject({ inFlight: true, error: null, seq: s0.seq + 1 });
    expect(retried.messages).toEqual(s0.messages);
  });

  it.each<[string, WelcomeTestAction]>([
    ["another chat", { type: "result", chatId: "old", seq: 1, result: reply(["late"]) }],
    ["an older seq", { type: "result", chatId: "c1", seq: 0, result: reply(["late"]) }],
    ["a failure of another chat", { type: "failed", chatId: "old", seq: 1, error: "x" }],
  ])("ignores a late answer from %s", (_n, act) => {
    const s = run(initWelcomeTest(), start);
    expect(welcomeTestReducer(s, act)).toBe(s);
  });

  it("retry is ignored unless a failure is showing", () => {
    const s = opened();
    expect(welcomeTestReducer(s, { type: "retry" })).toBe(s);
  });
});

describe("canSend", () => {
  it.each<[string, WelcomeTestAction[], boolean]>([
    ["not started", [typed("hey")], false],
    ["opener in flight", [start, typed("hey")], false],
    ["blank line", [typed("   ")], false],
    ["too long", [typed("x".repeat(FAN_TEXT_MAX + 1))], false],
    ["a line typed", [typed("hey")], true],
  ])("%s → %s", (name, actions, want) => {
    const base = name === "not started" || name === "opener in flight" ? initWelcomeTest() : opened();
    expect(canSend(run(base, ...actions))).toBe(want);
  });
});

describe("lines", () => {
  it.each<[Record<string, string | boolean>, string]>([
    [{}, "Learned: nothing yet"],
    [{ real_name: "Mike", his_age: "31" }, "Learned: name: Mike · age: 31"],
    [{ home_city: "Austin", likes_ass: true, likes_boobs: true }, "Learned: city: Austin · likes: boobs, ass"],
  ])("factsLine(%j)", (facts, want) => {
    expect(factsLine(facts)).toBe(want);
  });
  it("progress shows his count against the cutoff once known", () => {
    expect(progressLine(initWelcomeTest())).toBeNull();
    expect(progressLine(opened())).toBe("Fan messages 0/10");
  });
});

describe("draft settings", () => {
  const s = welcomeTestReducer(initWelcomeTest(), { type: "start", chatId: "c1" });
  it("sends the form's tuning only when given", () => {
    expect(buildTurnPayload(s, "acc", { max_turns: 9 })?.tuning).toEqual({ max_turns: 9 });
    expect(buildTurnPayload(s, "acc", null)).not.toHaveProperty("tuning");
  });
  it.each<[unknown, boolean, string]>([
    [{}, false, "Uses the saved settings"],
    [{ max_turns: 9 }, true, "Uses your unsaved changes"],
    [null, true, "Uses the saved settings (fix the errors above to test your changes)"],
  ])("label %#", (tuning, unsaved, want) => {
    expect(settingsLine(tuning, unsaved)).toBe(want);
  });
});

const META: TurnMeta = {
  pace: { on: true, kind: "complex", read_s: 1.5, think_s: 6.04, target_s: 7.54, spent_s: 3.2, hold_s: 4.34, typing_s: [2, 3.15] },
  jev: { kind: "complex", pick: "job", fired: ["occupation"] }, extract_ran: true, asked: "job",
};

describe("turn timing", () => {
  it("is kept under the last bubble of that reply, and a new chat clears it", () => {
    const s0 = run(initWelcomeTest(), start);
    const s1 = run(s0, result(s0, reply(["a", "b"], { turn: META } as Partial<TurnResponse>)));
    expect(s1.turns).toEqual({ 1: META });
    const s2 = run(s1, typed("hi"), { type: "send" });
    const s3 = run(s2, result(s2, reply(["c"], { turn: META } as Partial<TurnResponse>)));
    expect(Object.keys(s3.turns)).toEqual(["1", "3"]);
    expect(run(s3, start).turns).toEqual({});
  });
  it("a reply without timing (old backend) keeps none", () => {
    const s0 = run(initWelcomeTest(), start);
    expect(run(s0, result(s0, reply(["a"]))).turns).toEqual({});
  });
  it.each<[string, TurnMeta, string]>([
    ["paced", META,
      "complex · read 1.5s + think 6s = 7.5s · AI took 3.2s · wait 4.3s · typing 2s + 3.2s · facts checked · asked job"],
    ["no Jev, timing off", { ...META, jev: null, extract_ran: false, asked: null,
      pace: { ...META.pace, on: false, kind: "standard", typing_s: [] } },
      "standard (no Jev) · read 1.5s + think 6s = 7.5s · AI took 3.2s · timing off, would wait 4.3s · typing 0s · facts skipped · asked nothing"],
  ])("paceLine: %s", (_n, meta, want) => {
    expect(paceLine(meta)).toBe(want);
  });
});

describe("pickLine: which offer and price the close would send", () => {
  it.each<[string, Parameters<typeof pickLine>[0], string]>([
    ["older backend: standard, no why", { text: "t", price_cents: 1500, media_ids: [1, 2] }, "Standard · $15 · 2 media"],
    ["Jev picked an offer", { text: "t", price_cents: 9500, media_ids: [1, 2, 3], offer: "feet", why: "Jev feet (0.80)" },
      "Offer: feet · $95 · 3 media · Jev feet (0.80)"],
    ["fell back", { text: "t", price_cents: 14500, media_ids: [1], offer: null, why: "Jev failed: standard" },
      "Standard · $145 · 1 media · Jev failed: standard"],
  ])("%s", (_name, ppv, want) => {
    expect(pickLine(ppv)).toBe(want);
  });
});
