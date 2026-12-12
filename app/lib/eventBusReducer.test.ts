import { describe, expect, it } from "vitest";

import {
  APPLY_WINDOW_MS, CLOSED, CONNECTING, GRACE_MS, HOT_EVENTS_PER_S, OPEN, RATE_SPAN_MS, RENEW_GAP_MS, RESTART_MS, RETRY_MIN_MS, STALE_MS, TICK_MS,
  decide, eventsUrl, follow, initialBusState, moneyIds,
  type BusEffect, type BusInput, type BusState, type Decision, type EventEnvelope, type FollowUp, type Queued, type Scope,
} from "./eventBusReducer";

const T = 1_000_000;
const dm = (n: number): Queued => ["api2_chat_message", { n }];
const dms = (...ns: number[]) => ns.map(dm);

type Make = BusInput | ((s: BusState) => BusInput);
const build = (m: Make, s: BusState): BusInput => (typeof m === "function" ? m(s) : m);
const restartFired: Make = (s) => ({ type: "RestartFired", token: s.restart! });
const retryFired: Make = (s) => ({ type: "RetryFired", token: s.retry! });
const flushFired: Make = (s) => ({ type: "Flush", token: s.flush!.token });
const giveUp: Make = (s) => ({ type: "Errored", now: T, ready: CLOSED, gen: s.gen });
const scopeTo = (scope: Scope, now = T): BusInput => ({ type: "SetScope", scope, now });
const frame = (now: number, events: Queued[] = [], id = ""): BusInput => ({ type: "Frame", now, ready: OPEN, id, events });

function settle(start: BusState, inputs: Make[], listener: (fx: BusEffect) => Make[] = () => []): Decision {
  let state = start;
  let ready: number | null = null;
  const effects: BusEffect[] = [];
  const run = (d: Decision) => {
    state = d.state;
    for (const fx of d.effects) {
      if (fx.type === "Then") {
        run(follow(state, fx.event, ready));
        continue;
      }
      effects.push(fx);
      if (fx.type === "Close") ready = null;
      if (fx.type === "Open") ready = CONNECTING;
      if (fx.type === "Apply" || fx.type === "NotifyConnected") listener(fx).forEach(send);
    }
  };
  const send = (m: Make) => {
    const ev = build(m, state);
    if ("ready" in ev) ready = ev.ready;
    run(decide(state, ev));
  };
  inputs.forEach(send);
  return { state, effects };
}
const step = (s: BusState, ev: Make) => settle(s, [ev]);

function thenOf(d: Decision): FollowUp {
  const last = d.effects[d.effects.length - 1];
  if (last?.type !== "Then") throw new Error(`no Then in ${JSON.stringify(d.effects)}`);
  return last.event;
}
function once(when: (fx: BusEffect) => boolean, call: Make[]): (fx: BusEffect) => Make[] {
  let done = false;
  return (fx) => {
    if (done || !when(fx)) return [];
    done = true;
    return call;
  };
}

const opened = () => settle(initialBusState, [scopeTo("all"), restartFired]).state;
const live = () => settle(opened(), [{ type: "Opened", now: T, ready: OPEN }, frame(T, [], "e1.1")]).state;

const kinds = (fx: BusEffect[]) => fx.map((e) => e.type);
const retries = (fx: BusEffect[]) =>
  fx.flatMap((e) => (e.type === "After" && e.fire.type === "RetryFired" ? [e.ms] : []));
const opens = (fx: BusEffect[]) =>
  fx.flatMap((e) => (e.type === "Open" ? [{ scope: e.scope, lastEventId: e.lastEventId }] : []));
const applied = (fx: BusEffect[]): Queued[] => fx.flatMap((e) => (e.type === "Apply" ? e.events : []));
const errors = (fx: BusEffect[]): EventEnvelope[] => applied(fx).flatMap(([t, p]) => (t === "__error" ? [p] : []));

function failNTimes(s: BusState, n: number): { s: BusState; delays: number[] } {
  const d = settle(s, Array.from({ length: n }, () => [giveUp, retryFired]).flat());
  return { s: d.state, delays: retries(d.effects) };
}

describe("backoff", () => {
  it.each<[number, number[]]>([
    [1, [5_000]],
    [2, [5_000, 10_000]],
    [4, [5_000, 10_000, 20_000, 40_000]],
    [5, [5_000, 10_000, 20_000, 40_000, 60_000]],
    [8, [5_000, 10_000, 20_000, 40_000, 60_000, 60_000, 60_000, 60_000]],
  ])("%i consecutive give-ups arm %j (doubling, capped at RETRY_MAX_MS)", (n, want) => {
    expect(failNTimes(opened(), n).delays).toEqual(want);
  });

  it.each<[string, BusInput[], number]>([
    ["Opened resets it", [{ type: "Opened", now: T, ready: OPEN }], RETRY_MIN_MS],
    ["a frame alone does not", [frame(T, [], "e1.5")], 40_000],
    ["a stale tick does not", [{ type: "StaleTick", now: T, ready: OPEN }], 40_000],
  ])("after 3 give-ups, %s", (_n, between, next) => {
    const { s } = failNTimes(opened(), 3);
    expect(retries(settle(s, [...between, giveUp]).effects)).toEqual([next]);
  });

  it.each<[string, (s: BusState) => BusInput, number[], EventEnvelope]>([
    ["CLOSED on the current socket", giveUp, [5_000], { readyState: CLOSED }],
    ["CONNECTING (the browser retries itself)",
      (s) => ({ type: "Errored", now: T, ready: CONNECTING, gen: s.gen }), [], { readyState: CONNECTING }],
    ["with no socket", (s) => ({ type: "Errored", now: T, ready: null, gen: s.gen }), [], {}],
  ])("an error, %s: retries armed %j, `__error` %j", (_n, err, armed, payload) => {
    const d = step(live(), err);
    expect(retries(d.effects)).toEqual(armed);
    expect(d.state.lastEventAt).toBe(0);
    expect(d.effects.slice(0, 2)).toEqual([
      { type: "NotifyConnected", link: "down" }, { type: "Apply", events: [["__error", payload]] }]);
  });

  it("an error from an earlier socket is ignored", () => {
    const s = live();
    const d = decide(s, { type: "Errored", now: T, ready: CLOSED, gen: s.gen - 1 });
    expect(d.effects).toEqual([]);
    expect(d.state).toBe(s);
  });

  it("a second give-up while a retry is armed arms nothing and keeps the delay", () => {
    const first = step(opened(), giveUp);
    const second = step(first.state, giveUp);
    expect(retries(second.effects)).toEqual([]);
    expect(second.state.retry).toBe(first.state.retry);
    expect(second.state.retryMs).toBe(10_000);
  });

  it("the retry reopens from the last event id", () => {
    const d = settle(live(), [giveUp, retryFired]);
    expect(kinds(d.effects)).toEqual(["NotifyConnected", "Apply", "After", "Renew", "Close", "Open"]);
    expect(opens(d.effects)).toEqual([{ scope: "all", lastEventId: "e1.1" }]);
  });
});

describe("renew on a refused open", () => {
  const renews = (fx: BusEffect[]) => fx.filter((e) => e.type === "Renew").length;
  const refusedAt = (now: number): Make => (s) => ({ type: "Errored", now, ready: CLOSED, gen: s.gen });
  const openedAt = (now: number): Make => ({ type: "Opened", now, ready: OPEN });
  const wokeAt = (now: number): Make => ({ type: "Woke", now });
  const connecting: Make = (s) => ({ type: "Errored", now: T, ready: CONNECTING, gen: s.gen });
  const worked: Make = { type: "PassRenewed" };
  const failed: Make = { type: "RenewFailed", outcome: "retry" };
  const denied: Make = { type: "RenewFailed", outcome: "denied" };
  const flaps = (n: number) => Array.from({ length: n }, (_, i) => [refusedAt(T + i * 5_000), worked, openedAt(T + i * 5_000 + 1)]).flat();
  const wakes = (from: number, n: number, gap: number) => Array.from({ length: n }, (_, i) => wokeAt(from + i * gap));

  it.each<[string, Make[], number]>([
    ["refused", [refusedAt(T)], 1],
    ["refused, kicked, refused", [refusedAt(T), retryFired, refusedAt(T + 1)], 1],
    ["flapping (refused, renew works, opened) five times inside 30 s", flaps(5), 1],
    ["flapping, then refused 30 s after the ask", [...flaps(5), refusedAt(T + RENEW_GAP_MS)], 2],
    ["Cell outage with Control up: renew works, still refused, five wakes",
      [refusedAt(T), worked, refusedAt(T + 1), refusedAt(T + 2), ...wakes(T + 5_000, 5, 5_000), refusedAt(T + 40_000)], 1],
    ["Control down: renew fails, more refusals", [refusedAt(T), failed, refusedAt(T + 1), retryFired, refusedAt(T + 2)], 1],
    ["Control down, then three wakes inside 30 s of the ask", [refusedAt(T), failed, refusedAt(T + 1), ...wakes(T + 5_000, 3, 10_000)], 1],
    ["Control down, a wake 30 s after the ask", [refusedAt(T), failed, wokeAt(T + RENEW_GAP_MS - 1), wokeAt(T + RENEW_GAP_MS)], 2],
    ["Control down, the backoff retry refused 30 s after the ask", [refusedAt(T), failed, refusedAt(T + RENEW_GAP_MS - 1), refusedAt(T + RENEW_GAP_MS)], 2],
    ["Control down, wakes at 30 s and 40 s: the second waits its 30 s", [refusedAt(T), failed, wokeAt(T + RENEW_GAP_MS), failed, wokeAt(T + 40_000), refusedAt(T + 59_999)], 2],
    ["a wake while the renew waits", [refusedAt(T), wokeAt(T + 5_000)], 1],
    ["a wake after the renew worked", [refusedAt(T), worked, wokeAt(T + 5_000)], 1],
    ["signed out (401/403): wakes, refusals and a minute later ask nothing",
      [refusedAt(T), denied, ...wakes(T + RENEW_GAP_MS, 3, RENEW_GAP_MS), refusedAt(T + 2 * RENEW_GAP_MS)], 1],
    ["signed out, then a new scope: refused asks again",
      [refusedAt(T), denied, { type: "SetScope", scope: "badges", now: T + 1 }, (s) => ({ type: "RestartFired", token: s.restart! }), refusedAt(T + RENEW_GAP_MS)], 2],
    ["signed out, signed back in, the stream opened, then refused: asks again",
      [refusedAt(T), denied, openedAt(T + 1), refusedAt(T + RENEW_GAP_MS)], 2],
    ["guard: browser reconnecting itself (CONNECTING)", [connecting, connecting], 0],
    ["guard: CLOSED on an earlier socket", [(s) => ({ type: "Errored", now: T, ready: CLOSED, gen: s.gen - 1 })], 0],
  ])("%s: %i renew(s)", (_n, inputs, want) => {
    expect(renews(settle(live(), inputs).effects)).toBe(want);
  });

  it("a fresh pass reopens a refused stream once from the last event id and drops the backoff timer", () => {
    const refused = step(live(), refusedAt(T)).state;
    const d = step(refused, worked);
    expect(opens(d.effects)).toEqual([{ scope: "all", lastEventId: "e1.1" }]);
    expect(d.state.retry).toBeNull();
    expect(step(d.state, { type: "RetryFired", token: refused.retry! }).effects).toEqual([]);
    expect(opens(step(d.state, worked).effects)).toEqual([]);
  });

  const dues = (fx: BusEffect[]) => fx.filter((e) => e.type === "After" && e.fire.type === "RenewDue");
  const due = (d: Decision): Make => ({ type: "RenewDue", token: d.state.renewDue! });

  it("the first failure of a refusal arms one RenewDue 30 s out; firing it reopens the stream", () => {
    const d = settle(live(), [refusedAt(T), failed]);
    expect(dues(d.effects)).toEqual([{ type: "After", ms: RENEW_GAP_MS, fire: { type: "RenewDue", token: d.state.renewDue } }]);
    expect(step(d.state, failed).effects).toEqual([]);
    expect(opens(step(d.state, due(d)).effects)).toHaveLength(1);
  });

  it("later failures in the same refusal arm nothing: asks ride the backoff", () => {
    const d = settle(live(), [refusedAt(T), failed, wokeAt(T + RENEW_GAP_MS), failed, refusedAt(T + 2 * RENEW_GAP_MS), failed]);
    expect(renews(d.effects)).toBe(3);
    expect(dues(d.effects)).toHaveLength(1);
  });

  it("a new refusal after the stream opened arms again", () => {
    const d = settle(live(), [refusedAt(T), failed, worked, openedAt(T + 1), refusedAt(T + RENEW_GAP_MS), failed]);
    expect(dues(d.effects)).toHaveLength(2);
  });

  it("signed out: no RenewDue", () => {
    expect(dues(settle(live(), [refusedAt(T), denied]).effects)).toEqual([]);
  });

  it.each<[string, Make[]]>([
    ["Pause", [{ type: "Pause" }]],
    ["a fresh pass", [worked]],
    ["the stream opened", [retryFired, openedAt(T + 1)]],
  ])("%s cancels the armed RenewDue", (_n, inputs) => {
    const armed = settle(live(), [refusedAt(T), failed]);
    const after = settle(armed.state, inputs);
    expect(step(after.state, due(armed)).effects).toEqual([]);
  });

  it("while Control is down the backoff is stretched by the stream's own jitter, Control up keeps it exact", () => {
    const jittered = { ...live(), jitter: 1 };
    const retryMs = (d: Decision) => d.effects.filter((e) => e.type === "After" && e.fire.type === "RetryFired").map((e) => (e as { ms: number }).ms);
    expect(retryMs(settle(jittered, [refusedAt(T), worked, refusedAt(T + 1)]))).toEqual([RETRY_MIN_MS, 2 * RETRY_MIN_MS]);
    expect(retryMs(settle(jittered, [refusedAt(T), failed, retryFired, refusedAt(T + 1)]))).toEqual([RETRY_MIN_MS, 3 * RETRY_MIN_MS]);
  });

  it("a wake while the renew waits: no reopen; when it lands: exactly one", () => {
    const waiting = settle(live(), [refusedAt(T), wokeAt(T + 5_000)]);
    expect(opens(waiting.effects)).toEqual([]);
    expect(opens(step(waiting.state, worked).effects)).toHaveLength(1);
  });

  it.each<[string, Make[]]>([
    ["after the stream opened", [refusedAt(T), retryFired, openedAt(T + 1)]],
    ["while paused", [refusedAt(T), { type: "Pause" }]],
    ["never refused", []],
  ])("guard: a fresh pass %s: no reopen", (_n, before) => {
    const s = settle(live(), before).state;
    expect(opens(step(s, worked).effects)).toEqual([]);
  });

  it("guard: woke with nothing refused: no renew, no reopen", () => {
    const d = settle(live(), wakes(T + 5_000, 3, 5_000));
    expect(renews(d.effects)).toBe(0);
    expect(opens(d.effects)).toEqual([]);
  });
});

describe("pause", () => {
  it.each<[string, Make[]]>([
    ["RetryFired after Pause", [{ type: "Pause" }]],
    ["RetryFired after Pause then a scope change", [{ type: "Pause" }, scopeTo("model:7"), restartFired]],
  ])("%s is a no-op", (_n, before) => {
    const armed = step(live(), giveUp).state;
    const s = settle(armed, before).state;
    const d = decide(s, { type: "RetryFired", token: armed.retry! });
    expect(d.effects).toEqual([]);
    expect(d.state).toBe(s);
  });

  it("pause closes the socket and opens none; that socket's give-up after it arms nothing", () => {
    const s = live();
    const d = step(s, { type: "Pause" });
    expect(kinds(d.effects)).toEqual(["Close", "NotifyConnected"]);
    expect(retries(step(d.state, { type: "Errored", now: T, ready: CLOSED, gen: s.gen }).effects)).toEqual([]);
  });

  it.each<[string, Make[], { scope: Scope; lastEventId: string }[]]>([
    ["a scope change while paused opens nothing", [{ type: "Pause" }, scopeTo("model:7"), restartFired], []],
  ])("%s", (_n, evs, want) => {
    expect(opens(settle(live(), evs).effects)).toEqual(want);
  });
});

describe("idle window: money only", () => {
  const IDLE: BusInput = { type: "Idle" };
  const wake = (from: string | null, skip: string[] = []): BusInput =>
    ({ type: "Active", from, now: T + 600_000, skip: new Set(skip) });
  const sale = (id: number | string, aid = "7"): Queued => ["toasts", { __account_id: aid, toasts: [{ id, type: "purchases" }] }];
  const ppv = (id: string, aid = "7"): Queued => ["purchase_notified", { __account_id: aid, purchase_notified: { notif_id: id, fan_id: 9 } }];
  const ping: Queued = ["ping", { fresh: { 7: 1 } }];
  const tipDm = (id: number, aid = "7"): Queued => ["api2_chat_message", { __account_id: aid, api2_chat_message: { id, isTip: true, fromUser: { id: 9 } } }];
  const toastOf = (id: number, type: string): Queued => ["toasts", { __account_id: "7", toasts: [{ id, type }] }];
  const pingFrame = (now: number, id = ""): BusInput => ({ type: "Frame", now, ready: OPEN, id, events: [ping], ping: true });
  const idleLive = () => settle(live(), [IDLE, { type: "Opened", now: T, ready: OPEN }]).state;

  it("going idle reopens the stream on the relay's money scope from the newest cursor", () => {
    expect(opens(step(live(), IDLE).effects)).toEqual([{ scope: "money", lastEventId: "e1.1" }]);
  });

  it.each<[string, Queued[], Queued[]]>([
    ["a sale toast passes", [sale(1)], [sale(1)]],
    ["a PPV purchase passes", [ppv("p1")], [ppv("p1")]],
    ["a new message is dropped", [dm(1)], []],
    ["a ping is dropped (its badge map would refetch account lists)", [ping], []],
    ["a mixed batch keeps only the money, in order", [dm(1), sale(1), ping, ppv("p1"), dm(2)], [sale(1), ppv("p1")]],
    ["a resync frame is dropped", [["resync", {}]], []],
    ["a chat tip passes (the only live tip frame off OnlyFans)", [tipDm(5)], [tipDm(5)]],
    ["a tip's chat bump passes, a plain bump is dropped",
      [["chat_bumped", { chat_bumped: { fan_id: "9", is_tip: true } }], ["chat_bumped", { chat_bumped: { fan_id: "9" } }]],
      [["chat_bumped", { chat_bumped: { fan_id: "9", is_tip: true } }]]],
    ...["subscribed", "Subscriber", "subscription"].map((t): [string, Queued[], Queued[]] =>
      [`a new-subscriber toast named "${t}" passes`, [toastOf(1, t)], [toastOf(1, t)]]),
    ["a toasts frame keeps only its money items (a like item would ask OF for its username)",
      [["toasts", { __account_id: "7", toasts: [{ id: 1, type: "favorited" }, { id: 2, type: "tip" }] }]],
      [["toasts", { __account_id: "7", toasts: [{ id: 2, type: "tip" }] }]]],
    ["a toasts frame with no money item is dropped", [toastOf(1, "commented")], []],
  ])("while idle, %s", (_n, events, want) => {
    expect(applied(step(idleLive(), frame(T + 1, events, "e1.2")).effects)).toEqual(want);
  });

  it("a frame while idle counts as life and moves the cursor", () => {
    const d = step(idleLive(), frame(T + 1, [dm(1)], "e1.2"));
    expect(d.state.lastEventId).toBe("e1.2");
    expect(d.state.lastEventAt).toBe(T + 1);
  });

  it("awake again: reopens the full scope from the cursor the bus kept at idle start", () => {
    const d = settle(idleLive(), [frame(T + 1, [sale(1)], "e1.3"), wake("e1.1")]);
    expect(opens(d.effects)).toEqual([{ scope: "all", lastEventId: "e1.1" }]);
    expect(d.state.idle).toBe(false);
  });

  it("the wake replay skips money already shown, keeps the rest; new money passes", () => {
    const woke = settle(idleLive(), [wake("e1.1", ["7:t:1", "7:p:p1"]), { type: "Opened", now: T + 3, ready: OPEN }]).state;
    const d = settle(woke, [frame(T + 4, [dm(1), sale(1), ppv("p1"), sale(2), ppv("p2")], "e1.9"), flushFired]);
    expect(applied(d.effects)).toEqual([dm(1), sale(2), ppv("p2")]);
  });

  it("the first ping ends the replay: the skip list is dropped, later frames are not checked", () => {
    const woke = settle(idleLive(), [wake("e1.1", ["7:t:1"]), { type: "Opened", now: T + 3, ready: OPEN }]).state;
    const s = step(woke, pingFrame(T + 4, "e1.9")).state;
    expect(s.skip).toBeNull();
    expect(applied(step(s, frame(T + 5, [sale(1)])).effects)).toEqual([sale(1)]);
  });

  it("dedupe is per Creator: the same OF id on another Creator is not skipped", () => {
    const woke = step(idleLive(), wake("e1.1", ["7:t:1"])).state;
    expect(applied(step(woke, frame(T + 2, [sale(1, "8")])).effects)).toEqual([sale(1, "8")]);
  });

  it("a toast with several items is skipped only when every item was shown", () => {
    const two: Queued = ["toasts", { __account_id: "7", toasts: [{ id: 1 }, { id: 2 }] }];
    const woke = step(idleLive(), wake("e1.1", ["7:t:1"])).state;
    expect(applied(step(woke, frame(T + 2, [two])).effects)).toEqual([two]);
  });

  it("money still waiting in the apply window when the tab wakes is skipped in the replay too", () => {
    const busy = step(idleLive(), frame(T + 1, [sale(1), sale(2), tipDm(5)], "e1.2")).state;
    expect(busy.flush?.events).toHaveLength(3);
    const d = step(busy, wake("e1.1"));
    expect(applied(d.effects)).toEqual([sale(1), sale(2), tipDm(5)]);
    expect([...(d.state.skip ?? [])]).toEqual(["7:t:1", "7:t:2", "7:m:5"]);
  });

  it.each<[string, string | null, Make[], { scope: Scope; lastEventId: string }[], Queued[]]>([
    ["a cursor: the switched stream still replays from it", "e1.1", [], [{ scope: "model:7", lastEventId: "e1.1" }], []],
    ["no cursor: the switched stream still resyncs on open", null, [{ type: "Opened", now: T + 600_010, ready: OPEN }],
      [{ scope: "model:7", lastEventId: "" }], [["resync", {}]]],
  ])("waking, then a Creator tab click before the first frame: %s", (_n, from, after, wantOpen, wantApplied) => {
    const woke = step(idleLive(), wake(from)).state;
    const d = settle(woke, [scopeTo("model:7", T + 600_005), restartFired, ...after]);
    expect(opens(d.effects)).toEqual(wantOpen);
    expect(applied(d.effects)).toEqual(wantApplied);
  });

  it("no cursor at idle start: waking resyncs on open", () => {
    const s = settle(idleLive(), [frame(T + 1, [sale(1)], "e1.2"), wake(null)]).state;
    expect(s.lastEventId).toBe("");
    expect(applied(step(s, { type: "Opened", now: T + 2, ready: OPEN }).effects)).toEqual([["resync", {}]]);
  });

  it("a resync owed on open while idle is held back (waking replays or resyncs)", () => {
    const s = settle(opened(), [{ type: "Opened", now: T, ready: OPEN }, IDLE, giveUp, retryFired]).state;
    expect(s.resyncOnOpen).toBe(true);
    expect(applied(step(s, { type: "Opened", now: T + 1, ready: OPEN }).effects)).toEqual([]);
  });

  it("dead stream while idle: the watchdog reopens it on the money scope from the newest cursor; money still flows", () => {
    const s = step(idleLive(), frame(T + 1, [sale(1)], "e1.2")).state;
    const d = settle(s, Array.from({ length: STALE_MS / TICK_MS + 1 }, (_, i): BusInput => ({ type: "StaleTick", now: T + 2 + i * TICK_MS, ready: OPEN })));
    expect(kinds(d.effects)).toContain("Close");
    expect(opens(d.effects)).toEqual([{ scope: "money", lastEventId: "e1.2" }]);
    expect(applied(step(d.state, frame(T + 3 + STALE_MS, [dm(2), sale(5)], "e1.3")).effects)).toEqual([sale(5)]);
  });

  it("a scope change while idle reopens on money, not on the new scope", () => {
    const d = settle(idleLive(), [scopeTo("model:7", T + 1), restartFired]);
    expect(opens(d.effects)).toEqual([{ scope: "money", lastEventId: "e1.1" }]);
    expect(opens(step(d.state, wake("e1.1")).effects)).toEqual([{ scope: "model:7", lastEventId: "e1.1" }]);
  });

  it.each<[string, Make[], { scope: Scope; lastEventId: string }[]]>([
    ["idle twice: one money reopen", [IDLE, IDLE], [{ scope: "money", lastEventId: "e1.1" }]],
    ["awake while not idle is a no-op", [wake("e1.1")], []],
  ])("%s", (_n, evs, want) => {
    expect(opens(settle(live(), evs).effects)).toEqual(want);
  });

  it.each<[string, Queued, string[]]>([
    ["toast items", ["toasts", { __account_id: "7", toasts: [{ id: 1 }, { id: "x" }, { nope: 1 }, null] }], ["7:t:1", "7:t:x"]],
    ["purchase", ppv("p1"), ["7:p:p1"]],
    ["purchase without an id", ["purchase_notified", { __account_id: "7", purchase_notified: {} }], []],
    ["a message", dm(1), []],
    ["a chat tip", tipDm(5), ["7:m:5"]],
    ["a plain chat message with an id", ["api2_chat_message", { __account_id: "7", api2_chat_message: { id: 6 } }], []],
  ])("moneyIds: %s", (_n, q, want) => {
    expect(moneyIds(q)).toEqual(want);
  });
});

describe("listeners that call back into the bus", () => {
  const queued = () => step(live(), frame(T, dms(1, 2, 3, 4, 5))).state;
  const isApplyOf = (type: string) => (fx: BusEffect) => fx.type === "Apply" && fx.events[0][0] === type;
  const isNotify = (fx: BusEffect) => fx.type === "NotifyConnected";

  it.each<[string, Make[], Make, object]>([
    ["Pause", [], { type: "Pause" }, {}],
    ["RetryFired", [giveUp], retryFired, { cause: "error" }],
  ])("a reconnect (%s) with a queue stops at its Apply; the teardown is a follow-up naming why", (_n, setup, trigger, cause) => {
    const s = settle(queued(), setup).state;
    const d = decide(s, build(trigger, s));
    expect(kinds(d.effects)).toEqual(["Apply", "Then"]);
    expect(thenOf(d)).toEqual({ type: "Teardown", ...cause });
  });

  it("a frame that changes the connected state admits its events after the state listeners", () => {
    const d = decide(opened(), frame(T, [dm(1)]));
    expect(kinds(d.effects)).toEqual(["NotifyConnected", "Then"]);
    expect(follow(d.state, thenOf(d), OPEN).effects).toEqual([{ type: "Apply", events: [dm(1)] }]);
  });

  it.each<[string, () => BusState, Make[], (fx: BusEffect) => boolean, Make[], BusEffect["type"][], EventEnvelope[]]>([
    ["a pause from the flush's Apply, before the restart's teardown: no socket opened",
      queued, [scopeTo("model:7"), restartFired], isApplyOf("api2_chat_message"), [{ type: "Pause" }],
      ["After", "Apply", "Close", "NotifyConnected", "Close"], []],
    ["a pause from an `__error` listener: no retry armed",
      live, [giveUp], isApplyOf("__error"), [{ type: "Pause" }],
      ["NotifyConnected", "Apply", "Close", "NotifyConnected"], [{ readyState: CLOSED }]],
    ["a pause from the error's state listener: `__error` reads the socket it left (none)",
      live, [giveUp], isNotify, [{ type: "Pause" }],
      ["NotifyConnected", "Close", "NotifyConnected", "Apply"], [{}]],
  ])("%s", (_n, from, inputs, when, call, want, wantErrors) => {
    const d = settle(from(), inputs, once(when, call));
    expect(kinds(d.effects)).toEqual(want);
    expect(errors(d.effects)).toEqual(wantErrors);
    expect(d.state.retry).toBeNull();
  });
});

describe("staleness", () => {
  const DOWN: BusEffect = { type: "NotifyConnected", link: "down" };
  it.each<[string, number, number | null, boolean, BusEffect[]]>([
    ["OPEN, frame 1 ms ago", T + 1, OPEN, true, []],
    ["OPEN, frame just inside STALE_MS", T + STALE_MS - 1, OPEN, true, []],
    ["fresh frame but socket CONNECTING", T + 1, CONNECTING, false, [DOWN]],
    ["fresh frame but no socket", T + 1, null, false, [DOWN]],
    ["no frame for STALE_MS but no socket", T + STALE_MS, null, false, [DOWN]],
  ])("StaleTick, %s: connected=%s, no reopen", (_n, now, ready, connected, want) => {
    const s = live();
    expect(s.reported).toBe("up");
    const d = step(s, { type: "StaleTick", now, ready });
    expect(d.effects).toEqual(want);
    expect(d.state.reported).toBe(connected ? "up" : "down");
  });

  const reopens = (fx: BusEffect[]) => fx.filter((e) => e.type === "Close" || e.type === "Open");
  const tick = (now: number, ready: number | null = OPEN): BusInput => ({ type: "StaleTick", now, ready });
  const opened_ = (now: number): BusInput => ({ type: "Opened", now, ready: OPEN });
  function run(from: BusState, inputs: BusInput[]): { s: BusState; reopenedAt: number[]; fx: BusEffect[] } {
    let s = from;
    const reopenedAt: number[] = [];
    const fx: BusEffect[] = [];
    for (const ev of inputs) {
      const d = step(s, ev);
      if (opens(d.effects).length && ev.type === "StaleTick") reopenedAt.push(ev.now - T);
      fx.push(...d.effects);
      s = d.state;
    }
    return { s, reopenedAt, fx };
  }
  const ticks = (from: number, to: number, every = TICK_MS, ready: number | null = OPEN) =>
    Array.from({ length: Math.floor((to - from) / every) + 1 }, (_, i) => tick(T + from + i * every, ready));
  const merged = (...lists: BusInput[][]) =>
    lists.flat().sort((a, b) => ("now" in a ? a.now : 0) - ("now" in b ? b.now : 0));

  it.each<[string, number, number]>([
    ["frame exactly STALE_MS ago, OPEN", T + STALE_MS, OPEN],
    ["frame long ago, OPEN", T + 10 * STALE_MS, OPEN],
    ["frame STALE_MS ago, CONNECTING", T + STALE_MS, CONNECTING],
  ])("StaleTick, %s: closes the stream, then reports down once, then opens a new one with the last event id", (_n, now, ready) => {
    const d = step(live(), tick(now, ready));
    expect(kinds(d.effects)).toEqual(["Close", "NotifyConnected", "Open"]);
    expect(opens(d.effects)).toEqual([{ scope: "all", lastEventId: "e1.1" }]);
  });

  it("guard: frames every 20 s (relay heartbeat) with a tick every 5 s for 10 min: never reopened", () => {
    const pings = Array.from({ length: 30 }, (_, i) => frame(T + (i + 1) * 20_000));
    expect(run(live(), merged(pings, ticks(TICK_MS, 600_000))).reopenedAt).toEqual([]);
  });

  it("silent for 10 min with a tick every 5 s: reopens at most once per STALE_MS, never back to back", () => {
    const at = run(live(), ticks(TICK_MS, 600_000)).reopenedAt;
    expect(at[0]).toBe(STALE_MS);
    const gaps = at.slice(1).map((t, i) => t - at[i]);
    expect(gaps.length).toBeGreaterThan(5);
    expect(Math.min(...gaps)).toBeGreaterThanOrEqual(STALE_MS);
    expect(Math.max(...gaps)).toBeLessThanOrEqual(STALE_MS + TICK_MS);
  });

  it("stale right after a reopen: the first tick reopens, none inside the next STALE_MS", () => {
    const first = step(live(), tick(T + STALE_MS));
    expect(opens(first.effects)).toHaveLength(1);
    const d = settle(first.state, [tick(T + STALE_MS + 1), tick(T + STALE_MS + TICK_MS), tick(T + 2 * STALE_MS)]);
    expect(reopens(d.effects)).toEqual([]);
  });

  it.each<[string, number | null]>([["no socket", null], ["a socket still reporting OPEN", OPEN]])(
    "guard: paused bus, %s: no reopen however long the silence", (_n, ready) => {
      const s = step(live(), { type: "Pause" }).state;
      const d = settle(s, [tick(T + STALE_MS, ready), tick(T + 10 * STALE_MS, ready)]);
      expect(reopens(d.effects)).toEqual([]);
    });

  it("guard: a retry armed by the error path: the stale tick leaves the reopen to it", () => {
    const s = step(live(), giveUp).state;
    expect(s.retry).not.toBeNull();
    for (const ready of [CLOSED, OPEN]) {
      expect(reopens(settle(s, [tick(T + STALE_MS, ready), tick(T + 10 * STALE_MS, ready)]).effects)).toEqual([]);
    }
  });

  it("guard: a scope restart armed: the stale tick leaves the reopen to it", () => {
    const s = step(live(), scopeTo("model:7")).state;
    expect(s.restart).not.toBeNull();
    expect(reopens(settle(s, [tick(T + STALE_MS), tick(T + 10 * STALE_MS)]).effects)).toEqual([]);
  });

  describe("the silence clock restarts on a frame or a fresh socket's first open, never on the browser's own retries", () => {
    it("ticks before the first frame, frames for an hour, then Errored(CONNECTING): reopens STALE_MS after the last frame", () => {
      const s0 = settle(opened(), [tick(T - TICK_MS, CONNECTING), opened_(T), frame(T, [], "e1.1")]).state;
      const pings = Array.from({ length: 180 }, (_, i) => frame(T + (i + 1) * 20_000));
      const hour = run(s0, merged(pings, ticks(TICK_MS, 3_600_000)));
      expect(hour.reopenedAt).toEqual([]);
      const E = T + 3_600_000 + 1_000;
      const after = run(hour.s, [{ type: "Errored", now: E, ready: CONNECTING, gen: hour.s.gen },
        ...ticks(3_600_000 + TICK_MS, 3_600_000 + 2 * STALE_MS, TICK_MS, CONNECTING)]);
      expect(after.reopenedAt[0]).toBeGreaterThanOrEqual(3_600_000 + STALE_MS);
      expect(after.reopenedAt[0]).toBeLessThan(3_600_000 + STALE_MS + TICK_MS);
    });

    const connecting = (now: number): Make => (s) => ({ type: "Errored", now, ready: CONNECTING, gen: s.gen });
    it.each<[string, (t: number) => Make[]]>([
      ["Errored(CONNECTING) every 20 s", (t) => [connecting(T + t)]],
      ["Errored(CONNECTING) then Opened every 20 s (empty 200s)", (t) => [connecting(T + t), opened_(T + t + 1)]],
    ])("live, then %s with no frame: one stale reopen at STALE_MS, reported down; the next frame brings it back", (_n, loop) => {
      let s = live();
      const fx: BusEffect[] = [];
      let reopenedAt = -1;
      for (let t = TICK_MS; t <= 2 * STALE_MS && reopenedAt < 0; t += TICK_MS) {
        const d = settle(s, [...(t % 20_000 === 0 ? loop(t) : []), tick(T + t, CONNECTING)]);
        if (opens(d.effects).length) reopenedAt = t;
        fx.push(...d.effects);
        s = d.state;
      }
      expect(reopenedAt).toBe(STALE_MS);
      expect(fx.filter((e) => e.type === "NotifyConnected")).toEqual([DOWN]);
      expect(step(s, frame(T + STALE_MS + 1)).effects).toContainEqual({ type: "NotifyConnected", link: "up" });
    });

    it("a socket that sat in CONNECTING ~44 s, then opens: not closed before STALE_MS from the open", () => {
      const r = run(opened(), [...ticks(0, 40_000, TICK_MS, CONNECTING), opened_(T + 44_000),
        ...ticks(45_000, 44_000 + 2 * STALE_MS)]);
      expect(r.reopenedAt[0]).toBeGreaterThanOrEqual(44_000 + STALE_MS);
    });

    it("a frameless socket whose first tick is late: the reopen counts from the open, not from that tick", () => {
      const r = run(opened(), [opened_(T), tick(T + 60_000)]);
      expect(r.reopenedAt).toEqual([60_000]);
    });
  });

  describe("a late tick (frozen tab, wake, hidden-tab clamp) never closes on the spot", () => {
    const onTime = () => run(live(), merged([frame(T + 20_000)], ticks(TICK_MS, 20_000))).s;

    it("frozen 60 s, then the queued ping lands: no reopen, no down report", () => {
      const r = run(onTime(), [tick(T + 80_000), frame(T + 80_001), ...ticks(85_000, 120_000)]);
      expect(r.reopenedAt).toEqual([]);
      expect(r.fx.filter((e) => e.type === "NotifyConnected")).toEqual([]);
    });

    it("frozen 60 s, no frame within the grace: one reopen a grace after wake", () => {
      const r = run(onTime(), [tick(T + 80_000), ...ticks(85_000, 80_000 + GRACE_MS + 2 * TICK_MS)]);
      expect(step(onTime(), tick(T + 80_000)).effects).toEqual([]);
      expect(r.reopenedAt).toEqual([80_000 + GRACE_MS]);
    });

    it("hidden tab, one tick a minute, dead stream: reopened by the second late tick", () => {
      const r = run(live(), [tick(T), tick(T + 60_000), tick(T + 120_000)]);
      expect(r.reopenedAt).toEqual([120_000]);
    });

    it("guard: hidden tab, one tick a minute, pings every 20 s: never reopened", () => {
      const pings = Array.from({ length: 30 }, (_, i) => frame(T + (i + 1) * 20_000 - 1));
      expect(run(live(), merged(pings, ticks(60_000, 600_000, 60_000))).reopenedAt).toEqual([]);
    });
  });

  describe("a stale reopen is one transition: close, report down once, then reopen", () => {
    const isDown = (fx: BusEffect) => fx.type === "NotifyConnected" && fx.link === "down";

    it("queued frames apply before the close, never after a Pause issued from the down callback", () => {
      const hot = settle(live(), [frame(T + 1, dms(1, 2, 3))]).state;
      expect(hot.flush).not.toBeNull();
      const d = settle(hot, [tick(T + 1 + STALE_MS)], once(isDown, [{ type: "Pause" }]));
      const down = d.effects.findIndex(isDown);
      expect(applied(d.effects.slice(0, down))).toEqual(dms(1, 2, 3));
      expect(applied(d.effects.slice(down))).toEqual([]);
      expect(opens(d.effects)).toEqual([]);
    });

    it("SetScope from the down callback: nothing opens on the new scope until the restart, which opens it from the cursor", () => {
      const d = settle(live(), [tick(T + STALE_MS)], once(isDown, [scopeTo("model:7")]));
      expect(opens(d.effects)).toEqual([]);
      expect(opens(step(d.state, restartFired).effects)).toEqual([{ scope: "model:7", lastEventId: "e1.1" }]);
    });
  });

  describe("a reopen with no cursor resyncs", () => {
    const resyncs = (fx: BusEffect[]) => applied(fx).filter(([t]) => t === "resync");

    it("stream dies before its first id-carrying frame: one resync once the new stream opens", () => {
      const s = settle(opened(), [opened_(T), frame(T)]).state;
      expect(s.lastEventId).toBe("");
      const re = step(s, tick(T + STALE_MS));
      expect(opens(re.effects)).toEqual([{ scope: "all", lastEventId: "" }]);
      expect(resyncs(re.effects)).toEqual([]);
      const d = settle(re.state, [opened_(T + STALE_MS + 1), opened_(T + STALE_MS + 2)]);
      expect(resyncs(d.effects)).toEqual([["resync", {}]]);
    });

    it("reopen with a cursor: no resync", () => {
      const re = step(live(), tick(T + STALE_MS));
      expect(resyncs(settle(re.state, [opened_(T + STALE_MS + 1)]).effects)).toEqual([]);
    });

    it("a first open (scope set) with no cursor: no resync", () => {
      expect(resyncs(settle(opened(), [opened_(T)]).effects)).toEqual([]);
    });
  });

  it.each<[string, BusInput[], boolean[]]>([
    ["Opened alone does not count as fresh", [{ type: "Opened", now: T, ready: OPEN }], []],
    ["the first frame (a ping) flips connected", [{ type: "Opened", now: T, ready: OPEN }, frame(T)], [true]],
    ["stale then a frame flips back", [
      { type: "Opened", now: T, ready: OPEN }, frame(T),
      { type: "StaleTick", now: T + STALE_MS, ready: OPEN }, frame(T + STALE_MS + 1)], [true, false, true]],
    ["ticks while fresh notify nothing", [
      { type: "Opened", now: T, ready: OPEN }, frame(T),
      { type: "StaleTick", now: T + 5_000, ready: OPEN }, { type: "StaleTick", now: T + 10_000, ready: OPEN }], [true]],
  ])("NotifyConnected timing: %s", (_n, evs, want) => {
    const { effects } = settle(opened(), evs);
    expect(effects.flatMap((e) => (e.type === "NotifyConnected" ? [e.link === "up"] : []))).toEqual(want);
  });
});

describe("planned reopens (rescope, idle, wake, pause) are not outages", () => {
  const notifies = (fx: BusEffect[]) => fx.flatMap((e) => (e.type === "NotifyConnected" ? [e.link] : []));
  const down = () => step(live(), { type: "StaleTick", now: T + 1, ready: null }).state;
  const wake: BusInput = { type: "Active", from: null, now: T, skip: new Set() };
  const planned: [string, Make[]][] = [
    ["SetScope + restart", [scopeTo("model:7"), restartFired]],
    ["Idle", [{ type: "Idle" }]],
    ["Idle + Active", [{ type: "Idle" }, wake]],
  ];
  const reopened = () => settle(live(), [scopeTo("model:7"), restartFired]).state;

  it.each([...planned, ["Pause", [{ type: "Pause" }]] as [string, Make[]]])("%s on a live stream: reopening, never down", (_n, how) => {
    expect(notifies(settle(live(), how).effects)).toEqual(["reopening"]);
  });

  it.each(planned)("%s on a down stream: stays down", (_n, how) => {
    const s = down();
    expect(s.reported).toBe("down");
    const d = settle(s, how);
    expect(notifies(d.effects)).toEqual([]);
    expect(d.state.reported).toBe("down");
  });

  it("Pause on a down stream ends the outage", () => {
    expect(notifies(step(down(), { type: "Pause" }).effects)).toEqual(["reopening"]);
  });

  it.each<[string, Make[], string[]]>([
    ["its first frame: up", [frame(T + 1)], ["up"]],
    ["Opened and ticks inside STALE_MS: still reopening", [{ type: "Opened", now: T + 1, ready: OPEN },
      { type: "StaleTick", now: T + 5_000, ready: OPEN }, { type: "StaleTick", now: T + STALE_MS, ready: OPEN }], []],
    ["Errored(CONNECTING): down", [(s) => ({ type: "Errored", now: T + 1, ready: CONNECTING, gen: s.gen })], ["down"]],
    ["Errored(CLOSED): down", [(s) => ({ type: "Errored", now: T + 1, ready: CLOSED, gen: s.gen })], ["down"]],
    ["silent past STALE_MS: stale reopen, down",
      Array.from({ length: STALE_MS / TICK_MS + 1 }, (_, i): BusInput => ({ type: "StaleTick", now: T + 1 + i * TICK_MS, ready: CONNECTING })), ["down"]],
  ])("a planned reopen, then %s", (_n, after, want) => {
    expect(notifies(settle(reopened(), after).effects)).toEqual(want);
  });
});

describe("adaptive apply", () => {
  const APPLY = { type: "Apply" };
  const ARM_FLUSH = { type: "After", ms: APPLY_WINDOW_MS, frame: true, fire: { type: "Flush" } };

  it.each<[string, [number, number][], object[]]>([
    ["a quiet stream applies each frame at once", [[0, 1], [RATE_SPAN_MS, 1], [2 * RATE_SPAN_MS, 1]], [APPLY]],
    [`${HOT_EVENTS_PER_S} events in a span still apply at once`, [[0, 1], [10, HOT_EVENTS_PER_S - 1]], [APPLY]],
    ["one more within the span queues and arms one flush", [[0, 1], [10, HOT_EVENTS_PER_S]], [ARM_FLUSH]],
    ["a hot batch frame queues on arrival", [[0, HOT_EVENTS_PER_S + 1]], [ARM_FLUSH]],
    ["while a flush is armed a frame only queues", [[0, HOT_EVENTS_PER_S + 1], [5 * RATE_SPAN_MS, 1]], []],
    ["the rate forgets frames a full span old", [[0, HOT_EVENTS_PER_S], [RATE_SPAN_MS, 1]], [APPLY]],
    ["an empty frame (ping, unlistened batch) applies nothing", [[0, HOT_EVENTS_PER_S + 1], [10, 0]], []],
  ])("%s", (_n, frames, want) => {
    let k = 0;
    const inputs = frames.map(([dt, n]) => frame(T + dt, Array.from({ length: n }, () => dm(++k))));
    const s = settle(live(), inputs.slice(0, -1)).state;
    expect(step(s, inputs[inputs.length - 1]).effects).toMatchObject(want);
  });

  const six = dms(1, 2, 3, 4, 5, 6);
  it.each<[string, Make[], BusEffect["type"][], Queued[]]>([
    ["Flush", [flushFired], ["Apply"], six],
    ["Pause", [{ type: "Pause" }], ["Apply", "Close", "NotifyConnected"], six],
    ["RestartFired after SetScope", [scopeTo("model:7"), restartFired],
      ["After", "Apply", "Close", "NotifyConnected", "Open"], six],
    ["RetryFired", [giveUp, retryFired],
      ["NotifyConnected", "Apply", "After", "Renew", "Apply", "Close", "Open"], [["__error", { readyState: CLOSED }], ...six]],
  ])("queued frames apply once, in arrival order, ahead of the next stream — via %s", (_n, trigger, want, wantApplied) => {
    const s = settle(live(), [frame(T, dms(1, 2, 3)), frame(T + 1, dms(4)), frame(T + 2, dms(5, 6))]).state;
    const d = settle(s, trigger);
    expect(kinds(d.effects)).toEqual(want);
    expect(applied(d.effects)).toEqual(wantApplied);
    expect(d.state.flush).toBeNull();
  });

  it("a flood, then Pause (applies the queue), then the flood's Flush: a no-op", () => {
    const flooded = step(live(), frame(T, dms(1, 2, 3))).state;
    const paused = step(flooded, { type: "Pause" }).state;
    const d = decide(paused, { type: "Flush", token: flooded.flush!.token });
    expect(d.effects).toEqual([]);
    expect(d.state).toBe(paused);
  });
});

describe("scope", () => {
  it.each<[string, BusState, Scope[], number[], BusEffect["type"][], { scope: Scope; lastEventId: string }[]]>([
    ["first scope: one Open after the restart, no last id", initialBusState, ["all"], [RESTART_MS],
      ["Close", "Open"], [{ scope: "all", lastEventId: "" }]],
    ["new scope: Close, then Open of the new scope from the last id", live(), ["model:7"], [RESTART_MS],
      ["Close", "NotifyConnected", "Open"], [{ scope: "model:7", lastEventId: "e1.1" }]],
    ["rapid switches: only the last restart acts, on the last scope", live(), ["model:7", "model:8"], [RESTART_MS, RESTART_MS],
      ["Close", "NotifyConnected", "Open"], [{ scope: "model:8", lastEventId: "e1.1" }]],
    ["the same scope is a no-op", live(), ["all"], [], [], []],
  ])("%s", (_n, from, scopes, wantDelays, wantKinds, wantOpens) => {
    const d = settle(from, scopes.map((scope): Make => scopeTo(scope)));
    const restarts = d.effects.flatMap((e) =>
      (e.type === "After" && e.fire.type === "RestartFired" ? [{ ms: e.ms, token: e.fire.token }] : []));
    expect(restarts.map((r) => r.ms)).toEqual(wantDelays);
    const tokens = restarts.map((r) => r.token);
    for (const tok of tokens.slice(0, -1)) expect(step(d.state, { type: "RestartFired", token: tok }).effects).toEqual([]);
    const fired = tokens.slice(-1).flatMap((token) => step(d.state, { type: "RestartFired", token }).effects);
    expect(kinds(fired)).toEqual(wantKinds);
    expect(opens(fired)).toEqual(wantOpens);
  });

  describe("a Creator switch resumes only from a position that changed within STALE_MS; its own open never resyncs, a failed connect + retry with no cursor after an earlier Opened does", () => {
    const rows: [string, () => BusState, number, string, number][] = [
      ["position changed 10 s ago: resume from it", live, T + 10_000, "e1.1", 0],
      ["position changed STALE_MS ago: resume from it", live, T + STALE_MS, "e1.1", 0],
      ["position changed 46 s ago, id-less pings since: fresh open", () => settle(live(), [frame(T + 20_000), frame(T + 40_000)]).state, T + 46_000, "", 1],
      ["same id 46 s ago, a ping naming it again 6 s ago: resume from it", () => settle(live(), [frame(T + 20_000), frame(T + 40_000, [], "e1.1")]).state, T + 46_000, "e1.1", 0],
      ["a ping naming the head 6 s ago, 10 min after the last event: resume from the head", () => settle(live(), [frame(T + 594_000, [], "e1.9")]).state, T + 600_000, "e1.9", 0],
      ["no position after an Opened: fresh open", () => settle(opened(), [{ type: "Opened", now: T, ready: OPEN }, frame(T)]).state, T + 10_000, "", 1],
      ["no position, never opened: fresh open", opened, T + 10_000, "", 0],
      ["a new stream seeded with a position that changed 46 s ago: fresh open", () => ({ ...initialBusState, lastEventId: "c.5", lastIdAt: T - 46_000 }), T, "", 0],
    ];
    const resyncs = (fx: BusEffect[]) => applied(fx).filter(([t]) => t === "resync").length;
    it.each(rows)("%s", (_n, from, at, wantId, wantRetryResyncs) => {
      const d = settle(from(), [scopeTo("model:7", at), restartFired]);
      expect(opens(d.effects).map((o) => o.lastEventId)).toEqual([wantId]);
      expect(resyncs(settle(d.state, [{ type: "Opened", now: at + 1, ready: OPEN }, { type: "Opened", now: at + 2, ready: OPEN }]).effects)).toBe(0);
      const after = settle(d.state, [giveUp, retryFired, { type: "Opened", now: at + 1, ready: OPEN }, { type: "Opened", now: at + 2, ready: OPEN }]);
      expect(resyncs([...d.effects, ...after.effects])).toBe(wantRetryResyncs);
    });
  });

  describe("one resume rule for a reopen on the same scope: a cursor resumes; no cursor after an Opened resyncs once; a first open does neither", () => {
    const seeded = (cursor: string): BusState => ({ ...initialBusState, lastEventId: cursor, lastIdAt: T });
    const first = (cursor: string) => settle(seeded(cursor), [scopeTo("all"), restartFired]).state;
    const wasOpen = (cursor: string) => settle(first(cursor), [{ type: "Opened", now: T, ready: OPEN }]).state;
    const reopens: [string, Make[]][] = [
      ["a failed connect + its retry", [giveUp, retryFired]],
    ];
    const rows: [string, () => BusState, Make[], string, number][] = [
      ["first open, seeded cursor", () => seeded("c.5"), [scopeTo("all"), restartFired], "c.5", 0],
      ["first open, no cursor", () => initialBusState, [scopeTo("all"), restartFired], "", 0],
      ...reopens.flatMap(([name, how]): [string, () => BusState, Make[], string, number][] => [
        [`${name}, cursor, opened before`, () => wasOpen("c.5"), how, "c.5", 0],
        [`${name}, cursor, never opened`, () => first("c.5"), how, "c.5", 0],
        [`${name}, no cursor, opened before`, () => wasOpen(""), how, "", 1],
        [`${name}, no cursor, never opened`, () => first(""), how, "", 0],
      ]),
    ];
    it.each(rows)("%s", (_n, from, how, wantId, wantResyncs) => {
      const d = settle(from(), how);
      expect(opens(d.effects).map((o) => o.lastEventId)).toEqual([wantId]);
      const after = settle(d.state, [{ type: "Opened", now: T + 1, ready: OPEN }, { type: "Opened", now: T + 2, ready: OPEN }]);
      expect(applied([...d.effects, ...after.effects]).filter(([t]) => t === "resync")).toHaveLength(wantResyncs);
    });
  });

  it("a scope change cancels an armed retry", () => {
    const armed = step(live(), giveUp).state;
    const s = settle(armed, [scopeTo("model:7"), restartFired]).state;
    expect(step(s, { type: "RetryFired", token: armed.retry! }).effects).toEqual([]);
  });
});

describe("eventsUrl", () => {
  it.each<[Scope, string | null, string, string]>([
    ["all", null, "", "/events?scope=all&lease=1"],
    ["model:7", null, "", "/events?scope=model%3A7&lease=1"],
    ["all", "tok", "e1.41", "/events?scope=all&lease=1&t=tok&last_event_id=e1.41"],
  ])("%s token=%s id=%s", (scope, tok, id, want) => {
    expect(eventsUrl(scope, tok, id)).toBe(want);
  });
});
