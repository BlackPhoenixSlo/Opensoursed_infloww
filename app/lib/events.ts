import { notifyManager } from "@tanstack/react-query";

import {
  type BusEffect, type BusInput, type BusState, CONNECTING, type Decision, type EventEnvelope, type Link, OPEN, type Queued, type Scope,
  decide, eventsUrl, follow, HEARD_MAX, initialBusState, isConnected, moneyIds, STALE_MS, TICK_MS,
} from "./eventBusReducer";
import {
  accountLive, allLive, blocked, cellBusReducer, downAccounts, INITIAL_CELL_BUS, liveChanges, protoOf, streamDiff, streamedPlan,
  INITIAL_MAP_LOAD, mapLoadReducer, type CellBusState, type Proto,
} from "./cellBusReducer";
import { onActorRenewed, renewActorOutcome, wakeDelay } from "./actorRenew";
import { cellMode } from "./cellFlag";
import { sseLost, watchSse } from "./chatterFacts";
import { currentCellMap, loadCellMap, noteCellLive, onCellMap, onCellsUp, setStreamGrey } from "./cellMap";
import type { CellMap } from "./cellInbox";
import { RelayError } from "./relay";
import { resolveShareToken } from "./shareToken";
import { serverOffset, setRelayOffset } from "./ageClock";
import { lagInit, lagReduce, recvNow, setArrival } from "./streamExcess";

export type { EventEnvelope, Scope } from "./eventBusReducer";

type Listener = (e: EventEnvelope, rawType: string) => void;
type StateFn = (connected: boolean) => void;
export interface StreamChange { connected: boolean; accounts: readonly string[] | null }

export function ssePoll(liveMs: number, offlineMs: number): () => number {
  return () => (eventBus.isConnected() ? liveMs : offlineMs);
}

interface Host {
  byType: Map<string, Set<Listener>>;
  emit(type: string, e: EventEnvelope): void;
  runBatch(fn: () => void): void;
  accountsOf(cell: string): readonly string[];
  streamState(s: Stream, link: Link): void;
  socketErrored(s: Stream): void;
  readonly jitter: number;
}

class Stream {
  state: BusState;
  es: EventSource | null = null;
  private staleCheckTimer: ReturnType<typeof setTimeout> | null = null;
  private staleExpectedAt = 0;
  private runDepth = 0;
  private disposed = false;
  private lag = lagInit();
  private sseId = "";

  constructor(private host: Host, readonly cell: string | undefined, private clock: boolean, cursor?: { id: string; at: number }) {
    this.state = { ...initialBusState, jitter: host.jitter, ...(cursor && { lastEventId: cursor.id, lastIdAt: cursor.at }) };
  }

  connected(): boolean {
    return isConnected(this.state, this.ready(), Date.now());
  }

  send(ev: BusInput) {
    if (!this.disposed) this.run(decide(this.state, ev));
  }

  dispose() {
    this.send({ type: "Pause" });
    this.disposed = true;
    this.clearStaleTimer();
  }

  kick() {
    if (this.state.retry !== null) this.send({ type: "RetryFired", token: this.state.retry });
  }

  attach(type: string) {
    if (this.es && !NOT_NATIVE.has(type)) this.attachNativeListener(this.es, type);
  }

  private ready(): number | null {
    return this.es ? this.es.readyState : null;
  }

  private clearStaleTimer() {
    if (this.staleCheckTimer) {
      clearTimeout(this.staleCheckTimer);
      this.staleCheckTimer = null;
    }
    this.staleExpectedAt = 0;
  }

  private armStaleTimer() {
    if (this.disposed) return this.clearStaleTimer();
    const ready = this.ready();
    const s = this.state;
    const watched = (ready === OPEN || ready === CONNECTING) && s.retry === null && !!s.scope && !s.paused && s.restart === null;
    if (!watched) return this.clearStaleTimer();
    const now = Date.now();
    const base = s.quietSince || now;
    const downAt = s.reported === "up" && s.lastEventAt > 0 ? s.lastEventAt + STALE_MS : Infinity;
    const target = s.graceUntil > now ? s.graceUntil : Math.min(base + STALE_MS, downAt);
    const prevExpected = this.staleExpectedAt;
    if (this.staleCheckTimer && prevExpected > now && target >= prevExpected && target - prevExpected < TICK_MS) return;
    this.clearStaleTimer();
    const wait = Math.min(Math.max(0, target - now), 3 * TICK_MS);
    this.staleExpectedAt = prevExpected > 0 && prevExpected <= now ? prevExpected : now + wait;
    this.staleCheckTimer = setTimeout(() => {
      this.staleCheckTimer = null;
      const firedAt = Date.now();
      const expected = this.staleExpectedAt;
      this.staleExpectedAt = 0;
      const late = expected > 0 && firedAt - expected > 3 * TICK_MS;
      this.state = { ...this.state, lastTickAt: late ? firedAt - 3 * TICK_MS - 1 : firedAt };
      this.send({ type: "StaleTick", now: firedAt, ready: this.ready() });
    }, wait);
  }

  private run({ state, effects }: Decision) {
    this.state = state;
    this.runDepth += 1;
    try {
      for (const fx of effects) this.perform(fx);
    } finally {
      this.runDepth -= 1;
      if (this.runDepth === 0) this.armStaleTimer();
    }
  }

  private perform(fx: BusEffect) {
    switch (fx.type) {
      case "Open":
        this.lag = lagReduce(this.lag, { type: "open" }).state;
        this.open(eventsUrl(fx.scope, resolveShareToken(), fx.lastEventId, this.cell), fx.gen);
        return;
      case "Close":
        if (fx.cause) sseLost(this);
        this.es?.close();
        this.es = null;
        return;
      case "After": {
        let frame: number | null = null;
        const fire = () => {
          clearTimeout(timer);
          if (frame !== null) cancelAnimationFrame(frame);
          this.send(fx.fire);
        };
        const timer = setTimeout(fire, fx.ms);
        if (fx.frame && typeof requestAnimationFrame === "function" && (typeof document === "undefined" || document.visibilityState !== "hidden")) {
          frame = requestAnimationFrame(fire);
        }
        return;
      }
      case "Then":
        this.run(follow(this.state, fx.event, this.ready()));
        return;
      case "Apply":
        this.applyAll(this.cell === undefined ? fx.events : fx.events.map((q) => this.namedResync(q, this.cell!)));
        return;
      case "NotifyConnected":
        this.host.streamState(this, fx.link);
        return;
      case "Renew": {
        if (this.cell === undefined) return;
        const go = () => void renewActorOutcome().then((o) => { if (o !== "ok") this.send({ type: "RenewFailed", outcome: o }); });
        const ms = wakeDelay(this.host.jitter);
        if (ms > 0) setTimeout(go, ms); else go();
        return;
      }
    }
  }

  private open(url: string, gen: number) {
    const es = new EventSource(url);
    watchSse(this, es);
    this.es = es;
    this.sseId = "";
    if (this.state.quietSince === 0) this.state = { ...this.state, quietSince: Date.now() };

    es.onopen = () => { if (this.es === es) this.send({ type: "Opened", now: Date.now(), ready: this.ready() }); };
    es.onmessage = (msg) => this.frame(es, msg, (raw) => [["message", parse(raw)]]);
    es.onerror = () => {
      if (this.es !== es) return;
      this.host.socketErrored(this);
      this.send({ type: "Errored", now: Date.now(), ready: this.ready(), gen });
    };

    es.addEventListener("ping", (msg) => {
      const p = parse((msg as MessageEvent).data);
      // EventSource repeats the last id on a ping without one; only the relay's `id` in the data is a new position.
      this.frame(es, msg as MessageEvent, (_raw, at) => this.pingEvents(p, at), typeof p.id === "string" ? p.id : "", true);
    });
    es.addEventListener("batch", (msg) => this.frame(es, msg as MessageEvent, (raw) => this.batchMembers(raw)));

    for (const type of this.host.byType.keys()) {
      if (NOT_NATIVE.has(type)) continue;
      this.attachNativeListener(es, type);
    }
  }

  private attachNativeListener(es: EventSource, type: string) {
    es.addEventListener(type, (msg) => this.frame(es, msg as MessageEvent, (raw) => [[type, parse(raw)]]));
  }

  private frame(es: EventSource, msg: MessageEvent, read: (raw: string, at: number) => Queued[], id?: string, ping?: true) {
    if (this.es !== es) return;
    const idLine = msg.lastEventId !== this.sseId ? msg.lastEventId : "";
    this.sseId = msg.lastEventId;
    const at = recvNow();
    const events = read(msg.data, at);
    this.stamp(events, at);
    this.send({ type: "Frame", now: Date.now(), ready: this.ready(), id: id ?? idLine, events, ...(ping && { ping }) });
  }

  private stamp(events: Queued[], at: number) {
    const members = events.flatMap(([type, e]) => (type !== "ping" && typeof e === "object" && e !== null ? [e] : []));
    if (!members.length) return;
    const step = lagReduce(this.lag, { type: "frame", sts: members.map((e) => e.__st), at });
    this.lag = step.state;
    step.marks.forEach((m, i) => { if (!m.replayed) setArrival(members[i], { at, excessMs: m.excessMs }); });
  }

  // Every ping's ts sets the Relay-clock offset: a ping is never replayed, an event's `now` is as old as its send.
  // Cells: control's clock only, so the offset doesn't flip between Relays.
  private pingEvents(p: EventEnvelope, at: number): Queued[] {
    this.lag = lagReduce(this.lag, { type: "ping", st: p.__st, at }).state;
    if (this.clock && typeof p.ts === "number" && Number.isFinite(p.ts)) {
      setRelayOffset(serverOffset(p.ts * 1000, Date.now()));
    }
    if (!this.host.byType.has("ping")) return [];
    const fresh = p.fresh;
    return fresh && typeof fresh === "object" && !Array.isArray(fresh) ? [["ping", p]] : [];
  }

  private namedResync([type, e]: Queued, cell: string): Queued {
    return type === "resync" && e.cell === undefined ? [type, { ...e, cell, accounts: [...this.host.accountsOf(cell)] }] : [type, e];
  }

  private applyAll(events: Queued[]) {
    if (!events.length) return;
    this.host.runBatch(() => {
      for (const [t, e] of events) this.host.emit(t, e);
    });
  }

  private batchMembers(raw: string): Queued[] {
    let members: { type?: unknown; data?: unknown }[];
    try {
      members = JSON.parse(raw);
    } catch {
      return [];
    }
    if (!Array.isArray(members)) return [];
    const events: Queued[] = [];
    for (const m of members) {
      if (typeof m?.type !== "string" || !this.host.byType.has(m.type)) continue;
      events.push([m.type, (m.data ?? {}) as EventEnvelope]);
    }
    return events;
  }
}

function pageProto(): Proto {
  if (typeof performance === "undefined" || typeof performance.getEntriesByType !== "function") return "unknown";
  const res = performance.getEntriesByType("resource") as PerformanceResourceTiming[];
  const hop = res.findLast?.((e) => e.name.includes("/auth/cells"))?.nextHopProtocol
    || (performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined)?.nextHopProtocol;
  return protoOf(hop);
}

class EventBus implements Host {
  byType = new Map<string, Set<Listener>>();
  private streams = new Map<string, Stream>();
  readonly jitter = Math.random();
  private cursors = new Map<string, { id: string; at: number }>();
  private scope: Scope | null = null;
  private idling = false;
  private idleFrom = new Map<string, string | null>();
  private heard = new Set<string>();
  private cells: CellBusState = INITIAL_CELL_BUS;
  private legacyUp = false;
  private map: CellMap | null = null;
  private watching: (() => void)[] | null = null;
  private wakeOff: (() => void) | null = null;
  private mapRetry: ReturnType<typeof setTimeout> | null = null;
  private mapLoad = INITIAL_MAP_LOAD;
  private mapShownAt = -Infinity;
  private mapLoads = 0;
  private stateListeners = new Set<{ fn: StateFn; account?: string }>();
  private streamListeners = new Set<(c: StreamChange) => void>();
  private blockedListeners = new Set<() => void>();
  private batchDepth = 0;
  private batchFlushers = new Set<() => void>();

  inBatch(): boolean {
    return this.batchDepth > 0;
  }

  onBatchEnd(fn: () => void): () => void {
    this.batchFlushers.add(fn);
    return () => { this.batchFlushers.delete(fn); };
  }

  runBatch(fn: () => void): void {
    notifyManager.batch(() => {
      this.batchDepth += 1;
      try {
        fn();
      } finally {
        this.batchDepth -= 1;
        if (this.batchDepth === 0) {
          for (const flush of [...this.batchFlushers]) {
            try { flush(); } catch (err) { console.error("[events] batch flusher error", err); }
          }
        }
      }
    });
  }

  isConnected(accountId?: string): boolean {
    const legacy = this.streams.get("");
    if (legacy) return legacy.connected();
    if (accountId !== undefined) return accountLive(this.cells, accountId) && this.streamOf(accountId)!.connected();
    return allLive(this.cells) && this.cells.planned.every((p) => p.scope === "badges" || !!this.streams.get(p.cell)?.connected());
  }

  onStateChange(fn: StateFn, accountId?: string): () => void {
    const entry = { fn, account: accountId };
    this.stateListeners.add(entry);
    try { fn(this.isConnected(accountId)); } catch { }
    return () => { this.stateListeners.delete(entry); };
  }

  onStreamState(fn: (c: StreamChange) => void): () => void {
    this.streamListeners.add(fn);
    return () => { this.streamListeners.delete(fn); };
  }

  liveBlocked = (): boolean => blocked(this.cells);

  onBlocked = (fn: () => void): (() => void) => {
    this.blockedListeners.add(fn);
    return () => { this.blockedListeners.delete(fn); };
  };

  private ensureWake() {
    if (this.wakeOff || typeof window === "undefined") return;
    const wake = (shown: boolean) => {
      if (cellMode()) this.wakeMap(shown);
      for (const s of this.streams.values()) s.send({ type: "Woke", now: Date.now() });
    };
    const woke = () => wake(false);
    const shown = () => { if (document.visibilityState === "visible") wake(true); };
    window.addEventListener("online", woke);
    document.addEventListener("visibilitychange", shown);
    this.wakeOff = () => {
      window.removeEventListener("online", woke);
      document.removeEventListener("visibilitychange", shown);
    };
  }

  setScope(scope: Scope) {
    this.scope = scope;
    this.ensureWake();
    if (!cellMode()) {
      this.legacy().send({ type: "SetScope", scope, now: Date.now() });
      return;
    }
    this.resetMapLoad();
    if (!this.watching) {
      this.watching = [
        onCellMap(() => { if (currentCellMap() !== this.map) this.replan(); }),
        onCellsUp((cell) => this.streams.get(cell)?.kick()),
        onActorRenewed(() => { for (const s of this.streams.values()) s.send({ type: "PassRenewed" }); }),
      ];
    }
    this.replan();
  }

  unwatch() {
    for (const stop of this.watching ?? []) stop();
    this.watching = null;
    this.wakeOff?.();
    this.wakeOff = null;
  }

  idle(on: boolean) {
    if (on === this.idling) return;
    this.idling = on;
    if (on) {
      this.heard.clear();
      for (const [key, s] of this.streams) this.noteIdleFrom(key, s);
      for (const s of this.streams.values()) s.send({ type: "Idle" });
      return;
    }
    const skip: ReadonlySet<string> = new Set(this.heard);
    for (const [key, s] of this.streams) s.send({ type: "Active", from: this.idleFrom.get(key) ?? null, now: Date.now(), skip });
    for (const [key, from] of this.idleFrom) {
      if (this.streams.has(key)) continue;
      if (from) this.cursors.set(key, { id: from, at: Date.now() });
      else this.cursors.delete(key);
    }
    this.idleFrom.clear();
    this.heard.clear();
  }

  private noteIdleFrom(key: string, s: Stream) {
    if (!this.idleFrom.has(key)) this.idleFrom.set(key, s.state.lastEventId || null);
  }

  badgesOnly(cell: string): boolean {
    return this.cells.planned.some((p) => p.cell === cell && p.scope === "badges");
  }

  isPaused(): boolean {
    return this.idling;
  }

  on(type: string, fn: Listener): () => void {
    if (!this.byType.has(type)) {
      this.byType.set(type, new Set());
      for (const s of this.streams.values()) s.attach(type);
    }
    this.byType.get(type)!.add(fn);
    return () => {
      this.byType.get(type)?.delete(fn);
    };
  }

  emit(type: string, parsed: EventEnvelope) {
    if (this.idling) this.hear(moneyIds([type, parsed]));
    const exact = this.byType.get(type);
    const wild = this.byType.get("*");
    if (exact) for (const fn of exact) safe(fn, parsed, type);
    if (wild) for (const fn of wild) safe(fn, parsed, type);
  }

  private hear(ids: string[]) {
    for (const id of ids) {
      this.heard.add(id);
      if (this.heard.size > HEARD_MAX) this.heard.delete(this.heard.values().next().value!);
    }
  }

  accountsOf(cell: string): readonly string[] {
    return this.cells.planned.find((p) => p.cell === cell)?.accounts ?? [];
  }

  streamState(s: Stream, link: Link) {
    const connected = link === "up";
    if (s.cell === undefined) {
      if (connected === this.legacyUp) return;
      this.legacyUp = connected;
      for (const { fn } of this.stateListeners) notify(fn, connected);
      for (const fn of this.streamListeners) safe2(fn, { connected, accounts: null });
      return;
    }
    if (connected) noteCellLive(s.cell, true);
    const prev = this.cells;
    this.cells = cellBusReducer(prev, { type: "Live", cell: s.cell, link });
    this.publish(prev);
  }

  socketErrored(s: Stream) {
    if (s.cell !== undefined) noteCellLive(s.cell, false);
  }

  private legacy(): Stream {
    let s = this.streams.get("");
    if (!s) {
      s = new Stream(this, undefined, true);
      this.streams.set("", s);
      if (this.idling) { this.noteIdleFrom("", s); s.send({ type: "Idle" }); }
    }
    return s;
  }

  private streamOf(accountId: string): Stream | undefined {
    const p = streamedPlan(this.cells, accountId);
    return p && this.streams.get(p.cell);
  }

  private resetMapLoad() {
    if (this.mapRetry) clearTimeout(this.mapRetry);
    this.mapRetry = null;
    this.mapLoad = mapLoadReducer(this.mapLoad, "reset");
  }

  private wakeMap(shown: boolean) {
    if (shown) {
      if (Date.now() - this.mapShownAt < MAP_SHOWN_GAP_MS) return;
      this.mapShownAt = Date.now();
    }
    this.mapStep("woke");
  }

  private mapStep(action: "woke" | "retry") {
    const was = this.mapLoad.phase;
    this.mapLoad = mapLoadReducer(this.mapLoad, action);
    if (was !== "waiting" || this.mapLoad.phase !== "ready") return;
    if (this.mapRetry) clearTimeout(this.mapRetry);
    this.mapRetry = null;
    this.replan();
  }

  private replan() {
    if (!this.scope) return;
    const m = currentCellMap();
    if (!m) {
      if (this.mapLoad.phase !== "ready") return;
      const load = ++this.mapLoads;
      this.mapLoad = mapLoadReducer(this.mapLoad, { type: "start", load });
      void loadCellMap().catch((error: unknown) => {
        const denied = error instanceof RelayError && (error.status === 401 || error.status === 403);
        const prev = this.mapLoad;
        this.mapLoad = mapLoadReducer(prev, { type: denied ? "denied" : "failed", load });
        if (this.mapLoad === prev) return;
        if (this.mapLoad.phase === "ready") return this.replan();
        if (this.mapLoad.phase !== "waiting") return;
        this.mapRetry = setTimeout(() => this.mapStep("retry"), this.mapLoad.delay);
      });
      return;
    }
    this.resetMapLoad();
    const sameGrant = this.map?.actor === m.actor && this.map.grant_gen === m.grant_gen;
    if (!sameGrant) { this.cursors.clear(); this.idleFrom.clear(); }
    this.map = m;
    const prev = this.cells;
    this.cells = cellBusReducer(prev, { type: "Plan", map: m, scope: this.scope, proto: pageProto() });
    const diff = streamDiff(prev.planned, this.cells.planned);
    for (const cell of diff.close) {
      const stream = this.streams.get(cell);
      if (sameGrant && stream?.state.lastEventId) this.cursors.set(cell, { id: stream.state.lastEventId, at: stream.state.lastIdAt });
      stream?.dispose();
      this.streams.delete(cell);
    }
    for (const p of diff.rescope) this.streams.get(p.cell)?.send({ type: "SetScope", scope: p.scope, now: Date.now() });
    for (const p of diff.open) {
      const s = new Stream(this, p.cell, p.cell === m.control, this.cursors.get(p.cell));
      this.cursors.delete(p.cell);
      this.streams.set(p.cell, s);
      if (this.idling) { this.noteIdleFrom(p.cell, s); s.send({ type: "Idle" }); }
      s.send({ type: "SetScope", scope: p.scope, now: Date.now() });
    }
    this.publish(prev);
  }

  private publish(prev: CellBusState) {
    const next = this.cells;
    if (prev === next) return;
    if (blocked(prev) !== blocked(next)) for (const fn of this.blockedListeners) fn();
    setStreamGrey(downAccounts(next));
    const changes = liveChanges(prev, next);
    const was = allLive(prev);
    const now = allLive(next);
    for (const { fn, account } of this.stateListeners) {
      if (account === undefined) {
        if (was !== now) notify(fn, now);
        continue;
      }
      if (accountLive(prev, account) !== accountLive(next, account)) notify(fn, accountLive(next, account));
    }
    for (const c of changes) for (const fn of this.streamListeners) safe2(fn, { connected: c.live, accounts: c.accounts });
  }
}

const MAP_SHOWN_GAP_MS = 5_000;
const NOT_NATIVE = new Set(["*", "__error", "ping"]);

function parse(raw: string): EventEnvelope {
  try {
    return JSON.parse(raw);
  } catch {
    return { __raw: raw } as EventEnvelope;
  }
}

function safe(fn: Listener, e: EventEnvelope, type: string) {
  try {
    fn(e, type);
  } catch (err) {
    console.error("[events] listener error", err);
  }
}

function safe2(fn: (c: StreamChange) => void, c: StreamChange) {
  try { fn(c); } catch (err) { console.error("[events] stream listener error", err); }
}

function notify(fn: StateFn, connected: boolean) {
  try { fn(connected); } catch (err) { console.error("[events] state listener error", err); }
}

export const eventBus = new EventBus();
