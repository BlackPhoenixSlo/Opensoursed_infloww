import { describe, expect, it } from "vitest";

import { NO_LINES } from "./testChatTurn";
import { buildTurnPayload, type Part, type TurnMeta, type TurnResponse } from "./welcomeTestChat";
import {
  canSendLine, canUnsendAt, initWelcomeTurn, phaseOf, welcomeTurnReducer,
  type WelcomeTurnAction, type WelcomeTurnState,
} from "./welcomeTestTurn";

const run = (s: WelcomeTurnState, ...as: WelcomeTurnAction[]) => as.reduce(welcomeTurnReducer, s);
const pace: TurnMeta["pace"] = {
  on: true, kind: "standard", read_s: 1, think_s: 2, target_s: 3, spent_s: 1, hold_s: 2, typing_s: [1, 1],
};
const reply = (parts: Part[], over: Partial<Extract<TurnResponse, { done: false }>> = {}): TurnResponse =>
  ({ done: false, parts, fan_state: {}, facts: {}, fan_msg_n: 0, cutoff: 10, typing_s: parts.map(() => 1), ...over } as TurnResponse);
const result = (s: WelcomeTurnState, r: TurnResponse): WelcomeTurnAction => ({ type: "result", chatId: "c1", seq: s.seq, result: r });
const say = (text: string): WelcomeTurnAction[] => [{ type: "edit", text }, { type: "send" }];
const next: WelcomeTurnAction = { type: "next" };
const texts = (s: WelcomeTurnState) => s.messages.map((b) => `${b.dir}:${b.text}${b.unsent ? "(unsent)" : ""}`);
const shown = (s: WelcomeTurnState) => texts(s).slice(0, s.shown);
const payloadTexts = (s: WelcomeTurnState) =>
  buildTurnPayload(s, "a1")!.messages.map((m) => `${m.dir}:${m.text}${m.unsent ? "(unsent)" : ""}`);

const opened = () => {
  const s0 = run(initWelcomeTurn(), { type: "start", chatId: "c1" });
  return run(s0, result(s0, reply(["heyy"], { fan_state: { turn_counter: 1 } })), { type: "skip" });
};
const asked = (line: string) => run(opened(), ...say(line));
const twoLines = () => {
  const s = run(asked("hi"), ...say("you there"));
  return run(s, result(s, reply(["x"])));
};
const playing = (r: TurnResponse = reply(["a", "b"], { turn: { pace, jev: null, extract_ran: false, asked: null }, fan_state: { turn_counter: 2 } })) => {
  const s = asked("hi");
  return run(s, result(s, r));
};

describe("phaseOf", () => {
  it("maps the Welcome chat onto the shared Test chat phases", () => {
    expect(phaseOf(opened())).toBe("idle");
    expect(phaseOf(asked("hi"))).toBe("thinking");
    expect(phaseOf(playing())).toBe("landing");
  });
});

describe("send while her reply plays", () => {
  it("cuts playback, keeps the bubbles that landed, and the next request carries his new line", () => {
    const mid = run(playing(), next, next);
    expect(shown(mid)).toEqual(["out:heyy", "in:hi", "out:a"]);
    expect(canSendLine(run(mid, { type: "edit", text: "wait" }))).toBe(true);
    const s = run(mid, ...say("wait"));
    expect(texts(s)).toEqual(["out:heyy", "in:hi", "out:a", "in:wait"]);
    expect(s.inFlight).toBe(true);
    expect(s.beats).toEqual([]);
    expect(payloadTexts(s)).toEqual(["out:heyy", "in:hi", "out:a", "in:wait"]);
    expect(s.fanState).toEqual({ turn_counter: 2 });
  });

  it("nothing landed yet: her whole reply is dropped and the next request plans from his state before it", () => {
    const s = run(playing(), ...say("wait"));
    expect(texts(s)).toEqual(["out:heyy", "in:hi", "in:wait"]);
    expect(s.fanState).toEqual({ turn_counter: 1 });
  });

  it("a priced bubble that had not landed is never shown after he spoke, and the state forgets it", () => {
    const disc = { text: "deal", price_cents: 500, media_ids: [1], pct: 50 };
    const r = reply(["nice"], { rate: { step: "rated", turns: 0, after: 3, asked: true, bucket: null, desc: null, discount_ppv: disc },
      fan_state: { rate: { discounts: 1 } } });
    const s = run(playing(r), ...say("wait"));
    expect(s.messages.some((b) => b.ppv)).toBe(false);
    expect(s.fanState).toEqual({ turn_counter: 1 });
  });

  it("a cut forgets the gif and the question that never landed, keeps the rest of her state", () => {
    const r = reply(["a", "what u up to?", { gif: "g1", tag: "t" }],
      { turn: { pace, jev: null, extract_ran: false, asked: "plans" }, fan_state: { turn_counter: 2, gif: { id: "g1" }, questions_asked: ["plans"] } });
    const s = run(playing(r), next, next, ...say("wait"));
    expect(texts(s)).toEqual(["out:heyy", "in:hi", "out:a", "in:wait"]);
    expect(s.fanState).toEqual({ turn_counter: 2 });
  });

  it("a question that landed stays asked after the cut", () => {
    const r = reply(["u ok?", "b"], { turn: { pace, jev: null, extract_ran: false, asked: "ok" }, fan_state: { turn_counter: 2, questions_asked: ["ok"] } });
    const s = run(playing(r), next, next, ...say("wait"));
    expect(texts(s)).toEqual(["out:heyy", "in:hi", "out:u ok?", "in:wait"]);
    expect(s.fanState).toEqual({ turn_counter: 2, questions_asked: ["ok"] });
  });

  it("a cut keeps a graduated marker on a line that landed", () => {
    const s0 = run(asked("thanks"), result(asked("thanks"), reply([], { graduated: true })));
    expect(s0.marks).toEqual([1]);
    const s1 = run(s0, ...say("cheaper?"));
    const s = run(s1, result(s1, reply(["a", "b"])), ...say("wait"));
    expect(s.marks).toEqual([1]);
  });

  it("a cut drops the pace line keyed to a bubble that never landed", () => {
    const s = run(playing(), ...say("wait"));
    expect(Object.keys(s.turns).map(Number).every((i) => i < 2)).toBe(true);
  });
});

describe("his photo survives a re-plan", () => {
  const withPhoto = () => {
    const s = opened();
    return run(s, { type: "attach", photo: "data:p", chatId: "c1", pick: s.picking }, ...say("look"));
  };
  const paced = (s: WelcomeTurnState) =>
    run(s, result(s, reply(["a", "b"], { turn: { pace, jev: null, extract_ran: false, asked: null }, fan_state: { turn_counter: 2 } })));

  it("a send that cuts her reply before anything landed resends his photo", () => {
    const s = run(paced(withPhoto()), ...say("wait"));
    expect(s.fanState).toEqual({ turn_counter: 1 });
    expect(buildTurnPayload(s, "a1")!.photo).toBe("data:p");
  });

  it("an unsend re-plan resends the photo from his turn", () => {
    const s0 = run(withPhoto(), ...say("you there"));
    const s1 = run(s0, result(s0, reply(["x"])));
    const s = run(paced(s1), { type: "unsend", n: 2 });
    expect(s.inFlight).toBe(true);
    expect(buildTurnPayload(s, "a1")!.photo).toBe("data:p");
  });

  it("an unsent photo line does not ride the re-plan", () => {
    const s0 = run(opened(), ...say("hi"), ...say("x"));
    const s1 = run(s0, result(s0, reply(["x"])));
    const s2 = { ...s1, messages: s1.messages.map((b, i) => (i === 2 ? { ...b, photo: "data:p" } : b)) };
    const s = run(paced(s2), { type: "unsend", n: 2 });
    expect(buildTurnPayload(s, "a1")!.photo).toBeUndefined();
  });
});

describe("replan cap", () => {
  const land = (s: WelcomeTurnState) =>
    run(s, result(s, reply(["a"], { turn: { pace, jev: null, extract_ran: false, asked: null } })));
  const atCap = () => {
    let s = playing();
    for (const w of ["w1", "w2", "w3"]) s = land(run(s, ...say(w)));
    return s;
  };

  it("after 3 replans in a turn a send no longer cuts: the line waits and goes out once she finishes", () => {
    const s = atCap();
    expect(phaseOf(s)).toBe("landing");
    expect(canSendLine(run(s, { type: "edit", text: "w4" }))).toBe(true);
    const q = run(s, ...say("w4"));
    expect(q.lines.queued).toEqual(["w4"]);
    expect(q.inFlight).toBe(false);
    expect(q.beats).toEqual(s.beats);
    expect(canUnsendAt(q, 1)).toBe(false);
    const done = run(q, { type: "skip" });
    expect(texts(done).slice(-2)).toEqual(["out:a", "in:w4"]);
    expect(done.inFlight).toBe(true);
    expect(done.lines).toEqual(NO_LINES);
    expect(run(land(done), ...say("w5")).beats).toEqual([]);
  });

  it("at the cap an unsend of his last line only flags it, she plays on", () => {
    const s = atCap();
    const u = run(s, { type: "unsend", n: s.replyAt - 1 });
    expect(u.messages[s.replyAt - 1].unsent).toBe(true);
    expect(u.beats).toEqual(s.beats);
    expect(u.inFlight).toBe(false);
  });

  it("a burst that drops her in-flight reply counts toward the cap", () => {
    let s = playing();
    s = land(run(s, ...say("w1")));
    const r = land(run(s, ...say("w2"), ...say("w2b")));
    expect(r.inFlight).toBe(true);
    expect(run(land(r), ...say("w4")).lines.queued).toEqual(["w4"]);
  });

  it("a send after her reply finished starts a fresh turn", () => {
    const fresh = land(run(atCap(), { type: "skip" }, ...say("new")));
    expect(run(fresh, ...say("cut")).beats).toEqual([]);
  });
});

describe("send while the request is out", () => {
  it("queues the line in the shared reducer and clears the box", () => {
    const s = run(asked("hi"), ...say(" two "));
    expect(s.lines).toEqual({ ...NO_LINES, queued: ["two"] });
    expect(s.text).toBe("");
    expect(texts(s)).toEqual(["out:heyy", "in:hi"]);
  });

  it("her reply that lands after he spoke is dropped: the burst goes out as one new request", () => {
    const s0 = run(asked("hi"), ...say("two"), ...say("three"));
    const seq = s0.seq;
    const s = run(s0, result(s0, reply(["a"], { fan_state: { turn_counter: 2 } })));
    expect(texts(s)).toEqual(["out:heyy", "in:hi", "in:two", "in:three"]);
    expect(s.lines).toEqual(NO_LINES);
    expect(s.inFlight).toBe(true);
    expect(s.seq).toBe(seq + 1);
    expect(s.fanState).toEqual({ turn_counter: 1 });
    expect(s.shown).toBe(4);
  });

  it("a failed request hands his queued lines back to the box, never sent later", () => {
    const s0 = run(asked("hi"), ...say("two"), ...say("three"), { type: "edit", text: "four" });
    const s = run(s0, { type: "failed", chatId: "c1", seq: s0.seq, error: "boom" });
    expect(s.lines).toEqual(NO_LINES);
    expect(s.text).toBe("two\nthree\nfour");
    expect(s.error).toBe("boom");
    const r = run(s, { type: "retry" });
    const done = run(r, result(r, reply(["a"])), { type: "skip" });
    expect(texts(done)).toEqual(["out:heyy", "in:hi", "out:a"]);
    expect(done.inFlight).toBe(false);
  });

  it("a dropped request keeps his queued lines while it re-posts; a second drop hands them back", () => {
    const s0 = run(asked("hi"), ...say("two"));
    const drop: WelcomeTurnAction = { type: "dropped", chatId: "c1", seq: s0.seq, error: "Load failed", visible: true };
    const s = run(s0, drop);
    expect(s).toMatchObject({ inFlight: true, error: null, rejoined: s0.seq, lines: s0.lines });
    const gone = run(s, drop);
    expect(gone).toMatchObject({ inFlight: false, error: "Load failed", text: "two", lines: NO_LINES });
  });

  it("a stale result is ignored and the queue stays", () => {
    const s0 = run(asked("hi"), ...say("two"));
    const s = run(s0, { type: "result", chatId: "c1", seq: s0.seq - 1, result: reply(["a"]) });
    expect(s).toBe(s0);
  });

  it("lines typed while the opener loads go out after it", () => {
    const s0 = run(initWelcomeTurn(), { type: "start", chatId: "c1" }, ...say("yo"));
    const s = run(s0, result(s0, reply(["heyy"], { turn: { pace, jev: null, extract_ran: false, asked: null } })));
    expect(texts(s)).toEqual(["out:heyy", "in:yo"]);
    expect(s.inFlight).toBe(true);
    expect(s.beats).toEqual([]);
  });

  it("a line that would push the request past the API's message limit is not queued; unsent lines count", () => {
    const s0 = asked("hi");
    const messages = Array.from({ length: 409 }, (_, i) => ({ dir: i % 2 ? "in" as const : "out" as const, text: "x", ...(i === 1 ? { unsent: true as const } : {}) }));
    const s = { ...s0, messages, shown: messages.length };
    expect(canSendLine(run(s, { type: "edit", text: "a" }))).toBe(true);
    const q = run(s, ...say("a"));
    expect(q.lines.queued).toEqual(["a"]);
    expect(canSendLine(run(q, { type: "edit", text: "b" }))).toBe(false);
    expect(run(q, ...say("b")).lines.queued).toEqual(["a"]);
  });

  describe("he speaks while his purchase is being answered", () => {
    const buying = () => {
      const s = asked("hi");
      const r = run(s, result(s, reply(["ppv"], { fan_state: { rate: { discounts: 0 } } })));
      return run(r, { type: "skip" }, { type: "bought" }, ...say("wait"));
    };

    it("the purchase lands once, then his line goes out as a plain turn on the updated state", () => {
      const s0 = buying();
      expect(s0.buying).toBe(true);
      const s = run(s0, result(s0, reply(["thank you"], { fan_state: { rate: { discounts: 1 } } })));
      expect(texts(s).slice(-2)).toEqual(["out:thank you", "in:wait"]);
      expect(s.inFlight).toBe(true);
      expect(s.buying).toBe(false);
      expect(s.lines).toEqual(NO_LINES);
      const p = buildTurnPayload(s, "a1")!;
      expect(p.bought).toBeUndefined();
      expect(p.fan_state).toEqual({ rate: { discounts: 1 } });
    });

    it("a purchase that graduates him ends the chat: no new request", () => {
      const s0 = buying();
      const s = run(s0, result(s0, { done: true, reason: "bought", closing_ppv: null, fan_state: { rate: { discounts: 1 } },
        facts: {}, fan_msg_n: 1, cutoff: 10, typing_s: [] }));
      expect(s.ended?.reason).toBe("bought");
      expect(s.inFlight).toBe(false);
      expect(s.buying).toBe(false);
      expect(s.lines).toEqual(NO_LINES);
    });
  });

  it("a photo cannot ride a queued line", () => {
    const s = run(asked("hi"), { type: "edit", text: "x" });
    expect(canSendLine(s)).toBe(true);
    expect(canSendLine({ ...s, photo: "data:x" })).toBe(false);
  });
});

describe("unsend", () => {
  it("only his landed lines, never while a request is out", () => {
    const s = playing();
    expect(canUnsendAt(s, 1)).toBe(true);
    expect(canUnsendAt(s, 0)).toBe(false);
    expect(canUnsendAt(asked("hi"), 1)).toBe(false);
    expect(canUnsendAt(run(s, { type: "unsend", n: 1 }), 1)).toBe(false);
  });

  it("after her reply landed: the line is only flagged, nothing else happens", () => {
    const s0 = run(playing(), { type: "skip" });
    const s = run(s0, { type: "unsend", n: 1 });
    expect(texts(s)).toEqual(["out:heyy", "in:hi(unsent)", "out:a", "out:b"]);
    expect(s.inFlight).toBe(false);
    expect(s.lines).toEqual(NO_LINES);
  });

  it("mid-reply on his last worded line, nothing landed, earlier line left: playback stops and she re-plans without it", () => {
    const s0 = twoLines();
    const p = run(s0, result(s0, reply(["a"], { turn: { pace, jev: null, extract_ran: false, asked: null }, fan_state: { turn_counter: 2 } })));
    const seq = p.seq;
    const s = run(p, { type: "unsend", n: 2 });
    expect(texts(s)).toEqual(["out:heyy", "in:hi", "in:you there(unsent)"]);
    expect(s.inFlight).toBe(true);
    expect(s.seq).toBe(seq + 1);
    expect(s.fanState).toEqual({ turn_counter: 1 });
    expect(s.lines).toEqual(NO_LINES);
    expect(payloadTexts(s)).toEqual(["out:heyy", "in:hi", "in:you there(unsent)"]);
  });

  it("mid-reply on his only line: playback stops, no reply", () => {
    const s = run(playing(), { type: "unsend", n: 1 });
    expect(texts(s)).toEqual(["out:heyy", "in:hi(unsent)"]);
    expect(s.inFlight).toBe(false);
    expect(s.beats).toEqual([]);
  });

  it("mid-reply on his only line before her closing reply landed: the chat is no longer ended", () => {
    const done = { ...reply(["nice"]), done: true, reason: "rated", closing_ppv: null } as TurnResponse;
    const p = playing(done);
    expect(p.ended?.reason).toBe("rated");
    const s = run(p, { type: "unsend", n: 1 });
    expect(texts(s)).toEqual(["out:heyy", "in:hi(unsent)"]);
    expect(s.ended).toBeNull();
  });

  it("mid-reply on an earlier line of his turn: she plays on", () => {
    const s0 = twoLines();
    const p = run(s0, result(s0, reply(["a"], { turn: { pace, jev: null, extract_ran: false, asked: null } })));
    const s = run(p, { type: "unsend", n: 1 });
    expect(texts(s)).toEqual(["out:heyy", "in:hi(unsent)", "in:you there", "out:a"]);
    expect(s.beats.length).toBe(1);
    expect(s.inFlight).toBe(false);
  });

  it("mid-reply after a bubble landed: playback stops, landed bubble stays, no request", () => {
    const s = run(playing(), next, next, { type: "unsend", n: 1 });
    expect(texts(s)).toEqual(["out:heyy", "in:hi(unsent)", "out:a"]);
    expect(s.inFlight).toBe(false);
    expect(s.beats).toEqual([]);
  });

  it("new chat clears the queue", () => {
    const s = run(asked("hi"), ...say("two"), { type: "start", chatId: "c2" });
    expect(s.lines).toEqual(NO_LINES);
  });
});
