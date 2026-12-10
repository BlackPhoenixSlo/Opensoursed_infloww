import { describe, expect, it } from "vitest";

import {
  beatsOf, canSendNow, initPlayback, playbackReducer, playing, seenShown, typingShown, waitMs,
  type PlaybackAction, type PlaybackState,
} from "./welcomePlayback";
import { buildTurnPayload, type Bubble, type ClosingPpv, type Part, type SellView, type TurnMeta, type TurnResponse } from "./welcomeTestChat";

const run = (s: PlaybackState, ...as: PlaybackAction[]) => as.reduce(playbackReducer, s);
const pace = (over: Partial<TurnMeta["pace"]> = {}): TurnMeta["pace"] => ({
  on: true, kind: "standard", read_s: 1, think_s: 2, target_s: 3, spent_s: 1, hold_s: 2, typing_s: [1, 0.5], ...over,
});
const meta = (p = pace(), gifDelay: number | null = null): TurnMeta => ({
  pace: p, jev: null, extract_ran: false, asked: null,
  ...(gifDelay === null ? {} : { gif: { mode: "force", why: "", tag: "laugh", delay_s: gifDelay } }),
});
const reply = (parts: Part[], over: Partial<Extract<TurnResponse, { done: false }>> = {}): TurnResponse =>
  ({ done: false, parts, fan_state: {}, facts: {}, fan_msg_n: 0, cutoff: 10, typing_s: over.turn?.pace.typing_s ?? [], ...over } as TurnResponse);
const result = (s: PlaybackState, r: TurnResponse): PlaybackAction => ({ type: "result", chatId: "c1", seq: s.seq, result: r });
const started = () => run(initPlayback(), { type: "start", chatId: "c1" });
const answered = (r: TurnResponse) => {
  const s0 = run(started(), result(started(), reply(["hey"])), { type: "edit", text: "hi" }, { type: "send" });
  return run(s0, result(s0, r));
};

function at(s: PlaybackState, ms: number): PlaybackState {
  let left = ms;
  for (let w = waitMs(s); w !== null && w <= left; w = waitMs(s)) {
    left -= w;
    s = playbackReducer(s, { type: "next" });
  }
  return s;
}

const view = (s: PlaybackState) => ({
  shown: s.messages.slice(0, s.shown).map((b) => b.text || b.tag), seen: seenShown(s), typing: typingShown(s),
});

describe("start with a welcome", () => {
  it("shows the rendered welcome bubble at once, nothing plays, and he can send", () => {
    const s0 = run(initPlayback(), { type: "start", chatId: "c1", welcome: "hey {name}" });
    const s = run(s0, result(s0, reply(["hey bb"])), { type: "edit", text: "hi" });
    expect(view(s)).toEqual({ shown: ["hey bb"], seen: false, typing: false });
    expect(canSendNow(s)).toBe(true);
  });
  it("no typing dots while the welcome loads, and its typing time never plays", () => {
    const s0 = run(initPlayback(), { type: "start", chatId: "c1", welcome: "hey" });
    expect(view(s0)).toEqual({ shown: [], seen: false, typing: false });
    const s = run(s0, result(s0, reply(["hey bb"], { typing_s: [2.4] })));
    expect(view(s)).toEqual({ shown: ["hey bb"], seen: false, typing: false });
    expect(waitMs(s)).toBeNull();
  });
});

describe("beatsOf", () => {
  const out = (text: string, extra: Partial<Bubble> = {}): Bubble => ({ dir: "out", text, ...extra });
  it.each<[string, Bubble[], TurnResponse, { seen_s: number; typing_s: number }[]]>([
    ["hold before the first bubble only, typing per bubble", [out("a"), out("b")], reply(["a", "b"], { turn: meta() }),
      [{ seen_s: 2, typing_s: 1 }, { seen_s: 0, typing_s: 0.5 }]],
    ["timing off: no hold, typing stays", [out("a")], reply(["a"], { turn: meta(pace({ on: false, typing_s: [1] })) }),
      [{ seen_s: 0, typing_s: 1 }]],
    ["a GIF types for its delay", [out("a"), out("", { gif: "g", tag: "laugh" })],
      reply(["a", { gif: "g", tag: "laugh" }], { turn: meta(pace({ typing_s: [1] }), 3), typing_s: [1, 3] }),
      [{ seen_s: 2, typing_s: 1 }, { seen_s: 0, typing_s: 3 }]],
    ["no turn meta: the route's typing_s, no hold", [out("ask")], reply(["ask"], { typing_s: [0.7] }),
      [{ seen_s: 0, typing_s: 0.7 }]],
    ["a PPV lands at once", [out("gift", { ppv: { text: "gift", price_cents: 500, media_ids: [] } })], reply([]),
      [{ seen_s: 0, typing_s: 0 }]],
  ])("%s", (_n, added, r, want) => {
    expect(beatsOf(added, r)).toEqual(want);
  });
});

describe("playbackReducer on a fake clock", () => {
  it.each<[number, { shown: string[]; seen: boolean; typing: boolean }]>([
    [0, { shown: ["hey", "hi"], seen: true, typing: false }],
    [1999, { shown: ["hey", "hi"], seen: true, typing: false }],
    [2000, { shown: ["hey", "hi"], seen: false, typing: true }],
    [3000, { shown: ["hey", "hi", "a"], seen: false, typing: true }],
    [3499, { shown: ["hey", "hi", "a"], seen: false, typing: true }],
    [3500, { shown: ["hey", "hi", "a", "b"], seen: false, typing: false }],
  ])("at %i ms", (ms, want) => {
    expect(view(at(answered(reply(["a", "b"], { turn: meta() })), ms))).toEqual(want);
  });

  it("send is blocked while the bubbles play and opens once they are out", () => {
    const s = run(answered(reply(["a", "b"], { turn: meta() })), { type: "edit", text: "more" });
    expect(playing(s)).toBe(true);
    expect(canSendNow(s)).toBe(false);
    expect(playbackReducer(s, { type: "send" })).toBe(s);
    const done = at(s, 10_000);
    expect(playing(done)).toBe(false);
    expect(canSendNow(done)).toBe(true);
  });

  it("skip shows every bubble at once", () => {
    const s = run(answered(reply(["a", "b"], { turn: meta() })), { type: "skip" });
    expect(view(s)).toEqual({ shown: ["hey", "hi", "a", "b"], seen: false, typing: false });
    expect(waitMs(s)).toBeNull();
  });

  it("zero timings show the reply at once", () => {
    const s = answered(reply(["a", "b"]));
    expect(view(s).shown).toEqual(["hey", "hi", "a", "b"]);
    expect(playing(s)).toBe(false);
  });

  it("while the reply is in flight he sees Seen, not dots; the opener in flight shows dots", () => {
    expect(view(started())).toEqual({ shown: [], seen: false, typing: true });
    const s = run(started(), result(started(), reply(["hey"])), { type: "edit", text: "hi" }, { type: "send" });
    expect(view(s)).toEqual({ shown: ["hey", "hi"], seen: true, typing: false });
  });

  it("New chat mid-playback drops the queue", () => {
    const s = run(answered(reply(["a", "b"], { turn: meta() })), { type: "start", chatId: "c2" });
    expect(s).toMatchObject({ shown: 0, beats: [], phase: "idle", messages: [] });
  });

  it("a stale result changes nothing", () => {
    const s = answered(reply(["a"]));
    expect(playbackReducer(s, { type: "result", chatId: "old", seq: 0, result: reply(["late"]) })).toBe(s);
  });
});

describe("sell bubbles play one at a time; a buy or a reply drops the rest, like live", () => {
  const PPV: ClosingPpv = { text: "gift", price_cents: 1500, media_ids: [1] };
  const SELL: SellView = { arm: "sell", n: 3, parts: ["s1", "s2", "s3"], typing_s: [1, 2, 3] };
  const rate = { step: "chat", turns: 0, after: 2, asked: false, bucket: null, desc: null } as const;
  const closing = (sell: SellView = SELL, parts: Part[] = []) =>
    answered(reply(parts, { closing_ppv: PPV, rate, sell, fan_state: { rate: { close_n: 3, asked_n: null } } }));

  it.each<[number, string[]]>([
    [0, ["hey", "hi", "gift"]],
    [999, ["hey", "hi", "gift"]],
    [1000, ["hey", "hi", "gift", "s1"]],
    [3000, ["hey", "hi", "gift", "s1", "s2"]],
    [6000, ["hey", "hi", "gift", "s1", "s2", "s3"]],
  ])("at %i ms the PPV is out at once, each sell bubble after its own typing", (ms, want) => {
    expect(view(at(closing(), ms)).shown).toEqual(want);
  });

  it.each<[number, string[]]>([
    [0, ["hey", "hi", "bye", "gift"]],
    [1000, ["hey", "hi", "bye", "gift", "s1"]],
    [6000, ["hey", "hi", "bye", "gift", "s1", "s2", "s3"]],
  ])("an ended close at %i ms plays its reply, the PPV, then each sell bubble the same way", (ms, want) => {
    const ended = { done: true, reason: "cutoff", parts: ["bye"], typing_s: [0], closing_ppv: PPV, sell: SELL,
      fan_state: {}, facts: {}, fan_msg_n: 10, cutoff: 10 } as TurnResponse;
    const s = at(answered(ended), ms);
    expect(view(s).shown).toEqual(want);
    expect(s.ended).toMatchObject({ reason: "cutoff", ppv: PPV });
  });

  it.each<[string, PlaybackAction[]]>([
    ["a buy", [{ type: "bought" }]],
    ["a reply", [{ type: "edit", text: "nice" }, { type: "send" }]],
  ])("%s mid-playback drops the unsent sell bubbles from the chat and the next request", (_n, acts) => {
    const mid = at(closing(), 1000);
    expect(canSendNow(run(mid, { type: "edit", text: "x" }))).toBe(true);
    const s = run(mid, ...acts);
    expect(playing(s)).toBe(false);
    expect(s.inFlight).toBe(true);
    const texts = buildTurnPayload(s, "acc")?.messages.map((m) => m.text);
    expect(texts).toContain("s1");
    expect(texts).not.toContain("s2");
    expect(texts).not.toContain("s3");
  });

  it("a rejected action mid-playback keeps the queue", () => {
    const mid = at(closing(), 1000);
    expect(playbackReducer(mid, { type: "send" })).toBe(mid);
  });

  it("reply bubbles still queued behind the sell bubbles keep send blocked", () => {
    const mid = run(at(closing(SELL, ["after"]), 1000), { type: "edit", text: "x" });
    expect(canSendNow(mid)).toBe(false);
    expect(playbackReducer(mid, { type: "send" })).toBe(mid);
  });
});
