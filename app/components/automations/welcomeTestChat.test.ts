import { describe, expect, it } from "vitest";

import {
  automationWelcome, botLine, buildTurnPayload, canAttach, canBuy, canSend, chatTitle, droppedRequest, earlyLine, endError, endLine, fanCardRows, FAN_NAME_MAX, FAN_TEXT_MAX, gifLine, graduatedMark, initWelcomeTest, latestRating, nextPick, paceLine, pickLine,
  progressLine, rateLine, rejoining, sellLine, settingsLine, signalLine, welcomeTestReducer,
  type Part, type RateView, type SellView, type SignalView, type TurnMeta, type TurnResponse, type WelcomeTestAction, type WelcomeTestState,
} from "./welcomeTestChat";

const run = (s: WelcomeTestState, ...actions: WelcomeTestAction[]) => actions.reduce(welcomeTestReducer, s);
const start: WelcomeTestAction = { type: "start", chatId: "c1" };
const typed = (text: string): WelcomeTestAction => ({ type: "edit", text });
const reply = (parts: Part[], over: Partial<TurnResponse> = {}): TurnResponse =>
  ({ done: false, parts, fan_state: { turn_counter: 1 }, facts: {}, fan_msg_n: 0, cutoff: 10, typing_s: [], ...over } as TurnResponse);
const PPV = { text: "a lil gift", price_cents: 1500, media_ids: [11] };
const closed = (ppv: typeof PPV | null): TurnResponse =>
  ({ done: true, reason: "cutoff", closing_ppv: ppv, fan_state: {}, facts: { real_name: "Mike" }, fan_msg_n: 10, cutoff: 10, typing_s: [] });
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
    expect(buildTurnPayload(s, "acc")).toEqual({ account_id: "acc", chat_id: "c1", messages: [], fan_state: {}, fan_name: "JerkKing6767" });
  });

  it("start with a welcome asks the service to render it, the rendered line is our first bubble; his reply sends both", () => {
    const s0 = run(initWelcomeTest(), typed("x"), { type: "start", chatId: "c1", welcome: "  hey {name} " });
    expect(s0).toMatchObject({ chatId: "c1", messages: [], inFlight: true, text: "", seq: 1 });
    expect(buildTurnPayload(s0, "acc")).toMatchObject({ messages: [], welcome: "hey {name}", fan_name: "JerkKing6767" });
    const s = run(s0, result(s0, reply(["hey Mike"], { fan_state: {} })));
    expect(s).toMatchObject({ messages: [{ dir: "out", text: "hey Mike" }], inFlight: false });
    expect(canSend(run(s, typed("hi")))).toBe(true);
    const sent = run(s, typed("hi"), { type: "send" });
    expect(sent.inFlight).toBe(true);
    expect(buildTurnPayload(sent, "acc")?.messages).toEqual([{ dir: "out", text: "hey Mike" }, { dir: "in", text: "hi" }]);
    expect(buildTurnPayload(sent, "acc")).not.toHaveProperty("welcome");
  });

  it("a blank welcome falls back to the AI opening the chat", () => {
    expect(run(initWelcomeTest(), { type: "start", chatId: "c1", welcome: "  " })).toMatchObject({ messages: [], inFlight: true });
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

  it.each([
    ["not_set", { why: "not_set" }, "Chat ended (no closing PPV set)", null],
    ["not_described", { why: "not_described", items: 3099, described: 0 }, null,
      { text: "No closing PPV: none of the 3,099 vault items are described yet, so there is nothing to sell. Describe the vault first.", describe: true }],
    ["empty vault", { why: "not_described", items: 0, described: 0 }, null,
      { text: "No closing PPV: the vault has no pics or vids yet, so there is nothing to sell.", describe: false }],
    ["no_tease", { why: "no_tease", items: 3099, described: 40 }, null,
      { text: "No closing PPV: only 40 of the 3,099 vault items are described and none fits a tease PPV. Describe more of the vault.", describe: true }],
    ["no_tease all described", { why: "no_tease", items: 5, described: 5 }, null,
      { text: "No closing PPV: only 5 of the 5 vault items are described and none fits a tease PPV. Describe more of the vault.", describe: false }],
    ["nothing_left", { why: "nothing_left", items: 30, described: 30 }, null,
      { text: "No closing PPV: everything in the folders this rule sells from was already sent to him or he owns it.", describe: false }],
  ] as const)("no closing PPV, %s", (_name, missing, line, err) => {
    const s0 = run(opened(), typed("hey"), { type: "send" });
    const s = run(s0, result(s0, { ...closed(null), closing_missing: missing } as TurnResponse));
    expect(s.ended?.missing).toEqual(missing);
    expect(endLine(s)).toBe(line);
    expect(endError(s)).toEqual(err);
  });

  it("a closing PPV that landed never shows the missing error", () => {
    const s0 = run(opened(), typed("hey"), { type: "send" });
    const s = run(s0, result(s0, { ...closed(PPV), closing_missing: { why: "not_described", items: 3 } } as TurnResponse));
    expect(endError(s)).toBeNull();
    expect(endLine(s)).toBe("Chat ended — your team takes over");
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

  const drop = (s: WelcomeTestState, visible: boolean, error = "Load failed"): WelcomeTestAction =>
    ({ type: "dropped", chatId: "c1", seq: s.seq, error, visible });

  it.each<[string, boolean, WelcomeTestAction[], { inFlight: boolean; error: string | null; rejoin: boolean }]>([
    ["dropped while visible re-posts at once", true, [], { inFlight: true, error: null, rejoin: true }],
    ["dropped while hidden waits", false, [], { inFlight: true, error: null, rejoin: false }],
    ["dropped while hidden re-posts when shown", false, [{ type: "visible" }], { inFlight: true, error: null, rejoin: true }],
    ["a second drop of the re-post shows the error", true, [{ type: "dropped", chatId: "c1", seq: 2, error: "Load failed", visible: true }],
      { inFlight: false, error: "Load failed", rejoin: false }],
  ])("%s", (_n, visible, then, want) => {
    const s0 = run(opened(), typed("hey"), { type: "send" });
    const s = run(s0, drop(s0, visible), ...then);
    expect(s).toMatchObject({ inFlight: want.inFlight, error: want.error, seq: s0.seq, messages: s0.messages });
    expect(rejoining(s)).toBe(want.rejoin);
    expect(buildTurnPayload(s, "acc")).toEqual(buildTurnPayload(s0, "acc"));
  });

  it.each<[string, (s: WelcomeTestState) => WelcomeTestAction]>([
    ["another chat", (s) => ({ type: "dropped", chatId: "old", seq: s.seq, error: "x", visible: true })],
    ["an older seq", (s) => ({ type: "dropped", chatId: "c1", seq: s.seq - 1, error: "x", visible: true })],
  ])("ignores a drop from %s", (_n, act) => {
    const s = run(opened(), typed("hey"), { type: "send" });
    expect(welcomeTestReducer(s, act(s))).toBe(s);
  });

  it("visible without a dropped request does nothing", () => {
    const s = run(opened(), typed("hey"), { type: "send" });
    expect(welcomeTestReducer(s, { type: "visible" })).toBe(s);
    const idle = opened();
    expect(welcomeTestReducer(idle, { type: "visible" })).toBe(idle);
  });

  it.each<[string, unknown, boolean]>([
    ["network TypeError", new TypeError("Load failed"), true],
    ["abort", new DOMException("aborted", "AbortError"), true],
    ["gateway 504 page", { status: 504, body: "<html>timeout</html>" }, true],
    ["server 502 with detail", { status: 502, body: { detail: "The AI reply failed. Retry." } }, false],
    ["409 busy", { status: 409, body: { detail: "A test chat for this creator is still replying." } }, false],
    ["429 cap", { status: 429, body: null }, false],
    ["503 empty", { status: 503, body: "" }, true],
    ["500 without detail", { status: 500, body: "Internal Server Error" }, false],
    ["server 504 deadline with detail", { status: 504, body: { detail: "The AI reply took too long. Retry." } }, false],
    ["client bug", new Error("x is undefined"), false],
    ["null rejection", null, false],
  ])("droppedRequest: %s", (_n, e, want) => {
    expect(droppedRequest(e)).toBe(want);
  });
});

describe("graduated marker", () => {
  it("a silent graduated turn marks his line once; a later silent turn adds none until she speaks again", () => {
    const s1 = run(opened(), typed("thanks"), { type: "send" });
    const s2 = run(s1, result(s1, reply([], { graduated: true })));
    expect(s2.marks).toEqual([2]);
    const s3 = run(s2, typed("ok"), { type: "send" });
    const s4 = run(s3, result(s3, reply([], { graduated: true })));
    expect(s4.marks).toEqual([2]);
    const s5 = run(s4, typed("cheaper?"), { type: "send" });
    const s6 = run(s5, result(s5, reply(["u already got my discount"])));
    const s7 = run(s6, typed("nah"), { type: "send" });
    expect(run(s7, result(s7, reply([], { graduated: true }))).marks).toEqual([2, 6]);
    expect(run(s4, start).marks).toEqual([]);
    expect(graduatedMark(s2)).toContain("any message while one discount is unbought");
  });

  it.each<["any" | "ask" | "never", string]>([
    ["any", "Welcome chat ends here — the fan moves to the normal chat automations; a bot question or any message while one discount is unbought re-opens it"],
    ["ask", "Welcome chat ends here — the fan moves to the normal chat automations; only a bot question or a cheaper-price ask re-opens it"],
    ["never", "Welcome chat ends here — the fan moves to the normal chat automations; 2nd discount is off, only a bot question re-opens it"],
  ])("the mark follows the server's 2nd-discount setting: %s", (reopen, want) => {
    const s1 = run(opened(), typed("thanks"), { type: "send" });
    const s2 = run(s1, result(s1, reply([], { graduated: true, reopen })));
    expect(s2.reopen).toBe(reopen);
    expect(graduatedMark(s2)).toBe(want);
    const s3 = run(s2, typed("ok"), { type: "send" });
    expect(run(s3, result(s3, reply(["hm"]))).reopen).toBe(reopen);
  });

  it("a silent turn without graduated adds no marker", () => {
    const s1 = run(opened(), typed("thanks"), { type: "send" });
    expect(run(s1, result(s1, reply([]))).marks).toEqual([]);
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
  it.each<[Record<string, string | boolean>, Record<string, string>]>([
    [{}, { Name: "—", Age: "—", City: "—", Country: "—", Job: "—", Hobbies: "—", Lately: "—", Into: "—", Likes: "—" }],
    [{ real_name: "Mike", his_age: "31" }, { Name: "Mike", Age: "31", City: "—" }],
    [{ home_city: "Austin", likes_ass: true, likes_boobs: true }, { City: "Austin", Likes: "boobs, ass" }],
    [{ occupation: "", home_country: "USA" }, { Job: "—", Country: "USA" }],
  ])("fanCardRows(%j)", (facts, want) => {
    const rows = fanCardRows(facts);
    expect(rows.map(([k]) => k)).toEqual(["Name", "Age", "City", "Country", "Job", "Hobbies", "Lately", "Into", "Likes"]);
    expect(Object.fromEntries(rows)).toMatchObject(want);
  });
  it("progress shows his count against the cutoff once known", () => {
    expect(progressLine(initWelcomeTest())).toBeNull();
    expect(progressLine(opened())).toBe("Fan messages 0/10");
  });
});

describe("automationWelcome", () => {
  const rule = (over: object) => ({ kind: "send_welcome", is_enabled: true, payload: {}, ...over });
  it.each<[string, object[], string | null]>([
    ["no rules", [], null],
    ["no message", [rule({})], null],
    ["string message", [rule({ payload: { message: " hi bb " } })], "hi bb"],
    ["first non-blank variant", [rule({ payload: { message: ["", "one", "two"] } })], "one"],
    ["disabled rule", [rule({ is_enabled: false, payload: { message: "hi" } })], null],
    ["other kind", [rule({ kind: "welcome_chatter_for_info", payload: { message: "hi" } })], null],
  ])("%s", (_, rules, want) => {
    expect(automationWelcome(rules as Parameters<typeof automationWelcome>[0])).toBe(want);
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
    ["emoji report", { ...META, emoji: "emoji kept (Remove emojis off)" },
      "complex · read 1.5s + think 6s = 7.5s · AI took 3.2s · wait 4.3s · typing 2s + 3.2s · facts checked · asked job · emoji kept (Remove emojis off)"],
  ])("paceLine: %s", (_n, meta, want) => {
    expect(paceLine(meta)).toBe(want);
  });
});

describe("which Jev question fired on a bot line", () => {
  const FIRED = { fired: ["price_reaction"], fallback: null };
  it("is kept under the last bubble of that reply, and a new chat clears it", () => {
    const s0 = run(initWelcomeTest(), start);
    const s1 = run(s0, result(s0, reply(["a", "b"], { signal: FIRED })));
    expect(s1.signals).toEqual({ 1: FIRED });
    const s2 = run(s1, typed("hi"), { type: "send" });
    expect(run(s2, result(s2, reply(["c"]))).signals).toEqual({ 1: FIRED });
    expect(run(s1, start).signals).toEqual({});
  });
  it.each<[string, SignalView | null | undefined, string | null]>([
    ["question fired", FIRED, "price: wants lower"],
    ["Jev out", { fired: [], fallback: "timeout" }, "Jev out · timeout"],
    ["Jev out and fired", { fired: ["price_reaction"], fallback: "no_key" }, "price: wants lower · Jev out · no key"],
    ["question asked, nothing fired", { fired: [], fallback: null }, null],
    ["no question due", { fired: [], fallback: "not_due" }, null],
    ["old backend", undefined, null],
  ])("signalLine: %s", (_n, sig, want) => {
    expect(signalLine(sig)).toBe(want);
  });
});

describe("GIF parts", () => {
  it("a GIF part becomes a GIF bubble; the payload sends it back as an empty out line", () => {
    const s0 = run(initWelcomeTest(), start);
    const s1 = run(s0, result(s0, reply(["haha", { gif: "g1", tag: "laugh" }])));
    expect(s1.messages).toEqual([{ dir: "out", text: "haha" }, { dir: "out", text: "", gif: "g1", tag: "laugh" }]);
    const s2 = run(s1, typed("lol"), { type: "send" });
    expect(buildTurnPayload(s2, "acc")?.messages).toEqual([
      { dir: "out", text: "haha" }, { dir: "out", text: "" }, { dir: "in", text: "lol" }]);
  });
  it.each<[string, TurnMeta["gif"], string | null]>([
    ["old backend", undefined, null],
    ["forced with delay", { mode: "force", why: "#1, Jev fits 0.90 ≥ 0.70", tag: "sleepy", delay_s: 3.48 },
      "GIF sent (#1, Jev fits 0.90 ≥ 0.70) · sleepy after 3.5s"],
    ["forced, writer added none", { mode: "force", why: "#1, Jev fits 0.90 ≥ 0.70", tag: null },
      "GIF sent (#1, Jev fits 0.90 ≥ 0.70) · writer added none"],
    ["skipped", { mode: "skip", why: "GIFs off", tag: null }, "no GIF (GIFs off)"],
    ["ladder GIF sent", { mode: "force", why: "#2, Jev fits 0.83 ≥ 0.80", tag: "flirty", delay_s: 2.04 },
      "GIF sent (#2, Jev fits 0.83 ≥ 0.80) · flirty after 2s"],
    ["ladder GIF held", { mode: "held", why: "#2 needs 0.80, fits 0.74", tag: null }, "GIF held (#2 needs 0.80, fits 0.74)"],
    ["ladder done", { mode: "skip", why: "ladder done, 3 sent", tag: null }, "no GIF (ladder done, 3 sent)"],
    ["GIF replaces text", { mode: "force_solo", why: "5%", tag: "laugh" }, "GIF replaces text (5%) · sent laugh"],
  ])("gifLine: %s", (_n, gif, want) => {
    expect(gifLine({ ...META, gif })).toBe(want);
  });
});

describe("pickLine: which offer and price the close would send", () => {
  it.each<[string, Parameters<typeof pickLine>[0], string]>([
    ["older backend: standard, no why", { text: "t", price_cents: 1500, media_ids: [1, 2] }, "Standard · $15 · 2 media"],
    ["Jev picked an offer", { text: "t", price_cents: 9500, media_ids: [1, 2, 3], offer: "feet", why: "Jev feet (0.80)" },
      "Offer: feet · $95 · 3 media · Jev feet (0.80)"],
    ["fell back", { text: "t", price_cents: 14500, media_ids: [1], offer: null, why: "Jev failed: standard" },
      "Standard · $145 · 1 media · Jev failed: standard"],
    ["a tease bundle", { text: "t", price_cents: 9500, media_ids: [1, 2, 3], offer: "feet", why: "Jev feet (0.80)",
      bundle: { photos: 2, videos: 1 } }, "Offer: feet · $95 · bundle 2 pics + 1 vid · Jev feet (0.80)"],
  ])("%s", (_name, ppv, want) => {
    expect(pickLine(ppv)).toBe(want);
  });
});

const SELL: SellView = { arm: "sell", n: 3, parts: ["made this thinking of u 🙈", "dont make me wait too long 🥺"], typing_s: [1, 2] };

describe("sell bubbles after the closing PPV", () => {
  const close = (r: TurnResponse) => { const s = run(opened(), typed("x"), { type: "send" }); return run(s, result(s, r)); };

  it("an ended close lands the PPV, then each sell part as its own outgoing bubble, in order", () => {
    const s = close({ ...closed(PPV), sell: SELL });
    expect(s.ended).toMatchObject({ reason: "cutoff", ppv: PPV });
    expect(s.messages.slice(-3)).toEqual([
      { dir: "out", text: PPV.text, ppv: PPV }, { dir: "out", text: SELL.parts[0], sell: true }, { dir: "out", text: SELL.parts[1], sell: true },
    ]);
  });

  it("a close that keeps the rate chat going lands the PPV then the sell bubbles inline, in order", () => {
    const s = close(reply([], { closing_ppv: PPV, rate: RATE, sell: SELL, fan_state: { rate: { close_n: 3, asked_n: null } } }));
    expect(s.messages.slice(-3)).toEqual([
      { dir: "out", text: PPV.text, ppv: PPV }, { dir: "out", text: SELL.parts[0], sell: true }, { dir: "out", text: SELL.parts[1], sell: true },
    ]);
    expect(buildTurnPayload(s, "acc")?.messages.slice(-2)).toEqual(SELL.parts.map((text) => ({ dir: "out", text })));
  });

  it.each<[string, SellView]>([
    ["control", { arm: "control", n: 0, parts: [], typing_s: [] }],
    ["off", { arm: "off", n: 0, parts: [], typing_s: [] }],
  ])("%s arm: no bubbles, arm still known", (_n, sell) => {
    const s = close({ ...closed(PPV), sell });
    expect(s.messages.at(-1)).toEqual({ dir: "out", text: PPV.text, ppv: PPV });
    expect(s.sell).toEqual(sell);
  });

  it("no PPV, no sell: nothing to show; a later turn without sell keeps the arm", () => {
    expect(close({ ...closed(null), sell: null }).sell).toBeNull();
    const s0 = close(reply([], { closing_ppv: PPV, rate: RATE, sell: SELL, fan_state: { rate: { close_n: 3, asked_n: null } } }));
    const s1 = run(s0, typed("hm"), { type: "send" });
    const s = run(s1, result(s1, reply(["ok"], { rate: RATE, fan_state: { rate: { close_n: 3, asked_n: null } } })));
    expect(s.sell).toEqual(SELL);
    expect(run(s, start).sell).toBeNull();
  });

  it.each<[SellView | null, string | null]>([
    [SELL, "Sell bubbles: sell arm · N 3"],
    [{ arm: "control", n: 0, parts: [], typing_s: [] }, "Sell bubbles: control arm (split test, none sent) · N 0"],
    [{ arm: "off", n: 0, parts: [], typing_s: [] }, "Sell bubbles: off · N 0"],
    [null, null],
  ])("sellLine %j", (sell, want) => {
    expect(sellLine(sell)).toBe(want);
  });
});

const PIC = "data:image/jpeg;base64,AAAA";
const RATE: RateView = { step: "chat", turns: 0, after: 2, asked: false, bucket: null, desc: null };
const inStep = () => {
  const s0 = run(opened(), typed("hey"), { type: "send" });
  return run(s0, result(s0, reply([], { closing_ppv: PPV, rate: RATE, fan_state: { rate: { close_n: 3, asked_n: null } } })));
};
const sent = (s: WelcomeTestState, ...a: WelcomeTestAction[]) => run(s, ...a);
const pic = (s: WelcomeTestState, photo = PIC) => run(s, { type: "picking" }, { type: "attach", photo, ...nextPick(s) });

describe("rate step", () => {
  it("a close with the step on keeps the chat going: the PPV lands inline and the step shows", () => {
    const s = inStep();
    expect(s.ended).toBeNull();
    expect(s.messages.at(-1)).toEqual({ dir: "out", text: PPV.text, ppv: PPV });
    expect(rateLine(s)).toBe("Rate step: chatting · his turns 0/2 since the PPV, no buy");
    expect(canAttach(s)).toBe(true);
  });

  it.each<[string, () => WelcomeTestState, boolean]>([
    ["not started", initWelcomeTest, false],
    ["opening in flight", () => run(initWelcomeTest(), start), false],
    ["his turn before the close", opened, true],
    ["in the step", inStep, true],
    ["ended", () => { const s = run(opened(), typed("x"), { type: "send" }); return run(s, result(s, closed(null))); }, false],
    ["in flight", () => run(inStep(), typed("x"), { type: "send" }), false],
  ])("canAttach %s → %s", (_n, mk, want) => {
    expect(canAttach(mk())).toBe(want);
    const s = pic(mk());
    expect(s.photo).toBe(want ? PIC : null);
  });

  it("a photo-only turn sends the photo once; the transcript never carries it", () => {
    const s1 = sent(pic(inStep()), { type: "send" });
    expect(s1.messages.at(-1)).toEqual({ dir: "in", text: "", photo: PIC });
    const body = buildTurnPayload(s1, "acc");
    expect(body?.photo).toBe(PIC);
    expect(body?.messages.at(-1)).toEqual({ dir: "in", text: "" });
    const s2 = run(s1, result(s1, reply(["lol cute dog"], { rate: { ...RATE, step: "rate", bucket: "not_dick_pic" } })));
    expect(buildTurnPayload(run(s2, typed("ok"), { type: "send" }), "acc")).not.toHaveProperty("photo");
    expect(rateLine(s2)).toBe("Rate step: rating his pic · his turns 0/2 since the PPV, no buy · Jev: not_dick_pic");
  });

  it("his photo's description rides on its bubble into every later turn", () => {
    const s1 = sent(pic(inStep()), typed("me"), { type: "send" });
    const s2 = run(s1, result(s1, reply(["lol a statue"], { photo_desc: "a marble statue" })));
    expect(s2.messages.at(-2)).toEqual({ dir: "in", text: "me", photo: PIC, desc: "a marble statue" });
    const body = buildTurnPayload(run(s2, typed("I just did"), { type: "send" }), "acc");
    expect(body?.messages.at(-3)).toEqual({ dir: "in", text: "me", desc: "a marble statue" });
    expect(body?.messages.at(-1)).toEqual({ dir: "in", text: "I just did" });
  });

  it("an unclear pic shows the clearer-pic ask and Jev's odds", () => {
    const s1 = sent(pic(inStep()), { type: "send" });
    const rate = { ...RATE, step: "reask" as const, bucket: "unclear", probs: { unclear: 0.6, nice: 0.3 } };
    const s2 = run(s1, result(s1, reply(["send a clearer one"], { rate })));
    expect(rateLine(s2)).toBe(
      "Rate step: asked for a clearer pic · his turns 0/2 since the PPV, no buy · Jev: unclear · odds: unclear 0.60, nice 0.30");
  });

  it("a preset pick attaches only if it is still the latest pick in the same chat", () => {
    const s0 = inStep();
    const p1 = nextPick(s0).pick;
    expect(nextPick(s0)).toEqual({ chatId: "c1", pick: s0.picking + 1 });
    const s1 = run(s0, { type: "picking" });
    expect(run(s1, { type: "attach", photo: PIC, chatId: "c1", pick: p1 }).photo).toBe(PIC);
    const s2 = run(s1, { type: "picking" });
    expect(run(s2, { type: "attach", photo: PIC, chatId: "c1", pick: p1 }).photo).toBeNull();
    expect(run(pic(s1, "data:image/jpeg;base64,BB"), { type: "attach", photo: PIC, chatId: "c1", pick: p1 }).photo)
      .toBe("data:image/jpeg;base64,BB");
    const other = run(s1, { type: "start", chatId: "c2" });
    expect(run(other, { type: "attach", photo: PIC, chatId: "c1", pick: other.picking }).photo).toBeNull();
    const token = nextPick(s0);
    const restarted = run(s0, { type: "picking" }, { type: "start", chatId: "c2" });
    expect(run(restarted, { type: "attach", photo: PIC, ...token }).photo).toBeNull();
  });

  it("detach drops the attached photo", () => {
    const s = run(pic(inStep()), { type: "detach" });
    expect(s.photo).toBeNull();
    expect(canSend(s)).toBe(false);
  });

  it("he bought: the turn carries bought and ends the chat", () => {
    const s1 = run(inStep(), { type: "bought" });
    expect(s1.inFlight).toBe(true);
    expect(buildTurnPayload(s1, "acc")?.bought).toBe(true);
    const s2 = run(s1, result(s1, { ...closed(null), reason: "bought" } as TurnResponse));
    expect(endLine(s2)).toBe("He bought the PPV — graduated, your team takes over");
    expect(buildTurnPayload(s2, "acc")).not.toHaveProperty("bought");
  });

  it("a rating ends with the rating bubble then the discount PPV", () => {
    const disc = { text: "ok u get 60% off", price_cents: 600, media_ids: [11], pct: 60 };
    const s1 = sent(pic(inStep()), typed("here"), { type: "send" });
    const r = { ...closed(null), reason: "rated", parts: ["wow\n9/10"],
      rate: { ...RATE, step: "rate", bucket: "big", desc: "a penis", discount_ppv: disc } } as TurnResponse;
    const s2 = run(s1, result(s1, r));
    expect(s2.messages.slice(-2)).toEqual([{ dir: "out", text: "wow\n9/10" }, { dir: "out", text: disc.text, ppv: disc }]);
    expect(endLine(s2)).toBe("Rated + discount PPV sent — graduated, your team takes over");
    expect(rateLine(s2)).toContain("Jev: big · saw: a penis");
    const rBot = { ...closed(null), reason: "rated", parts: ["wow\n9/10"],
      bot: { step: "rated", bucket: "big", desc: "a penis", discount_ppv: disc } } as TurnResponse;
    expect(endLine(run(s1, result(s1, rBot)))).toBe("Rated + discount PPV sent — graduated, your team takes over");
  });

  it.each<[string, string]>([
    ["flagged", "Pic flagged for a human — no reply, fan paused, nothing stored"],
    ["no_pic", "No pic after the ask — graduated, your team takes over"],
    ["rerated", "Re-rated against his last pic, no second discount — graduated, your team takes over"],
    ["graduated", "Graduated — your team takes over"],
    ["rated", "Rated — no discount available, your team takes over"],
    ["stop", "He asked to stop — no reply, fan skip-listed"],
  ])("endLine %s", (reason, want) => {
    const s1 = run(inStep(), typed("x"), { type: "send" });
    expect(endLine(run(s1, result(s1, { ...closed(null), reason } as TurnResponse)))).toBe(want);
  });

  it("after the ask the step line counts from the ask", () => {
    const s1 = run(inStep(), typed("x"), { type: "send" });
    const s2 = run(s1, result(s1, reply(["send me a pic"], { rate: { ...RATE, step: "ask", asked: true, turns: 2 } })));
    const s3 = run(s2, typed("y"), { type: "send" });
    const s4 = run(s3, result(s3, reply(["hehe"], { rate: { ...RATE, asked: true, turns: 1 } })));
    expect(rateLine(s4)).toBe("Rate step: asked, waiting for a pic · his turns 1/2 since the ask");
  });

  it.each<[string, Partial<RateView>, string]>([
    ["haggle offer", { step: "offer", asked: true, trigger: "haggle", arm: "offer", nudges: 0, nudge_cap: 0 },
      "Rate step: offered a discount for his pic · discount ask → rate offer · arm offer · his turns 0/2 since the ask"],
    ["content offer", { step: "offer", asked: true, trigger: "content", arm: "offer" },
      "Rate step: offered a discount for his pic · content ask → rate offer · arm offer · his turns 0/2 since the ask"],
    ["tease", { step: "tease", turns: 1, trigger: "haggle", arm: "tease" },
      "Rate step: teased, discount offer next · discount ask → rate offer · arm tease · his turns 1/2 since the PPV, no buy"],
    ["nudge after the tease arm", { step: "nudge", asked: true, turns: 1, trigger: "haggle", arm: "tease", nudges: 1, nudge_cap: 2 },
      "Rate step: nudged him for his pic · discount ask → rate offer · arm tease · nudge 1/2 · his turns 1/2 since the ask"],
    ["nudge after a plain ask", { step: "nudge", asked: true, turns: 1, trigger: null, arm: null, nudges: 1, nudge_cap: 2 },
      "Rate step: nudged him for his pic · nudge 1/2 · his turns 1/2 since the ask"],
    ["nudges off", { step: "chat", asked: true, turns: 1, trigger: "haggle", arm: "offer", nudges: 0, nudge_cap: 0 },
      "Rate step: asked, waiting for a pic · discount ask → rate offer · arm offer · his turns 1/2 since the ask"],
    ["re-ask counts toward the no-pic discount", { step: "ask", asked: true, turns: 0, asks: 2, ask_cap: 2 },
      "Rate step: asked for a pic · asks 2/2, then discount anyway · his turns 0/2 since the ask"],
    ["no-pic discount sent", { step: "rated_nopic", asked: true, turns: 2, asks: 2, ask_cap: 2 },
      "Rate step: no pic after the asks, discount PPV sent anyway — graduated · asks 2/2, then discount anyway · his turns 2/2 since the ask"],
    ["old backend: no haggle keys", { step: "offer", asked: true },
      "Rate step: offered a discount for his pic · his turns 0/2 since the ask"],
  ])("rate line: %s", (_n, over, want) => {
    const s1 = run(inStep(), typed("x"), { type: "send" });
    const s2 = run(s1, result(s1, reply(["hey"], { rate: { ...RATE, ...over } })));
    expect(rateLine(s2)).toBe(want);
  });

  it("the nudge count rides in fan_state back to the next turn", () => {
    const s1 = run(inStep(), typed("nah"), { type: "send" });
    const fan_state = { rate: { close_n: 3, asked_n: 5, nudges: 1, ask_trigger: "haggle", haggle_arm: "offer" } };
    const s2 = run(s1, result(s1, reply(["c'mon"], { fan_state, rate: { ...RATE, step: "nudge", asked: true, nudges: 1, nudge_cap: 2 } })));
    expect(buildTurnPayload(run(s2, typed("no"), { type: "send" }), "acc")?.fan_state).toEqual(fan_state);
  });
});

describe("early close", () => {
  const ask = (s: WelcomeTestState, r: TurnResponse) => {
    const s1 = run(s, typed("send me a pic"), { type: "send" });
    return run(s1, result(s1, r));
  };
  const closeTurn = { step: "close" as const, asked_n: 8 };
  it.each<[string, TurnResponse[], string | null]>([
    ["no early view", [reply(["hey"])], null],
    ["tease turn", [reply(["mm patience"], { early: { step: "tease", asked_n: 8 } })],
      "early close: asked for pic at 8 · teasing, closing PPV next"],
    ["close turn", [{ ...closed(PPV), reason: "early_ask", early: closeTurn } as TurnResponse], "early close: asked for pic at 8"],
    ["close keeps the trigger on the next rate-step turn",
      [reply([], { closing_ppv: PPV, early: closeTurn }), reply(["hehe"], { early: null })], "early close: asked for pic at 8"],
  ])("%s", (_n, rs, want) => {
    expect(earlyLine(rs.reduce(ask, opened()))).toBe(want);
  });

  it("the close turn lands the PPV bubble and a new chat drops the line", () => {
    const s = ask(opened(), reply([], { closing_ppv: PPV, early: closeTurn }));
    expect(s.messages.at(-1)).toEqual({ dir: "out", text: PPV.text, ppv: PPV });
    expect(earlyLine(run(s, { type: "start", chatId: "c2" }))).toBeNull();
  });
});

describe("bot opener", () => {
  const LINES = ["hahahah im a bot", "send me a dic pic and im gonna rate it", "bet bots cant do that lololo"];
  const botSent = () => {
    const s0 = run(initWelcomeTest(), start);
    const s1 = run(s0, result(s0, reply(["heyy"])), typed("hi"), { type: "send" });
    return run(s1, result(s1, reply(LINES, {
      fan_state: { turn_counter: 2, bot: { asked_n: 3, rated: false } },
      bot: { step: "opener", bucket: null, desc: null },
    })));
  };

  it("the payload never carries a bot opener switch", () => {
    expect(buildTurnPayload(run(initWelcomeTest(), start), "acc")).not.toHaveProperty("bot_opener");
  });

  it("the bot lines land as three verbatim bubbles and open the photo button (no buy button)", () => {
    const s = botSent();
    expect(s.messages.slice(-3)).toEqual(LINES.map((text) => ({ dir: "out", text })));
    expect(botLine(s)).toBe("Bot opener: sent the bot lines, waiting for a pic");
    expect(canAttach(s)).toBe(true);
    expect(canBuy(s)).toBe(false);
  });

  it("no pic after the package asks: the 2nd discount shows on the bot line", () => {
    const s2 = run(botSent(), typed("nah"), { type: "send" });
    const s3 = run(s2, result(s2, reply([], {
      fan_state: { turn_counter: 3, bot: { asked_n: 3, rated_ask: true, pic_asks: 2, nopic: true } },
      bot: { step: "rated_nopic", bucket: null, desc: null,
             discount_ppv: { text: "x", price_cents: 600, media_ids: [1], pct: 60 } },
    })));
    expect(botLine(s3)).toBe("Bot opener: no pic after the asks, 2nd discount sent anyway · 2nd discount PPV sent ($6, 60% off)");
  });

  it("once rated the line shows the Jev bucket and the photo button stays for a re-rate", () => {
    const s1 = run(pic(botSent()), { type: "send" });
    const s2 = run(s1, result(s1, reply(["wow\n9/10"], {
      fan_state: { turn_counter: 3, bot: { asked_n: 3, rated: true } },
      bot: { step: "rated", bucket: "big", desc: "a penis" },
    })));
    expect(botLine(s2)).toBe("Bot opener: rated his pic · Jev: big · saw: a penis");
    expect(canAttach(s2)).toBe(true);
    const s3 = run(pic(s2), { type: "send" });
    expect(buildTurnPayload(s3, "acc")?.photo).toBe(PIC);
    const s4 = run(s3, result(s3, reply(["ooo u want another rate 😏\n9/10"], {
      fan_state: { turn_counter: 4, bot: { asked_n: 3, rated: true } },
      bot: { step: "rerated", bucket: "big", desc: "another" },
    })));
    expect(botLine(s4)).toBe("Bot opener: re-rated his new pic against the last · Jev: big · saw: another");
  });

  it("a rated fan's bot ask, then his package pic, reads in the bot line with the photo kind", () => {
    const rated = { asked_n: 3, rated: true, rated_ask: true };
    const s0 = run(initWelcomeTest(), start);
    const sent = run(s0, result(s0, reply(["heyy"])), typed("r u a bot"), { type: "send" });
    const s1 = run(sent, result(sent, reply(["ok im a bot"], {
      fan_state: { turn_counter: 2, bot: rated }, bot: { step: "rated_ask", bucket: null, desc: null },
    })));
    expect(botLine(s1)).toBe("Bot opener: already rated, sent the rated-fan lines, waiting for a face + dick pic");
    expect(canAttach(s1)).toBe(true);
    const s2 = run(pic(s1), { type: "send" });
    const s3 = run(s2, result(s2, reply(["wow\n9/10"], {
      fan_state: { turn_counter: 3, bot: rated },
      bot: { step: "rerated", bucket: "big", desc: "a statue", kind: "package" },
    })));
    expect(botLine(s3)).toBe("Bot opener: re-rated his new pic against the last · Jev: big · photo: package · saw: a statue");
  });

  it("the rating JSON stays after the bot view clears and a re-rate replaces it; New chat drops it", () => {
    const s1 = run(pic(botSent()), { type: "send" });
    const first = { verdict: "rated", jev: { probs: { big: 0.8 } } };
    const fan_state = { turn_counter: 3, bot: { asked_n: 3, rated: true } };
    const s2 = run(s1, result(s1, reply(["wow"], { fan_state, bot: { step: "rated", bucket: "big", desc: "a", json: first } })));
    expect(s2.ratingJson).toEqual(first);
    const s3 = run(s2, typed("thx"), { type: "send" });
    const s4 = run(s3, result(s3, reply(["hehe"], { fan_state })));
    expect(s4.bot).toBeNull();
    expect(s4.ratingJson).toEqual(first);
    const s5 = run(pic(s4), { type: "send" });
    const again = { verdict: "rerated", changes: ["looks thicker"] };
    const s6 = run(s5, result(s5, reply(["again"], { fan_state, bot: { step: "rerated", bucket: "big", desc: "b", json: again } })));
    expect(s6.ratingJson).toEqual(again);
    expect(run(s6, start).ratingJson).toBeNull();
  });

  it("a discounted fan stays open: silent turn, cheaper ask → package pic → 2nd discount PPV, then silent turns", () => {
    const disc = { text: "ok u get 60% off", price_cents: 600, media_ids: [11], pct: 60 };
    const s1 = sent(pic(inStep()), typed("here"), { type: "send" });
    const settled = { rate: { close_n: 3, asked_n: null, discounts: 1 } };
    const s2 = run(s1, result(s1, reply(["wow\n9/10"], {
      fan_state: settled, rate: { ...RATE, step: "rated", bucket: "big", desc: "a penis", discount_ppv: disc },
    })));
    expect(s2.messages.slice(-2)).toEqual([{ dir: "out", text: "wow\n9/10" }, { dir: "out", text: disc.text, ppv: disc }]);
    expect(s2.ended).toBeNull();
    expect(rateLine(s2)).toContain("Rate step: rated, discount PPV sent — his next message gets a reply + the 2nd discount ask");
    const lines = (["ask", "never"] as const).map((reopen) => rateLine({ ...s2, reopen }));
    expect(lines[0]).toContain("Rate step: rated, discount PPV sent — graduated, only a bot or cheaper-price ask gets a reply");
    expect(lines[1]).toContain("Rate step: rated, discount PPV sent — graduated, only a bot question gets a reply");
    expect(canBuy(s2)).toBe(false);
    const quiet = run(s2, typed("thanks"), { type: "send" });
    const s2b = run(quiet, result(quiet, reply([], { fan_state: settled })));
    expect(s2b.ended).toBeNull();
    expect(s2b.messages).toHaveLength(s2.messages.length + 1);
    expect(canSend(run(s2b, typed("cheaper?")))).toBe(true);
    const s3 = run(s2b, typed("cheaper?"), { type: "send" });
    const asked = { ...settled, bot: { asked_n: 9, rated: false, rated_ask: true, discount_ask: true } };
    const s4 = run(s3, result(s3, reply(["u already got my discount 😏", "send both"], {
      fan_state: asked, bot: { step: "rated_ask", bucket: null, desc: null },
    })));
    expect(s4.messages.filter((b) => b.ppv)).toHaveLength(2);
    const s5 = run(pic(s4), { type: "send" });
    const s6 = run(s5, result(s5, reply(["wow\n10/10"], {
      fan_state: { rate: { ...settled.rate, discounts: 2 }, bot: { ...asked.bot, rated: true } },
      bot: { step: "rerated", bucket: "big", desc: "both", kind: "package", discount_ppv: disc },
    })));
    expect(s6.messages.slice(-2)).toEqual([{ dir: "out", text: "wow\n10/10" }, { dir: "out", text: disc.text, ppv: disc }]);
    expect(botLine(s6)).toBe(
      "Bot opener: re-rated his new pic against the last · 2nd discount PPV sent ($6, 60% off) · Jev: big · photo: package · saw: both");
    const s7 = run(s6, typed("ok"), { type: "send" });
    const s8 = run(s7, result(s7, reply([], { fan_state: s6.fanState })));
    expect(s8.messages.filter((b) => b.ppv)).toHaveLength(3);
    expect(s8.ended).toBeNull();
    expect(endLine(s8)).toBeNull();
    expect(canSend(run(s8, typed("cheaper?")))).toBe(true);
  });

  it.each<["blocked" | "no_keys", string]>([
    ["blocked", "Bot opener: skipped: the persona forbids admitting AI"],
    ["no_keys", "Bot opener: skipped: no Qwen/Jev key"],
  ])("skip %s", (step, want) => {
    const s0 = run(initWelcomeTest(), start);
    const s1 = run(s0, result(s0, reply(["heyy"])), typed("hi"), { type: "send" });
    const s2 = run(s1, result(s1, reply(["hey u"], { bot: { step, bucket: null, desc: null } })));
    expect(botLine(s2)).toBe(want);
    expect(canAttach(s2)).toBe(true);
  });
});

describe("fan card", () => {
  const named = (name: string): WelcomeTestAction => ({ type: "fan_name", name });
  it.each<[string, WelcomeTestAction[], string]>([
    ["default", [], "JerkKing6767"],
    ["edited before Start", [named("Dave")], "Dave"],
    ["capped", [named("x".repeat(99))], "x".repeat(FAN_NAME_MAX)],
    ["renamed mid-chat", [start, named("Dave")], "Dave"],
    ["kept on New chat", [named("Dave"), start, { type: "start", chatId: "c2" }], "Dave"],
  ])("fan name: %s", (_, actions, want) => {
    expect(run(initWelcomeTest(), ...actions).fanName).toBe(want);
  });
  it("a mid-chat rename goes out on the next turn", () => {
    const s = run(opened(), named("Dave"), typed("hi"), { type: "send" });
    expect(buildTurnPayload(s, "acc")).toMatchObject({ fan_name: "Dave" });
  });
  const nicked = () => {
    const s = run(initWelcomeTest(), start);
    return run(s, result(s, reply(["hey"], { nickname: "✅Mike 25" })));
  };
  it.each<[string, () => WelcomeTestState, string]>([
    ["OF name before Start", () => initWelcomeTest(), "JerkKing6767"],
    ["follows the typed OF name", () => run(initWelcomeTest(), named(" Dave ")), "Dave"],
    ["blank name", () => run(initWelcomeTest(), named("  ")), "Fan"],
    ["server nickname once a turn lands", nicked, "✅Mike 25"],
    ["rename drops the stale nickname", () => run(nicked(), named("Dave")), "Dave"],
    ["New chat falls back to the OF name", () => run(nicked(), { type: "start", chatId: "c2" }), "JerkKing6767"],
  ])("chat title: %s", (_, make, want) => {
    expect(chatTitle(make())).toBe(want);
  });
  it("editable again after the chat ended; blank name is not sent", () => {
    const s = run(initWelcomeTest(), start);
    const ended = run(s, result(s, closed(null)), named("  "));
    expect(ended.fanName).toBe("  ");
    expect(buildTurnPayload(run(ended, { type: "start", chatId: "c2" }), "acc")).not.toHaveProperty("fan_name");
  });
  it("facts, nickname and the stored rating fill from each turn; New chat clears them", () => {
    const s = run(initWelcomeTest(), start);
    const rating = { bucket: "big", score: 8, desc: "veiny", fields: null, at: "t" };
    const s1 = run(s, result(s, reply(["hey"], {
      facts: { home_city: "Berlin" }, nickname: "Mike/Berlin", fan_state: { ratings: [rating] } })));
    expect(Object.fromEntries(fanCardRows(s1.facts)).City).toBe("Berlin");
    expect(s1.nickname).toBe("Mike/Berlin");
    expect(latestRating(s1)).toEqual(rating);
    const s2 = run(s1, { type: "start", chatId: "c2" });
    expect([s2.nickname, s2.facts, latestRating(s2)]).toEqual(["", {}, null]);
  });
});
