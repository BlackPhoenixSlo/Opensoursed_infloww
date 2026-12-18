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
import { currentCellMap, forgetCellMap, loadCellMap, noteCellLive, onCellMap, onCellsUp, setStreamGrey } from "./cellMap";
import type { CellMap } from "./cellInbox";
import { RelayError } from "./relay";
import { resolveShareToken } from "./shareToken";
import { serverOffset, setRelayOffset } from "./ageClock";
import { lagInit, lagReduce, recvNow, setArrival } from "./streamExcess";
import { registerIdentityReset } from "./identityReset";
import { confirmedActor, isSseIdentityUnconfirmed, onPerfIdentity, perfPrincipal, sseImpersonator, ssePrincipal } from "./perfIdentity";
import { canShareSse, filterSseEvents, SseSharePeer } from "./sseShare";
import { scheduleFrameTask } from "./frameNotify";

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
  heardIds(): ReadonlySet<string>;
  streamState(s: Stream, link: Link): void;
  socketErrored(s: Stream): void;
  readonly jitter: number;
}

class Stream {
  state: BusState;
  es: EventSource | null = null;
  private esTypes = new Set<string>();
  private staleCheckTimer: ReturnType<typeof setTimeout> | null = null;
  private staleExpectedAt = 0;
  private afterCancels = new Set<() => void>();
  private runDepth = 0;
  private disposed = false;
  private lag = lagInit();
  private sseId = "";
  private share: SseSharePeer | null = null;
  private localScope: Scope | null = null;
  private localIdle = false;
  private idleDropped = false;
  private idleCursor: string | null = null;
  private followerUp = false;
  private deliveredEventId = "";
  private resyncOnNextOpen = false;
  private resyncPeersOnNextOpen = false;
  shareKey: string | null;

  constructor(
    private host: Host,
    readonly cell: string | undefined,
    private clock: boolean,
    shareKey: string | null = null,
    cursor?: { id: string; at: number },
    resyncOnOpen = false,
  ) {
    this.shareKey = shareKey;
    this.deliveredEventId = cursor?.id ?? "";
    this.resyncOnNextOpen = resyncOnOpen;
    this.state = { ...initialBusState, jitter: host.jitter, ...(cursor && { lastEventId: cursor.id, lastIdAt: cursor.at }) };
    this.attachShare(shareKey);
  }

  deliveredCursor(): { id: string; at: number } | undefined {
    const id = this.state.flush === null ? (this.deliveredEventId || this.state.lastEventId) : this.deliveredEventId;
    return id ? { id, at: this.state.lastIdAt || Date.now() } : undefined;
  }

  hadUnflushedGap(): boolean {
    return this.state.flush !== null && !this.deliveredEventId;
  }

  private discardBufferedFlush(): void {
    if (this.state.flush === null) return;
    if (!this.deliveredEventId) this.resyncOnNextOpen = true;
    this.state = {
      ...this.state,
      flush: null,
      lastEventId: this.deliveredEventId,
      lastIdAt: this.deliveredEventId ? this.state.lastIdAt : 0,
    };
  }

  private reopenDirect() {
    if (this.disposed || !this.localScope) return;
    const now = Date.now();
    this.discardBufferedFlush();
    const safeId = this.deliveredEventId;
    this.state = {
      ...this.state,
      paused: false,
      scope: null,
      restart: null,
      retry: null,
      lastEventId: safeId,
      lastIdAt: safeId ? (this.state.lastIdAt || now) : 0,
    };
    this.run(decide(this.state, { type: "SetScope", scope: this.localScope, now }));
    if (this.localIdle && !this.state.idle) {
      this.idleCursor = this.deliveredEventId || this.state.lastEventId || null;
      this.run(decide(this.state, { type: "Idle" }));
    }
  }

  private attachShare(channelKey: string | null): SseSharePeer | null {
    if (!canShareSse(channelKey)) return null;
    const peer = new SseSharePeer(channelKey!, {
      onLead: (scope, allIdle, remoteCursor, takeover) => {
        if (this.disposed) return;
        this.discardBufferedFlush();
        const nextCursor = remoteCursor || this.deliveredEventId;
        const now = Date.now();
        const wasUp = this.followerUp;
        this.followerUp = false;
        this.state = {
          ...this.state,
          paused: false,
          scope: null,
          restart: null,
          retry: null,
          reported: wasUp ? "up" : this.state.reported,
          lastEventId: nextCursor,
          lastIdAt: nextCursor ? now : 0,
        };
        if (nextCursor) this.deliveredEventId = nextCursor;
        if (takeover) {
          this.resyncOnNextOpen = true;
          this.resyncPeersOnNextOpen = !nextCursor;
        }
        if (scope) {
          this.run(decide(this.state, { type: "SetScope", scope, now }));
          if (allIdle && !this.state.idle) {
            this.idleCursor = this.deliveredEventId || null;
            this.run(decide(this.state, { type: "Idle" }));
          }
        }
      },
      onDemote: () => {
        if (this.disposed) return;
        this.resyncOnNextOpen = false;
        this.resyncPeersOnNextOpen = false;
        for (const cancel of this.afterCancels) cancel();
        this.afterCancels.clear();
        this.discardBufferedFlush();
        this.run(decide(this.state, { type: "Pause" }));
        this.clearStaleTimer();
        this.followerUp = false;
      },
      onFallback: () => {
        if (this.disposed) return;
        this.share = null;
        this.shareKey = null;
        this.reopenDirect();
      },
      onDemandChange: (scope, allIdle) => {
        if (this.disposed || !this.share?.isLeader()) return;
        if (scope && this.state.scope !== scope) {
          this.run(decide(this.state, { type: "SetScope", scope, now: Date.now() }));
        }
        if (allIdle && !this.state.idle) {
          this.idleCursor = this.deliveredEventId || this.state.lastEventId || null;
          this.run(decide(this.state, { type: "Idle" }));
        } else if (!allIdle && this.state.idle) {
          const from = this.idleCursor;
          this.idleCursor = null;
          this.run(decide(this.state, { type: "Active", from, now: Date.now(), skip: this.host.heardIds() }));
        }
      },
      onPeerType: (eventType) => {
        if (!this.disposed && this.es && !NOT_NATIVE.has(eventType)) this.attachNativeListener(this.es, eventType);
      },
      onRemoteEvents: (events, lastEventId) => {
        if (this.disposed) return;
        if (this.share && resolveShareToken()) {
          this.recreateShare(null);
          return;
        }
        if (lastEventId) {
          const now = Date.now();
          this.deliveredEventId = lastEventId;
          this.state = { ...this.state, lastEventId, lastIdAt: now, lastEventAt: now };
        }
        const localized = this.cell === undefined
          ? events
          : events.map((q) => (q[0] === "resync" ? [q[0], { ...q[1], cell: this.cell, accounts: [...this.host.accountsOf(this.cell!)] }] as Queued : q));
        this.deliverLocal(localized);
      },
      onRemoteState: (connected, lastEventId) => {
        if (this.disposed) return;
        if (this.share && resolveShareToken()) {
          this.recreateShare(null);
          return;
        }
        if (lastEventId) {
          this.deliveredEventId = lastEventId;
          this.state = { ...this.state, lastEventId, lastIdAt: Date.now() };
        }
        if (connected !== this.followerUp) {
          this.followerUp = connected;
          this.host.streamState(this, connected ? "up" : "down");
        }
      },
      onRemoteResync: () => {
        if (this.disposed) return;
        const ev: Queued = this.cell === undefined ? ["resync", {}] : this.namedResync(["resync", {}], this.cell);
        this.deliverLocal([ev]);
      },
      onRemoteCursor: (lastEventId) => {
        if (this.disposed || !lastEventId) return;
        const now = Date.now();
        this.deliveredEventId = lastEventId;
        this.state = { ...this.state, lastEventId, lastIdAt: now, lastEventAt: now };
      },
      onRemoteClock: (offsetMs) => {
        if (!this.disposed && this.clock) setRelayOffset(offsetMs);
      },
      readConnected: () => isConnected(this.state, this.ready(), Date.now()),
      readLastEventId: () => this.deliveredEventId,
    });
    this.share = peer;
    if (!peer.start()) return null;
    return this.share;
  }

  recreateShare(shareKey: string | null) {
    if (this.disposed) return;
    this.shareKey = shareKey;
    this.share?.dispose();
    this.share = null;
    this.resyncPeersOnNextOpen = false;
    for (const cancel of this.afterCancels) cancel();
    this.afterCancels.clear();
    const hadGap = this.hadUnflushedGap();
    this.discardBufferedFlush();
    if (!hadGap) this.resyncOnNextOpen = false;
    if (this.es || this.state.scope) {
      this.run(decide(this.state, { type: "Pause" }));
      this.clearStaleTimer();
    }
    this.followerUp = false;
    const share = this.attachShare(shareKey);
    if (share) {
      if (this.localScope) share.updateLocal(this.localScope, this.localIdle, [...this.host.byType.keys()]);
    } else {
      this.reopenDirect();
    }
  }

  connected(): boolean {
    if (this.share && !this.share.isLeader()) return this.followerUp;
    return isConnected(this.state, this.ready(), Date.now());
  }

  send(ev: BusInput) {
    if (this.disposed) return;
    if (ev.type === "SetScope") this.localScope = ev.scope;
    else if (ev.type === "Idle") this.localIdle = true;
    else if (ev.type === "Active") this.localIdle = false;

    if (this.share) {
      if (ev.type === "SetScope") {
        this.share.updateLocal(this.localScope, this.localIdle, [...this.host.byType.keys()]);
        if (!this.share.isLeader()) return;
        const effective = this.share.effectiveScope() ?? ev.scope;
        this.run(decide(this.state, { ...ev, scope: effective }));
        return;
      }
      if (ev.type === "Idle") {
        this.share.updateLocal(this.localScope, this.localIdle, [...this.host.byType.keys()]);
        if (!this.share.isLeader() || !this.share.effectiveIdle()) return;
        this.idleCursor = this.deliveredEventId || this.state.lastEventId || null;
      } else if (ev.type === "Active") {
        const missed = this.idleDropped;
        this.idleDropped = false;
        if (this.share.isLeader() && this.state.idle) {
          const from = ev.from ?? this.idleCursor;
          this.idleCursor = null;
          this.run(decide(this.state, { ...ev, from }));
          this.share.updateLocal(this.localScope, this.localIdle, [...this.host.byType.keys()]);
          return;
        }
        this.share.updateLocal(this.localScope, this.localIdle, [...this.host.byType.keys()]);
        if (!this.share.isLeader() || !this.state.idle) {
          if (missed) this.host.runBatch(() => this.host.emit("resync", {}));
          return;
        }
      } else if (ev.type === "Woke" && !this.share.isLeader()) {
        this.share.poke();
        return;
      }
    }
    this.run(decide(this.state, ev));
  }

  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    this.state = { ...this.state, flush: null };
    this.clearStaleTimer();
    for (const cancel of this.afterCancels) cancel();
    this.afterCancels.clear();
    this.es?.close();
    this.es = null;
    this.esTypes.clear();
    this.share?.dispose();
    this.share = null;
  }

  kick() {
    if (this.state.retry !== null) this.send({ type: "RetryFired", token: this.state.retry });
  }

  attach(type: string) {
    if (this.share && !this.share.isLeader()) {
      if (!NOT_NATIVE.has(type)) this.share.broadcastSub(type);
      return;
    }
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
      case "Open": {
        const token = resolveShareToken();
        if (token && this.share) {
          this.share.dispose();
          this.share = null;
          this.shareKey = null;
        }
        this.lag = lagReduce(this.lag, { type: "open" }).state;
        this.open(eventsUrl(fx.scope, token, fx.lastEventId, this.cell), fx.gen);
        return;
      }
      case "Close":
        if (fx.cause) sseLost(this);
        this.es?.close();
        this.es = null;
        this.esTypes.clear();
        return;
      case "After": {
        let cancelFrame: (() => void) | null = null;
        const cancel = () => {
          clearTimeout(timer);
          cancelFrame?.();
          cancelFrame = null;
          this.afterCancels.delete(cancel);
        };
        const fire = () => {
          cancel();
          this.send(fx.fire);
        };
        const timer = setTimeout(fire, fx.ms);
        this.afterCancels.add(cancel);
        if (fx.frame && typeof requestAnimationFrame === "function" && (typeof document === "undefined" || document.visibilityState !== "hidden")) {
          cancelFrame = scheduleFrameTask(fire);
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
        this.share?.broadcastState(fx.link === "up", this.deliveredEventId);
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
    if (typeof EventSource === "undefined") return;
    const es = new EventSource(url);
    watchSse(this, es);
    this.es = es;
    this.esTypes.clear();
    this.sseId = "";
    if (this.state.quietSince === 0) this.state = { ...this.state, quietSince: Date.now() };

    es.onopen = () => {
      if (this.es !== es) return;
      const hadReducerResync = this.state.resyncOnOpen && !this.state.idle;
      this.send({ type: "Opened", now: Date.now(), ready: this.ready() });
      const resyncPeers = this.resyncPeersOnNextOpen;
      this.resyncPeersOnNextOpen = false;
      if (this.resyncOnNextOpen) {
        this.resyncOnNextOpen = false;
        if (!hadReducerResync) {
          const ev: Queued = this.cell === undefined ? ["resync", {}] : this.namedResync(["resync", {}], this.cell);
          this.deliverLocal([ev]);
        }
      }
      if (resyncPeers) {
        this.share?.broadcastState(this.connected(), this.deliveredEventId, true);
      } else if (this.connected()) {
        this.share?.broadcastState(true, this.deliveredEventId);
      }
    };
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
    if (this.share) {
      for (const type of this.share.peerTypes()) {
        if (NOT_NATIVE.has(type)) continue;
        this.attachNativeListener(es, type);
      }
    }
  }

  private attachNativeListener(es: EventSource, type: string) {
    if (this.esTypes.has(type)) return;
    this.esTypes.add(type);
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
    if (ping && this.share?.isLeader() && this.state.flush === null) {
      if (this.state.lastEventId) this.deliveredEventId = this.state.lastEventId;
      this.share.broadcastCursor(this.deliveredEventId);
    }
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
      const off = serverOffset(p.ts * 1000, Date.now());
      setRelayOffset(off);
      this.share?.broadcastClock(off);
    }
    if (!this.host.byType.has("ping") && !this.share?.hasPeerType("ping")) return [];
    const fresh = p.fresh;
    return fresh && typeof fresh === "object" && !Array.isArray(fresh) ? [["ping", p]] : [];
  }

  private namedResync([type, e]: Queued, cell: string): Queued {
    return type === "resync" && e.cell === undefined ? [type, { ...e, cell, accounts: [...this.host.accountsOf(cell)] }] : [type, e];
  }

  private applyAll(events: Queued[]) {
    if (!events.length) return;
    if (this.share && resolveShareToken()) {
      this.recreateShare(null);
      return;
    }
    const safeCursor = this.state.flush === null ? this.state.lastEventId : this.deliveredEventId;
    if (this.state.flush === null && this.state.lastEventId) {
      this.deliveredEventId = this.state.lastEventId;
    }
    this.share?.broadcastEvents(events, safeCursor);
    if (this.share) {
      this.deliverLocal(events);
      return;
    }
    this.host.runBatch(() => {
      for (const [t, e] of events) this.host.emit(t, e);
    });
  }

  private deliverLocal(events: Queued[]) {
    const filtered = filterSseEvents(events, this.localScope, this.localIdle);
    if (this.localIdle && filtered.length < filterSseEvents(events, this.localScope, false).length) {
      this.idleDropped = true;
    }
    if (!filtered.length) return;
    this.host.runBatch(() => {
      for (const [t, e] of filtered) this.host.emit(t, e);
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
      if (typeof m?.type !== "string" || (!this.host.byType.has(m.type) && !this.share?.hasPeerType(m.type))) continue;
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
  private pendingResyncCells = new Set<string>();
  private scope: Scope | null = null;
  private idling = false;
  private idleFrom = new Map<string, string | null>();
  private heard = new Set<string>();
  private cells: CellBusState = INITIAL_CELL_BUS;
  private legacyUp = false;
  private legacyPrincipal: string | null = null;
  private map: CellMap | null = null;
  private watching: (() => void)[] | null = null;
  private wakeOff: (() => void) | null = null;
  private mapRetry: ReturnType<typeof setTimeout> | null = null;
  private unconfirmedSince: number | null = null;
  private unconfirmedTimer: ReturnType<typeof setTimeout> | null = null;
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

  private shareKeyFor(cell: string | undefined, m?: CellMap | null): string | null {
    if (resolveShareToken()) return null;
    if (cell !== undefined) {
      const actor = confirmedActor();
      const map = m ?? this.map ?? currentCellMap();
      if (!actor || !map || actor !== map.actor) return null;
      const imp = sseImpersonator();
      return imp ? `${map.actor}:${map.grant_gen}:${cell}:imp:${imp}` : `${map.actor}:${map.grant_gen}:${cell}`;
    }
    const p = ssePrincipal();
    return p ? `${p}:legacy` : null;
  }

  private onBfcRestore() {
    for (const s of this.streams.values()) {
      s.recreateShare(this.shareKeyFor(s.cell));
    }
  }

  private clearUnconfirmedDefer() {
    if (this.unconfirmedTimer) clearTimeout(this.unconfirmedTimer);
    this.unconfirmedTimer = null;
    this.unconfirmedSince = null;
  }

  private deferUnconfirmed(): boolean {
    const want = this.streams.size === 0 && isSseIdentityUnconfirmed() && !resolveShareToken() && canShareSse("probe");
    if (!want) {
      this.clearUnconfirmedDefer();
      return false;
    }
    const now = Date.now();
    if (this.unconfirmedSince === null) {
      this.unconfirmedSince = now;
      this.unconfirmedTimer = setTimeout(() => {
        this.unconfirmedTimer = null;
        this.unconfirmedSince = -Infinity;
        this.syncShare();
      }, UNCONFIRMED_DEFER_MS);
      return true;
    }
    if (now - this.unconfirmedSince >= UNCONFIRMED_DEFER_MS) {
      if (this.unconfirmedTimer) clearTimeout(this.unconfirmedTimer);
      this.unconfirmedTimer = null;
      return false;
    }
    return true;
  }

  private syncShare() {
    if (this.deferUnconfirmed()) return;
    if (cellMode()) {
      if (this.streams.size === 0 && this.scope && !this.map && (perfPrincipal() || resolveShareToken())) {
        this.replan();
        return;
      }
      for (const s of this.streams.values()) {
        const nextKey = this.shareKeyFor(s.cell);
        if (s.shareKey !== nextKey) s.recreateShare(nextKey);
      }
      return;
    }
    const nextKey = this.shareKeyFor(undefined);
    const curPrincipal = perfPrincipal();
    const samePrincipal = curPrincipal !== null && curPrincipal === this.legacyPrincipal;
    const cur = this.streams.get("");
    let carryCursor: { id: string; at: number } | undefined;
    if (cur) {
      if (cur.shareKey === nextKey) return;
      if (samePrincipal || (cur.shareKey === null && nextKey !== null)) {
        carryCursor = cur.deliveredCursor();
      }
      cur.dispose();
      this.streams.delete("");
      this.cursors.delete("");
      this.idleFrom.delete("");
      if (this.legacyUp) {
        this.legacyUp = false;
        for (const { fn } of this.stateListeners) notify(fn, false);
        for (const fn of this.streamListeners) safe2(fn, { connected: false, accounts: null });
      }
    }
    if (this.scope && (nextKey || curPrincipal || resolveShareToken())) {
      if (carryCursor) this.cursors.set("", carryCursor);
      this.legacy().send({ type: "SetScope", scope: this.scope, now: Date.now() });
    }
  }

  resetIdentity() {
    this.clearUnconfirmedDefer();
    this.cursors.clear();
    this.pendingResyncCells.clear();
    this.idleFrom.clear();
    this.heard.clear();
    this.legacyPrincipal = null;
    this.map = null;
    this.resetMapLoad();
    forgetCellMap();
    for (const s of this.streams.values()) s.dispose();
    this.streams.clear();
    if (this.legacyUp) {
      this.legacyUp = false;
      for (const { fn } of this.stateListeners) notify(fn, false);
      for (const fn of this.streamListeners) safe2(fn, { connected: false, accounts: null });
    }
    if (this.cells !== INITIAL_CELL_BUS) {
      const prev = this.cells;
      this.cells = INITIAL_CELL_BUS;
      this.publish(prev);
    }
  }

  private ensureWake() {
    if (this.wakeOff || typeof window === "undefined") return;
    const wake = (shown: boolean) => {
      if (cellMode()) this.wakeMap(shown);
      for (const s of this.streams.values()) s.send({ type: "Woke", now: Date.now() });
    };
    const woke = () => wake(false);
    const shown = () => { if (document.visibilityState === "visible") wake(true); };
    const onPageShow = (e: PageTransitionEvent) => { if (e.persisted) this.onBfcRestore(); };
    const onStorage = (e: StorageEvent) => {
      if (e.key === null || e.key === "chatterly:share_token") queueMicrotask(() => this.syncShare());
    };
    const offIdentity = onPerfIdentity(() => this.syncShare());
    window.addEventListener("online", woke);
    window.addEventListener("pageshow", onPageShow);
    window.addEventListener("storage", onStorage);
    document.addEventListener("visibilitychange", shown);
    this.wakeOff = () => {
      window.removeEventListener("online", woke);
      window.removeEventListener("pageshow", onPageShow);
      window.removeEventListener("storage", onStorage);
      document.removeEventListener("visibilitychange", shown);
      offIdentity();
    };
  }

  setScope(scope: Scope) {
    this.scope = scope;
    this.ensureWake();
    if (!cellMode()) {
      if (this.deferUnconfirmed()) return;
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
    if (this.deferUnconfirmed()) return;
    this.replan();
  }

  unwatch() {
    this.clearUnconfirmedDefer();
    for (const stop of this.watching ?? []) stop();
    this.watching = null;
    this.wakeOff?.();
    this.wakeOff = null;
    for (const s of this.streams.values()) s.dispose();
    this.streams.clear();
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

  heardIds(): ReadonlySet<string> {
    return new Set(this.heard);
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
      const cursor = this.cursors.get("");
      this.cursors.delete("");
      this.legacyPrincipal = perfPrincipal();
      s = new Stream(this, undefined, true, this.shareKeyFor(undefined), cursor);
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
    if (!this.scope || this.deferUnconfirmed()) return;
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
    if (!sameGrant) {
      this.cursors.clear();
      this.pendingResyncCells.clear();
      this.idleFrom.clear();
      for (const s of this.streams.values()) s.dispose();
      this.streams.clear();
    }
    this.map = m;
    const prev = this.cells;
    this.cells = cellBusReducer(sameGrant ? prev : INITIAL_CELL_BUS, { type: "Plan", map: m, scope: this.scope, proto: pageProto() });
    const diff = streamDiff(sameGrant ? prev.planned : [], this.cells.planned);
    for (const cell of diff.close) {
      const stream = this.streams.get(cell);
      const saved = sameGrant ? stream?.deliveredCursor() : undefined;
      if (saved) this.cursors.set(cell, saved);
      else if (sameGrant && stream?.hadUnflushedGap()) this.pendingResyncCells.add(cell);
      stream?.dispose();
      this.streams.delete(cell);
    }
    for (const p of diff.rescope) this.streams.get(p.cell)?.send({ type: "SetScope", scope: p.scope, now: Date.now() });
    for (const p of diff.open) {
      const needResync = this.pendingResyncCells.delete(p.cell);
      const s = new Stream(this, p.cell, p.cell === m.control, this.shareKeyFor(p.cell, m), this.cursors.get(p.cell), needResync);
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
const UNCONFIRMED_DEFER_MS = 1_500;
const NOT_NATIVE = new Set(["*", "__error", "ping", "mass_queue_seed"]);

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
registerIdentityReset(() => eventBus.resetIdentity());
