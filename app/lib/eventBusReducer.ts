export type Scope = "all" | "badges" | "money" | `model:${string}`;

export interface EventEnvelope {
  __account_id?: string;
  __account_name?: string;
  __account_color?: string;
  [key: string]: unknown;
}

// 2.25x the 20 s backend heartbeat: two missed pings absorb hiccups; tighter is jittery, looser delays offline-poll
export const STALE_MS = 45_000;
export const RETRY_MIN_MS = 5_000;
export const RETRY_MAX_MS = 60_000;
export const RESTART_MS = 50;
export const TICK_MS = 5_000;
export const GRACE_MS = 2 * TICK_MS;
export const RENEW_GAP_MS = 30_000;
const LATE_TICK_MS = 3 * TICK_MS;
// A quiet inbox (<=2 ev/s) applies instantly; hot applies per frame, or after 250 ms where frames don't run (hidden tab), inside the 2 s SSE-lag budget
export const HOT_EVENTS_PER_S = envNum(process.env.NEXT_PUBLIC_SSE_HOT_EVPS, 2);
export const APPLY_WINDOW_MS = envNum(process.env.NEXT_PUBLIC_SSE_APPLY_WINDOW_MS, 250);
export const RATE_SPAN_MS = 1_000;

export const CONNECTING = 0;
export const OPEN = 1;
export const CLOSED = 2;

function envNum(v: string | undefined, fallback: number): number {
  const n = Number(v);
  return v != null && v !== "" && Number.isFinite(n) && n >= 0 ? n : fallback;
}

export type Queued = [string, EventEnvelope];

export type Link = "up" | "reopening" | "down";

export const HEARD_MAX = 500;
export const IDLE_TOAST_TYPES: ReadonlySet<string> = new Set(["tip", "tips", "purchase", "purchases", "paided_message", "paided_post", "subscribed", "subscriber", "subscription"]);
const idleToast = (t: unknown) => !!t && typeof t === "object" && IDLE_TOAST_TYPES.has(String((t as { type?: unknown }).type ?? "").toLowerCase());
const chatTip = (e: EventEnvelope) => (e.api2_chat_message as { isTip?: unknown; id?: unknown } | undefined);

export function idleMoney(q: Queued): Queued | null {
  const [type, e] = q;
  if (type === "purchase_notified") return q;
  if (type === "api2_chat_message") return chatTip(e)?.isTip === true ? q : null;
  if (type === "chat_bumped") return (e.chat_bumped as { is_tip?: unknown } | undefined)?.is_tip === true ? q : null;
  if (type !== "toasts" || !Array.isArray(e.toasts)) return null;
  const items = e.toasts.filter(idleToast);
  return !items.length ? null : items.length === e.toasts.length ? q : [type, { ...e, toasts: items }];
}

export function moneyIds([type, e]: Queued): string[] {
  const aid = String(e.__account_id ?? "");
  if (type === "toasts" && Array.isArray(e.toasts)) {
    return e.toasts.flatMap((t) => (t && typeof t === "object" && (t as { id?: unknown }).id != null ? [`${aid}:t:${String((t as { id: unknown }).id)}`] : []));
  }
  const m = type === "api2_chat_message" ? chatTip(e) : undefined;
  if (m) return m.isTip === true && m.id != null ? [`${aid}:m:${String(m.id)}`] : [];
  const p = type === "purchase_notified" ? (e.purchase_notified as { notif_id?: unknown } | undefined) : undefined;
  return p?.notif_id != null ? [`${aid}:p:${String(p.notif_id)}`] : [];
}

export interface BusState {
  scope: Scope | null;
  paused: boolean;
  idle: boolean;
  skip: ReadonlySet<string> | null;
  gen: number;
  lastEventId: string;
  lastIdAt: number;
  lastEventAt: number;
  quietSince: number;
  lastTickAt: number;
  graceUntil: number;
  resyncOnOpen: boolean;
  opened: boolean;
  switchOpen: boolean;
  renew: "none" | "waiting" | "failed" | "worked" | "denied";
  renewAskedAt: number;
  renewDue: number | null;
  renewArmed: boolean;
  jitter: number;
  refused: boolean;
  reported: Link;
  nativeRetry: boolean;
  retryMs: number;
  retry: number | null;
  restart: number | null;
  flush: { token: number; events: Queued[] } | null;
  nextToken: number;
  arrivals: [number, number][];
}

export const initialBusState: BusState = {
  scope: null, paused: false, idle: false, skip: null, gen: 1, lastEventId: "", lastIdAt: 0, lastEventAt: 0, quietSince: 0, lastTickAt: 0, graceUntil: 0, resyncOnOpen: false, opened: false, switchOpen: false, renew: "none", renewAskedAt: 0, renewDue: null, renewArmed: false, jitter: 0, refused: false, reported: "down", nativeRetry: false,
  retryMs: RETRY_MIN_MS, retry: null, restart: null, flush: null, nextToken: 1, arrivals: [],
};

export type BusInput =
  | { type: "SetScope"; scope: Scope; now: number }
  | { type: "RestartFired"; token: number }
  | { type: "Pause" }
  | { type: "Idle" }
  | { type: "Active"; from: string | null; now: number; skip: ReadonlySet<string> }
  | { type: "Opened"; now: number; ready: number | null }
  | { type: "Errored"; now: number; ready: number | null; gen: number }
  | { type: "Frame"; now: number; ready: number | null; id: string; events: Queued[]; ping?: true }
  | { type: "RetryFired"; token: number }
  | { type: "StaleTick"; now: number; ready: number | null }
  | { type: "Flush"; token: number }
  | { type: "PassRenewed" }
  | { type: "RenewFailed"; outcome: "retry" | "denied" }
  | { type: "RenewDue"; token: number }
  | { type: "Woke"; now: number };

export type FollowUp =
  | { type: "Teardown"; cause?: LostCause }
  | { type: "Connect"; gen: number }
  | { type: "Admit"; now: number; events: Queued[] }
  | { type: "ReportError"; gen: number; now: number }
  | { type: "MaybeRetry"; gen: number; now: number };

export type LostCause = "stale" | "error";

export type BusEffect =
  | { type: "Open"; scope: Scope; lastEventId: string; gen: number }
  | { type: "Close"; cause?: LostCause }
  | { type: "After"; ms: number; fire: BusInput; frame?: true }
  | { type: "Apply"; events: Queued[] }
  | { type: "NotifyConnected"; link: Link }
  | { type: "Renew" }
  | { type: "Then"; event: FollowUp };

export interface Decision {
  state: BusState;
  effects: BusEffect[];
}

export function isConnected(s: BusState, ready: number | null, now: number): boolean {
  return ready === OPEN && now - s.lastEventAt < STALE_MS;
}

export function eventsUrl(scope: Scope, token: string | null, lastEventId: string, cell?: string): string {
    // lease=1: this app renews its own View lease; the relay leases all Creators for an unmarked (legacy) stream
  const qs = new URLSearchParams({ scope, lease: "1" });
  if (token) qs.set("t", token);
  if (lastEventId) qs.set("last_event_id", lastEventId);
  if (cell) qs.set("cell", cell);
  return `/events?${qs.toString()}`;
}

export function decide(state: BusState, ev: BusInput): Decision {
  switch (ev.type) {
    case "SetScope": {
      if (state.scope === ev.scope) return none(state);
      const token = state.nextToken;
      return {
        state: { ...state, ...episodeOver("none"), scope: ev.scope, lastEventId: ev.now - state.lastIdAt <= STALE_MS ? state.lastEventId : "", restart: token, nextToken: token + 1 },
        effects: [{ type: "After", ms: RESTART_MS, fire: { type: "RestartFired", token } }],
      };
    }
    case "RestartFired":
      if (state.restart !== ev.token) return none(state);
      return reconnect({ ...state, restart: null, switchOpen: true });
    case "Pause":
      if (state.paused) return none(state);
      return reconnect({ ...state, paused: true, renewDue: null });
    case "Idle":
      if (state.idle) return none(state);
      return reconnect({ ...state, idle: true, skip: null });
    case "Active": {
      if (!state.idle) return none(state);
      const skip = new Set([...ev.skip, ...(state.flush?.events.flatMap(moneyIds) ?? [])]);
      return reconnect({ ...state, idle: false, lastEventId: ev.from ?? "", lastIdAt: ev.from ? ev.now : 0, skip: skip.size ? skip : null });
    }
    case "RetryFired":
      if (state.retry !== ev.token) return none(state);
      return reconnect(state, "error");
        // deliberately no freshness bump: a reopened socket over a hung pump stays "disconnected"
    case "Opened": {
      const d = notify({ ...state, quietSince: state.nativeRetry ? state.quietSince || ev.now : ev.now, graceUntil: 0, retryMs: RETRY_MIN_MS, resyncOnOpen: false, opened: true, ...episodeOver("none"), refused: false }, ev.ready, ev.now);
      if (!state.resyncOnOpen || state.idle) return d;
      return { state: d.state, effects: [...d.effects, { type: "Apply", events: [["resync", {}]] }] };
    }
    // EventSource retries a dropped or empty-200 socket itself: only a frame restarts the silence clock, or the loop never goes stale
    case "Errored":
      if (ev.gen !== state.gen) return none(state);
      return then(
        notify({ ...state, quietSince: state.quietSince || ev.now, graceUntil: 0, lastEventAt: 0, nativeRetry: true }, ev.ready, ev.now, true),
        { type: "ReportError", gen: ev.gen, now: ev.now });
    case "Frame": {
      const events = sift(state, ev.events);
      return then(
        notify({ ...alive(state, ev.now), skip: ev.ping ? null : state.skip, lastEventId: ev.id || state.lastEventId, lastIdAt: ev.id ? ev.now : state.lastIdAt, lastEventAt: ev.now }, ev.ready, ev.now),
        { type: "Admit", now: ev.now, events });
    }
    case "StaleTick":
      return staleTick(state, ev.ready, ev.now);
    case "Flush":
      if (state.flush?.token !== ev.token) return none(state);
      return flushPending(state);
    case "PassRenewed": {
      const s = state.renew === "denied" ? { ...state, renew: "none" as const } : state;
      if (!s.refused || s.paused) return none(s);
      return reconnect({ ...s, refused: false, renew: s.renew === "none" ? "none" : "worked", renewDue: null });
    }
    case "RenewFailed": {
      if (state.renew !== "waiting") return none(state);
      if (ev.outcome === "denied") return none({ ...state, renew: "denied", renewDue: null });
      if (state.renewArmed) return none({ ...state, renew: "failed" });
      const token = state.nextToken;
      return {
        state: { ...state, renew: "failed", renewArmed: true, renewDue: token, nextToken: token + 1 },
        effects: [{ type: "After", ms: RENEW_GAP_MS, fire: { type: "RenewDue", token } }],
      };
    }
    case "RenewDue":
      if (state.renewDue !== ev.token || state.paused) return none(state);
      return reconnect({ ...state, renewDue: null }, "error");
    case "Woke":
      if (state.paused || state.renew !== "failed" || ev.now - state.renewAskedAt < RENEW_GAP_MS) return none(state);
      return { state: { ...state, renew: "waiting", renewAskedAt: ev.now }, effects: [{ type: "Renew" }] };
  }
}

export function follow(state: BusState, ev: FollowUp, ready: number | null): Decision {
  switch (ev.type) {
    case "Teardown": {
      const gen = state.gen + 1;
      // A planned reopen (rescope, idle, wake) of a live stream is not an outage, but never masks one; a pause ends one
      const link: Link = ev.cause ? "down" : state.paused || state.reported === "up" ? "reopening" : state.reported;
      const d = report({ ...state, gen, lastEventAt: 0, quietSince: 0, graceUntil: 0, nativeRetry: false }, link);
      return then({ state: d.state, effects: [ev.cause ? { type: "Close", cause: ev.cause } : { type: "Close" }, ...d.effects] }, { type: "Connect", gen });
    }
    case "Connect":
      if (state.gen !== ev.gen || !canOpen(state)) return none(state);
      return {
        state: { ...state, resyncOnOpen: state.resyncOnOpen || (state.opened && !state.lastEventId && !state.switchOpen), switchOpen: false },
        effects: [{ type: "Open", scope: state.idle ? "money" : state.scope, lastEventId: state.lastEventId, gen: state.gen }],
      };
    case "Admit":
      return admit(state, ev.events, ev.now);
    case "ReportError":
      return then(
        { state, effects: [{ type: "Apply", events: [["__error", ready === null ? {} : { readyState: ready }]] }] },
        { type: "MaybeRetry", gen: ev.gen, now: ev.now });
    case "MaybeRetry": {
      if (ev.gen !== state.gen || ready !== CLOSED) return none(state);
      // EventSource hides the status: CLOSED means the open was refused, and a stale oi_actor is the refusal a renew fixes
      const ask = (state.renew === "none" || state.renew === "failed") && ev.now - state.renewAskedAt >= RENEW_GAP_MS;
      const s: BusState = ask ? { ...state, refused: true, renew: "waiting", renewAskedAt: ev.now } : { ...state, refused: true };
      const renew: BusEffect[] = ask ? [{ type: "Renew" }] : [];
      if (s.retry !== null) return { state: s, effects: renew };
      const token = s.nextToken;
      return {
        state: { ...s, retry: token, nextToken: token + 1, retryMs: Math.min(s.retryMs * 2, RETRY_MAX_MS) },
        effects: [{ type: "After", ms: state.renew === "failed" ? Math.round(s.retryMs * (1 + s.jitter / 2)) : s.retryMs, fire: { type: "RetryFired", token } }, ...renew],
      };
    }
  }
}

// `skip` lives until the first ping, which the relay sends only after the wake replay
function sift(s: BusState, events: Queued[]): Queued[] {
  if (s.idle) return events.flatMap((q) => { const m = idleMoney(q); return m ? [m] : []; });
  const skip = s.skip;
  if (!skip) return events;
  return events.filter((q) => { const ids = moneyIds(q); return !ids.length || ids.some((id) => !skip.has(id)); });
}

function episodeOver(renew: "none" | "denied"): Pick<BusState, "renew" | "renewDue" | "renewArmed"> {
  return { renew, renewDue: null, renewArmed: false };
}

function canOpen(s: BusState): s is BusState & { scope: Scope } {
  return !!s.scope && !s.paused && s.restart === null;
}

function none(state: BusState): Decision {
  return { state, effects: [] };
}

function then(d: Decision, event: FollowUp): Decision {
  return { state: d.state, effects: [...d.effects, { type: "Then", event }] };
}

function reconnect(state: BusState, cause?: LostCause): Decision {
  return then(flushPending({ ...state, retry: null }), cause ? { type: "Teardown", cause } : { type: "Teardown" });
}

// A half-open socket (Wi-Fi switch, sleep, NAT timeout) never errors, so silence is the only signal to reopen
function staleTick(state: BusState, ready: number | null, now: number): Decision {
  const late = state.lastTickAt > 0 && now - state.lastTickAt > LATE_TICK_MS;
  const s = { ...state, lastTickAt: now };
  const watched = (ready === OPEN || ready === CONNECTING) && s.retry === null && canOpen(s);
  if (!watched) return notify({ ...s, graceUntil: 0 }, ready, now);
  if (s.quietSince === 0) return notify({ ...s, quietSince: now }, ready, now);
  if (now - s.quietSince < STALE_MS) return notify(s, ready, now);
  if (s.graceUntil > now) return none(s);
  // A late tick may run ahead of a ping queued during the freeze: give that ping a grace to land
  if (s.graceUntil === 0 && late) return none({ ...s, graceUntil: now + GRACE_MS });
  return reconnect(s, "stale");
}

function alive(s: BusState, now: number): BusState {
  return { ...s, quietSince: now, graceUntil: 0 };
}

function notify(s: BusState, ready: number | null, now: number, lost = false): Decision {
  if (isConnected(s, ready, now)) return report(s, "up");
  return report(s, lost || s.reported === "up" ? "down" : s.reported);
}

function report(s: BusState, link: Link): Decision {
  if (link === s.reported) return none(s);
  return { state: { ...s, reported: link }, effects: [{ type: "NotifyConnected", link }] };
}

function admit(s: BusState, events: Queued[], now: number): Decision {
  if (!events.length) return none(s);
  const arrivals = [...s.arrivals, [now, events.length] as [number, number]];
  let drop = 0;
  while (drop < arrivals.length && now - arrivals[drop][0] >= RATE_SPAN_MS) drop++;
  const recent = arrivals.slice(drop);
  if (s.flush !== null) {
    return { state: { ...s, arrivals: recent, flush: { ...s.flush, events: [...s.flush.events, ...events] } }, effects: [] };
  }
  let rate = 0;
  for (const [, n] of recent) rate += n;
  if (rate <= HOT_EVENTS_PER_S) return { state: { ...s, arrivals: recent }, effects: [{ type: "Apply", events }] };
  const token = s.nextToken;
  return {
    state: { ...s, arrivals: recent, flush: { token, events }, nextToken: token + 1 },
    effects: [{ type: "After", ms: APPLY_WINDOW_MS, fire: { type: "Flush", token }, frame: true }],
  };
}

function flushPending(s: BusState): Decision {
  if (s.flush === null) return none(s);
  return { state: { ...s, flush: null }, effects: [{ type: "Apply", events: s.flush.events }] };
}
