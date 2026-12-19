import { type EventEnvelope, type Queued, type Scope, idleMoney } from "./eventBusReducer";
import { resolveShareToken } from "./shareToken";

export const LEADER_HEARTBEAT_MS = 10_000;
export const FOLLOWER_TIMEOUT_MS = 25_000;
export const HIDDEN_STEAL_DELAY_MS = 15_000;
export const PROBE_TIMEOUT_MS = 1_000;

export function sseShareSupported(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof BroadcastChannel === "function" &&
    typeof navigator !== "undefined" &&
    typeof navigator.locks?.request === "function" &&
    !resolveShareToken()
  );
}

export function canShareSse(channelKey?: string | null): boolean {
  return !!channelKey && sseShareSupported();
}

export function unionSseScopes(scopes: readonly Scope[]): Scope {
  let picked: Scope | null = null;
  for (const s of scopes) {
    if (s === "all") return "all";
    if (picked === null) picked = s;
    else if (picked !== s) return "all";
  }
  return picked ?? "all";
}

export const ANY_SCOPE_TYPES: ReadonlySet<string> = new Set([
  "creator_warmed", "creator_refreshed", "chat_read_changed", "chat_restrict_changed",
  "chat_responded", "transaction_recorded", "purchase_notified", "toasts", "chat_bumped",
  "notif_counts_changed", "chat_queue_update", "chat_queue_finish",
]);
export const MONEY_TOAST_TYPES: ReadonlySet<string> = new Set([
  "tip", "tips", "purchase", "purchases", "paided_message", "paided_post",
]);
const SUB_TOAST_TYPES: ReadonlySet<string> = new Set([
  "subscribed", "subscriber", "subscription",
]);
const NEW_SUB_TYPES: ReadonlySet<string> = new Set([
  "new_subscriber", "new_subscriber_trial",
]);

function isAnyScopeToast(t: unknown): boolean {
  if (!t || typeof t !== "object") return false;
  const obj = t as { type?: unknown; subType?: unknown };
  const kind = String(obj.type ?? "").toLowerCase();
  if (MONEY_TOAST_TYPES.has(kind)) return true;
  return SUB_TOAST_TYPES.has(kind) && typeof obj.subType === "string" && NEW_SUB_TYPES.has(obj.subType);
}

function isAnyScopeEvent(type: string, e: EventEnvelope): boolean {
  if (!ANY_SCOPE_TYPES.has(type)) return false;
  if (type !== "toasts") return true;
  return Array.isArray(e.toasts) && e.toasts.some(isAnyScopeToast);
}

function projectForScope(scope: Scope | null, q: Queued): Queued {
  if (scope === "badges" && q[0] === "chat_responded") {
    const body = q[1].chat_responded;
    if (body && typeof body === "object" && "message" in (body as Record<string, unknown>)) {
      const { message: _drop, ...rest } = body as Record<string, unknown>;
      return [q[0], { ...q[1], chat_responded: rest }];
    }
  }
  return q;
}

export function matchesSseScope(scope: Scope | null, type: string, e: EventEnvelope): boolean {
  if (!scope || scope === "all") return true;
  if (type === "resync" || type === "ping" || type === "__error") return true;
  if (scope === "money") return idleMoney([type, e]) !== null;
  if (e.__agency != null || e.__relay_notice != null || e.__account_id == null) return true;
  if (scope === "badges") return isAnyScopeEvent(type, e);
  if (scope.startsWith("model:")) {
    if (String(e.__account_id) === scope.slice("model:".length)) return true;
    return isAnyScopeEvent(type, e);
  }
  return true;
}

export function filterSseEvents(events: readonly Queued[], scope: Scope | null, idle: boolean): Queued[] {
  const out: Queued[] = [];
  for (const q of events) {
    if (idle) {
      const m = idleMoney(q);
      if (m) out.push(m);
      continue;
    }
    if (!matchesSseScope(scope, q[0], q[1])) continue;
    out.push(projectForScope(scope, q));
  }
  return out;
}

function docVisible(): boolean {
  return typeof document === "undefined" || document.visibilityState !== "hidden";
}

interface PeerInfo {
  scope: Scope | null;
  idle: boolean;
  types: string[];
}

type ShareMsg =
  | { type: "claim"; from: string; term: number; visible: boolean; lastEventId: string }
  | { type: "hello"; id: string; scope: Scope | null; idle: boolean; types: string[]; lastEventId: string }
  | { type: "peer"; id: string; scope: Scope | null; idle: boolean }
  | { type: "sub"; id: string; eventType: string }
  | { type: "bye"; id: string }
  | { type: "hb"; from: string; term: number; visible: boolean; lastEventId: string; replyTo?: string }
  | { type: "probe"; from: string; nonce: string }
  | { type: "cursor"; from: string; term: number; lastEventId: string }
  | { type: "events"; from: string; term: number; events: Queued[]; lastEventId: string }
  | { type: "state"; from: string; term: number; connected: boolean; visible: boolean; lastEventId: string; resync?: boolean; to?: string }
  | { type: "clock"; from: string; term: number; offsetMs: number };

const PEERS_MAX = 32;
const TYPES_MAX = 64;

export interface SseShareCallbacks {
  onLead: (scope: Scope | null, allIdle: boolean, cursor: string, takeover: boolean) => void;
  onDemote: () => void;
  onFallback?: () => void;
  onDemandChange: (scope: Scope | null, allIdle: boolean) => void;
  onPeerType: (eventType: string) => void;
  onRemoteEvents: (events: Queued[], lastEventId: string) => void;
  onRemoteState: (connected: boolean, lastEventId: string) => void;
  onRemoteResync?: () => void;
  onRemoteCursor: (lastEventId: string) => void;
  onRemoteClock: (offsetMs: number) => void;
  readConnected: () => boolean;
  readLastEventId: () => string;
}

let peerSeq = 0;

export class SseSharePeer {
  readonly id = `${Date.now().toString(36)}-${++peerSeq}-${Math.random().toString(36).slice(2, 6)}`;
  readonly channelKey: string;
  private readonly lockName: string;
  private ch: BroadcastChannel | null = null;
  private leader = false;
  private disposed = false;
  private lockEpoch = 0;
  private term = 0;
  private leaderId: string | null = null;
  private leaderTerm = 0;
  private releaseLock: (() => void) | null = null;
  private waitAbort: AbortController | null = null;
  private localScope: Scope | null = null;
  private localIdle = false;
  private localTypes: string[] = [];
  private remoteCursor = "";
  private sawRemoteLeader = false;
  private leaderVisible = true;
  private lastLeaderSeenAt = Date.now();
  private hbTimer: ReturnType<typeof setTimeout> | null = null;
  private watchdogTimer: ReturnType<typeof setTimeout> | null = null;
  private stealTimer: ReturnType<typeof setTimeout> | null = null;
  private probeTimer: ReturnType<typeof setTimeout> | null = null;
  private probeSeq = 0;
  private pendingProbe: string | null = null;
  private peers = new Map<string, PeerInfo>();
  private extraTypes = new Set<string>();
  private listenersOff: (() => void) | null = null;

  constructor(channelKey: string, private cb: SseShareCallbacks) {
    this.channelKey = channelKey;
    this.lockName = `chatterly-sse-leader-v2:${channelKey}`;
    try {
      const ch = new BroadcastChannel(`chatterly-sse-v2:${channelKey}`);
      ch.onmessage = (ev: MessageEvent) => this.onMessage(ev.data as ShareMsg);
      this.ch = ch;
    } catch {
      this.ch = null;
    }
    if (typeof window !== "undefined") {
      const onHide = () => {
        if (this.leader) this.cb.onDemote();
        this.dispose();
      };
      const onVis = () => this.onVisibilityChange();
      window.addEventListener("pagehide", onHide);
      if (typeof document !== "undefined") document.addEventListener("visibilitychange", onVis);
      this.listenersOff = () => {
        window.removeEventListener("pagehide", onHide);
        if (typeof document !== "undefined") document.removeEventListener("visibilitychange", onVis);
        this.listenersOff = null;
      };
    }
  }

  start(): boolean {
    if (this.disposed || !this.ch) {
      this.dispose();
      this.cb.onFallback?.();
      return false;
    }
    this.acquireLock(false);
    if (this.disposed) return false;
    this.armFollowerWatchdog();
    return true;
  }

  isLeader(): boolean {
    return this.leader;
  }

  hasPeerType(eventType: string): boolean {
    return this.extraTypes.has(eventType);
  }

  peerTypes(): Iterable<string> {
    return this.extraTypes;
  }

  effectiveScope(): Scope | null {
    const scopes: Scope[] = [];
    if (this.localScope) scopes.push(this.localScope);
    for (const p of this.peers.values()) if (p.scope) scopes.push(p.scope);
    return scopes.length ? unionSseScopes(scopes) : null;
  }

  effectiveIdle(): boolean {
    if (!this.localIdle) return false;
    for (const p of this.peers.values()) if (!p.idle) return false;
    return true;
  }

  updateLocal(scope: Scope | null, idle: boolean, types: string[]): void {
    this.localScope = scope;
    this.localIdle = idle;
    this.localTypes = types;
    if (this.leader) {
      this.cb.onDemandChange(this.effectiveScope(), this.effectiveIdle());
      return;
    }
    this.post({ type: "hello", id: this.id, scope, idle, types, lastEventId: this.cb.readLastEventId() });
    if (!this.sawRemoteLeader && docVisible()) {
      void Promise.resolve().then(() => Promise.resolve()).then(() => {
        if (!this.disposed && !this.leader && !this.sawRemoteLeader && docVisible()) {
          this.probeLeader();
        }
      });
    }
  }

  poke(): void {
    if (this.leader) return;
    if (this.sawRemoteLeader) {
      this.probeLeader();
      return;
    }
    this.post({ type: "hello", id: this.id, scope: this.localScope, idle: this.localIdle, types: this.localTypes, lastEventId: this.cb.readLastEventId() });
    if (docVisible()) this.probeLeader();
  }

  broadcastSub(eventType: string): void {
    if (eventType && !this.localTypes.includes(eventType)) {
      this.localTypes = [...this.localTypes, eventType];
    }
    if (!this.leader) this.post({ type: "sub", id: this.id, eventType });
  }

  broadcastEvents(events: Queued[], lastEventId: string): void {
    if (!this.leader || !events.length || this.peers.size === 0) return;
    this.post({ type: "events", from: this.id, term: this.term, events, lastEventId });
  }

  broadcastState(connected: boolean, lastEventId: string, resync = false): void {
    if (!this.leader) return;
    this.post({
      type: "state",
      from: this.id,
      term: this.term,
      connected,
      visible: docVisible(),
      lastEventId,
      ...(resync ? { resync: true } : {}),
    });
  }

  broadcastCursor(lastEventId: string): void {
    if (!this.leader || this.peers.size === 0) return;
    this.post({ type: "cursor", from: this.id, term: this.term, lastEventId });
  }

  broadcastClock(offsetMs: number): void {
    if (!this.leader || this.peers.size === 0) return;
    this.post({ type: "clock", from: this.id, term: this.term, offsetMs });
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.lockEpoch += 1;
    this.clearHeartbeat();
    this.clearFollowerWatchdog();
    this.clearStealTimer();
    this.clearProbeTimer();
    this.waitAbort?.abort();
    this.waitAbort = null;
    this.post({ type: "bye", id: this.id });
    this.listenersOff?.();
    try { this.ch?.close(); } catch { }
    this.ch = null;
    this.peers.clear();
    this.extraTypes.clear();
    this.leader = false;
    const rel = this.releaseLock;
    this.releaseLock = null;
    rel?.();
  }

  private acquireLock(steal: boolean): void {
    if (this.disposed) return;
    const epoch = ++this.lockEpoch;
    this.waitAbort?.abort();
    this.waitAbort = null;

    const onGrant = async () => {
      if (this.disposed || epoch !== this.lockEpoch) return;
      this.waitAbort = null;
      this.clearStealTimer();
      this.clearProbeTimer();
      this.clearFollowerWatchdog();
      this.leader = true;
      this.term = Math.max(this.term + 1, this.leaderTerm + 1, Date.now());
      this.leaderTerm = this.term;
      this.leaderId = this.id;
      const takeover = this.sawRemoteLeader;
      this.cb.onLead(this.effectiveScope(), this.effectiveIdle(), this.remoteCursor, takeover);
      const cursor = this.cb.readLastEventId();
      const visible = docVisible();
      this.post({ type: "claim", from: this.id, term: this.term, visible, lastEventId: cursor });
      this.post({ type: "state", from: this.id, term: this.term, connected: this.cb.readConnected(), visible, lastEventId: cursor });
      this.syncHeartbeat();
      await new Promise<void>((resolve) => {
        if (this.disposed || epoch !== this.lockEpoch) return resolve();
        this.releaseLock = resolve;
      });
    };

    let req: Promise<unknown>;
    try {
      if (steal) {
        req = navigator.locks.request(this.lockName, { steal: true }, onGrant);
      } else {
        const ac = typeof AbortController === "function" ? new AbortController() : null;
        this.waitAbort = ac;
        req = ac
          ? navigator.locks.request(this.lockName, { signal: ac.signal }, onGrant)
          : navigator.locks.request(this.lockName, onGrant);
      }
    } catch {
      this.dispose();
      this.cb.onFallback?.();
      return;
    }

    void req.catch((err) => {
      if (this.disposed || epoch !== this.lockEpoch) return;
      if (this.leader) {
        this.demoteAndRequeue();
        return;
      }
      const name = (err as { name?: string } | null)?.name;
      if (name === "AbortError") return;
      this.dispose();
      this.cb.onFallback?.();
    });
  }

  private demoteAndRequeue(): void {
    if (this.disposed) return;
    this.leader = false;
    this.leaderId = null;
    this.sawRemoteLeader = true;
    this.leaderVisible = true;
    this.lastLeaderSeenAt = Date.now();
    this.clearHeartbeat();
    this.clearStealTimer();
    this.clearProbeTimer();
    const rel = this.releaseLock;
    this.releaseLock = null;
    rel?.();
    this.cb.onDemote();
    this.post({
      type: "hello",
      id: this.id,
      scope: this.localScope,
      idle: this.localIdle,
      types: this.localTypes,
      lastEventId: this.cb.readLastEventId(),
    });
    this.acquireLock(false);
    this.armFollowerWatchdog();
  }

  private stealLeadership(): void {
    if (this.disposed || this.leader || !docVisible()) return;
    this.clearStealTimer();
    this.clearProbeTimer();
    this.clearFollowerWatchdog();
    this.sawRemoteLeader = true;
    this.acquireLock(true);
  }

  private probeLeader(): void {
    if (this.disposed || this.leader || !docVisible() || this.probeTimer || !this.ch) return;
    const nonce = `${this.id}:${++this.probeSeq}`;
    this.pendingProbe = nonce;
    this.post({ type: "probe", from: this.id, nonce });
    this.probeTimer = setTimeout(() => {
      this.probeTimer = null;
      this.pendingProbe = null;
      if (!this.disposed && !this.leader && docVisible()) {
        this.stealLeadership();
      }
    }, PROBE_TIMEOUT_MS);
  }

  private clearProbeTimer(): void {
    if (this.probeTimer) {
      clearTimeout(this.probeTimer);
      this.probeTimer = null;
    }
    this.pendingProbe = null;
  }

  private scheduleSteal(): void {
    if (this.disposed || this.leader || !docVisible() || this.stealTimer) return;
    this.stealTimer = setTimeout(() => {
      this.stealTimer = null;
      if (!this.disposed && !this.leader && docVisible() && !this.leaderVisible) {
        this.stealLeadership();
      }
    }, HIDDEN_STEAL_DELAY_MS);
  }

  private clearStealTimer(): void {
    if (this.stealTimer) {
      clearTimeout(this.stealTimer);
      this.stealTimer = null;
    }
  }

  private syncHeartbeat(): void {
    if (this.disposed || !this.leader || this.peers.size === 0) {
      this.clearHeartbeat();
      return;
    }
    if (this.hbTimer) return;
    const tick = () => {
      this.hbTimer = null;
      if (this.disposed || !this.leader || this.peers.size === 0) return;
      this.post({ type: "hb", from: this.id, term: this.term, visible: docVisible(), lastEventId: this.cb.readLastEventId() });
      this.hbTimer = setTimeout(tick, LEADER_HEARTBEAT_MS);
    };
    this.hbTimer = setTimeout(tick, LEADER_HEARTBEAT_MS);
  }

  private clearHeartbeat(): void {
    if (this.hbTimer) {
      clearTimeout(this.hbTimer);
      this.hbTimer = null;
    }
  }

  private armFollowerWatchdog(): void {
    this.clearFollowerWatchdog();
    if (this.disposed || this.leader || !docVisible()) return;
    const check = () => {
      this.watchdogTimer = null;
      if (this.disposed || this.leader || !docVisible()) return;
      const elapsed = Date.now() - this.lastLeaderSeenAt;
      if (elapsed >= FOLLOWER_TIMEOUT_MS) {
        this.stealLeadership();
        return;
      }
      this.watchdogTimer = setTimeout(check, Math.max(50, FOLLOWER_TIMEOUT_MS - elapsed));
    };
    const remaining = Math.max(50, FOLLOWER_TIMEOUT_MS - (Date.now() - this.lastLeaderSeenAt));
    this.watchdogTimer = setTimeout(check, remaining);
  }

  private clearFollowerWatchdog(): void {
    if (this.watchdogTimer) {
      clearTimeout(this.watchdogTimer);
      this.watchdogTimer = null;
    }
  }

  private onVisibilityChange(): void {
    if (this.disposed) return;
    if (this.leader) {
      if (this.peers.size > 0) {
        this.post({ type: "hb", from: this.id, term: this.term, visible: docVisible(), lastEventId: this.cb.readLastEventId() });
      }
      return;
    }
    if (docVisible()) {
      this.lastLeaderSeenAt = Date.now();
      this.armFollowerWatchdog();
      if (this.sawRemoteLeader && !this.leaderVisible) this.scheduleSteal();
      this.probeLeader();
    } else {
      this.clearProbeTimer();
      this.clearStealTimer();
      this.clearFollowerWatchdog();
    }
  }

  private post(msg: ShareMsg): void {
    if (!this.ch) return;
    try { this.ch.postMessage(msg); } catch { }
  }

  private noteLeader(visible?: boolean, lastEventId?: string, answeredProbe = false): void {
    if (answeredProbe) this.clearProbeTimer();
    const wasVisible = this.leaderVisible;
    this.sawRemoteLeader = true;
    this.lastLeaderSeenAt = Date.now();
    if (lastEventId) this.remoteCursor = lastEventId;
    if (visible !== undefined) {
      this.leaderVisible = visible;
      if (!visible && docVisible()) {
        this.scheduleSteal();
        if (wasVisible && !answeredProbe) this.probeLeader();
      } else if (visible) {
        this.clearStealTimer();
      }
    }
  }

  private acceptLeaderMsg(from: string, term: number | undefined, isClaim = false): boolean {
    if (from === this.id) return false;
    const t = typeof term === "number" ? term : 0;
    if (t < this.leaderTerm) return false;
    if (t === this.leaderTerm && this.leaderId !== null && this.leaderId !== from) {
      if (!isClaim || from <= this.leaderId) return false;
    }
    if (t > this.leaderTerm || this.leaderId === null || (isClaim && t === this.leaderTerm && from > this.leaderId)) {
      this.leaderTerm = t;
      this.leaderId = from;
      if (t > this.term) this.term = t;
    }
    return true;
  }

  private onMessage(msg: ShareMsg | null): void {
    if (this.disposed || !msg || typeof msg !== "object") return;
    if (msg.type === "probe") {
      if (this.leader && msg.from !== this.id) {
        this.post({
          type: "hb",
          from: this.id,
          term: this.term,
          visible: docVisible(),
          lastEventId: this.cb.readLastEventId(),
          replyTo: msg.nonce,
        });
      }
      return;
    }
    if (msg.type === "claim") {
      if (msg.from === this.id || this.leader) return;
      if (!this.acceptLeaderMsg(msg.from, msg.term, true)) return;
      const prevCursor = this.cb.readLastEventId();
      this.clearProbeTimer();
      this.noteLeader(msg.visible, msg.lastEventId);
      if (msg.lastEventId) this.cb.onRemoteCursor(msg.lastEventId);
      this.post({ type: "hello", id: this.id, scope: this.localScope, idle: this.localIdle, types: this.localTypes, lastEventId: prevCursor });
      return;
    }
    if (msg.type === "hello" || msg.type === "peer") {
      if (msg.id === this.id) return;
      const prev = this.peers.get(msg.id);
      const types = msg.type === "hello" ? msg.types : (prev?.types ?? []);
      this.peers.delete(msg.id);
      this.peers.set(msg.id, { scope: msg.scope, idle: msg.idle, types });
      while (this.peers.size > PEERS_MAX) {
        const oldest = this.peers.keys().next().value;
        if (oldest === undefined) break;
        this.peers.delete(oldest);
      }
      if (msg.type === "hello") {
        for (const t of msg.types) this.addPeerType(t);
        if (this.leader) {
          const cur = this.cb.readLastEventId();
          const behind = Boolean(msg.lastEventId && cur && msg.lastEventId !== cur);
          this.post({
            type: "state",
            from: this.id,
            term: this.term,
            connected: this.cb.readConnected(),
            visible: docVisible(),
            lastEventId: cur,
            ...(behind ? { resync: true, to: msg.id } : {}),
          });
        }
      }
      if (this.leader) {
        this.syncHeartbeat();
        this.cb.onDemandChange(this.effectiveScope(), this.effectiveIdle());
      }
      return;
    }
    if (msg.type === "sub") {
      if (msg.id === this.id) return;
      this.addPeerType(msg.eventType);
      return;
    }
    if (msg.type === "bye") {
      if (msg.id === this.id) return;
      if (this.leaderId === msg.id) this.leaderId = null;
      if (this.peers.delete(msg.id) && this.leader) {
        this.syncHeartbeat();
        this.cb.onDemandChange(this.effectiveScope(), this.effectiveIdle());
      }
      return;
    }
    if (this.leader) return;
    if (!this.acceptLeaderMsg(msg.from, msg.term)) return;
    if (msg.type === "events") {
      this.noteLeader(undefined, msg.lastEventId);
      this.cb.onRemoteEvents(msg.events, msg.lastEventId);
    } else if (msg.type === "state") {
      this.noteLeader(msg.visible, msg.lastEventId);
      this.cb.onRemoteState(msg.connected, msg.lastEventId);
      if (msg.resync && (!msg.to || msg.to === this.id)) this.cb.onRemoteResync?.();
    } else if (msg.type === "hb") {
      const answeredProbe = msg.replyTo !== undefined && msg.replyTo === this.pendingProbe;
      this.noteLeader(msg.visible, msg.lastEventId, answeredProbe);
      if (msg.lastEventId) this.cb.onRemoteCursor(msg.lastEventId);
    } else if (msg.type === "cursor") {
      this.noteLeader(undefined, msg.lastEventId);
      if (msg.lastEventId) this.cb.onRemoteCursor(msg.lastEventId);
    } else if (msg.type === "clock") {
      this.lastLeaderSeenAt = Date.now();
      this.cb.onRemoteClock(msg.offsetMs);
    }
  }

  private addPeerType(eventType: string): void {
    if (!eventType || this.extraTypes.has(eventType)) return;
    if (this.extraTypes.size >= TYPES_MAX) return;
    this.extraTypes.add(eventType);
    if (this.leader) this.cb.onPeerType(eventType);
  }
}
