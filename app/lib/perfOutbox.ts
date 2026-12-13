import { perfKindBulk, perfMeta } from "./perfKinds";
import type { PerfEvent } from "./perfLog";
import { byteLen, eventId, packChunks } from "./perfPack";

export { byteLen, eventId, packChunks };

export const CHUNK_EVENTS = 200;
export const CHUNK_BYTES = 48 * 1024;
const ENVELOPE_BYTES = 1024;
export const MAX_BYTES = 2 * 1024 * 1024;
export const MAX_AGE_MS = 24 * 3600_000;
export const BACKOFF_MIN_MS = 10_000;
export const BACKOFF_MAX_MS = 300_000;
export const RETRY_JITTER_MS = 30_000;
const STORE = "perf-outbox";

export interface ChunkEnv { appVersion?: string; parentTabId?: string | null }
export interface StoredChunk { events: PerfEvent[]; savedAt: number; firstAt?: number; env?: ChunkEnv }
export interface Row { key: string; value: StoredChunk }
export interface Chunk { key: string; events: PerfEvent[]; bytes: number; savedAt: number | null; firstAt: number; env?: ChunkEnv }
export interface SendResult { status: number; body?: unknown; retryAfterMs?: number }

export interface OutboxState {
  docId: string;
  principal: string | null;
  off: boolean;
  nextNo: number;
  pending: readonly PerfEvent[];
  chunks: Readonly<Record<string, Chunk>>;
  bytes: number;
  limit: number;
  backoffMs: number;
  retryAt: number;
  heldUntil: number;
  toDelete: readonly string[];
  drops: { full: number; expired: number; principal: number };
}

export type OutboxAction =
  | { type: "principal"; principal: string | null }
  | { type: "add"; events: readonly PerfEvent[] }
  | { type: "seal"; now: number }
  | { type: "saved"; saved: readonly { key: string; events: readonly PerfEvent[] }[]; now: number }
  | { type: "rows"; rows: readonly Row[]; now: number }
  | { type: "reply"; key: string; status: number; body?: unknown; now: number; rand: number; retryAfterMs?: number }
  | { type: "retryNow"; now: number }
  | { type: "expire"; now: number }
  | { type: "captureOff" }
  | { type: "captureOn" }
  | { type: "deleted"; keys: readonly string[] }
  | { type: "ack"; ids: readonly string[] };

export const eventBytes = (e: PerfEvent) => byteLen(JSON.stringify(e));
export const jitterMs = (rand: number, retryAfterMs = 0) => retryAfterMs + Math.round(rand * RETRY_JITTER_MS);
const sumBytes = (events: readonly PerfEvent[]) => events.reduce((n, e) => n + eventBytes(e), 0);

const ENVELOPE = ["fgMs", "startMs", "trigger", "cell", "accountId"] as const;

export function outboxEvent(e: PerfEvent): PerfEvent {
  const out: PerfEvent = { opId: e.opId, kind: e.kind, phase: e.phase, ts: e.ts };
  if (e.tabId !== undefined) out.tabId = e.tabId;
  for (const k of ENVELOPE) if (e[k] !== undefined) Object.assign(out, { [k]: e[k] });
  const meta = perfMeta(e.kind, e.meta);
  if (meta !== undefined) out.meta = meta;
  return out;
}

export function parseKey(key: string): { principal: string; docId: string; chunkNo: number } | null {
  const parts = key.split(":");
  if (parts.length < 3) return null;
  const chunkNo = Number(parts.pop());
  const docId = parts.pop() as string;
  return Number.isInteger(chunkNo) ? { principal: parts.join(":"), docId, chunkNo } : null;
}

const storedOk = (v: unknown): v is StoredChunk =>
  typeof v === "object" && v !== null && Array.isArray((v as StoredChunk).events) && typeof (v as StoredChunk).savedAt === "number";
const bornAt = (v: StoredChunk) => v.firstAt ?? v.savedAt;

const PROTECTED_KINDS = new Set(["tab.vis", "update.recovery", "leave"]);
const PROTECTED_PHASES = new Set<string>(["done", "error", "painted", "waiting", "leave"]);

function dropTier(e: PerfEvent, newestStats: PerfEvent | undefined): number {
  if (perfKindBulk(e.kind)) return e.kind === "net" || e.kind.startsWith("net.") ? 2 : 0;
  if (e.kind === "capture.stats") return e === newestStats ? 3 : 1;
  if (PROTECTED_KINDS.has(e.kind) || PROTECTED_PHASES.has(e.phase)) return 4;
  return 3;
}

export function trimToBytes(events: readonly PerfEvent[], maxBytes: number): PerfEvent[] {
  const sizes = events.map(eventBytes);
  let total = sizes.reduce((a, b) => a + b, 0);
  if (total <= maxBytes) return [...events];
  let newestStats: PerfEvent | undefined;
  for (const e of events) if (e.kind === "capture.stats" && (!newestStats || e.ts >= newestStats.ts)) newestStats = e;
  const tiers = events.map((e) => dropTier(e, newestStats));
  const order = events.map((_, i) => i).sort((a, b) => tiers[a] - tiers[b] || events[a].ts - events[b].ts || a - b);
  const gone = new Set<number>();
  for (const i of order) {
    if (total <= maxBytes) break;
    gone.add(i);
    total -= sizes[i];
  }
  return events.filter((_, i) => !gone.has(i));
}

export function outboxInit(docId: string): OutboxState {
  return {
    docId, principal: null, off: false, nextNo: 0, pending: [], chunks: {}, bytes: 0,
    limit: CHUNK_EVENTS, backoffMs: 0, retryAt: 0, heldUntil: 0, toDelete: [], drops: { full: 0, expired: 0, principal: 0 },
  };
}

const chunkKey = (s: OutboxState, no: number) => `${s.principal}:${s.docId}:${no}`;
const sizeOf = (pending: readonly PerfEvent[], chunks: Readonly<Record<string, Chunk>>) =>
  sumBytes(pending) + Object.values(chunks).reduce((n, c) => n + c.bytes, 0);

function filterEvents(state: OutboxState, keep: (e: PerfEvent, c: Chunk | null) => boolean): { state: OutboxState; removed: number } {
  const pending = state.pending.filter((e) => keep(e, null));
  let removed = state.pending.length - pending.length;
  const chunks: Record<string, Chunk> = {};
  const toDelete = [...state.toDelete];
  for (const c of Object.values(state.chunks)) {
    const events = c.events.filter((e) => keep(e, c));
    removed += c.events.length - events.length;
    if (events.length === c.events.length) chunks[c.key] = c;
    else if (events.length > 0) chunks[c.key] = { ...c, events, bytes: sumBytes(events), savedAt: null };
    else toDelete.push(c.key);
  }
  if (removed === 0) return { state, removed };
  return { state: { ...state, pending, chunks, toDelete, bytes: sizeOf(pending, chunks) }, removed };
}

function bound(state: OutboxState): OutboxState {
  if (state.bytes <= MAX_BYTES) return state;
  const all = [...state.pending, ...Object.values(state.chunks).flatMap((c) => c.events)];
  const kept = new Set(trimToBytes(all, MAX_BYTES));
  const { state: next, removed } = filterEvents(state, (e) => kept.has(e));
  return { ...next, drops: { ...next.drops, full: next.drops.full + removed } };
}

function seal(
  state: OutboxState, events: readonly PerfEvent[], chunks: Record<string, Chunk>, limit: number, firstAt: number, env?: ChunkEnv,
): number {
  let no = state.nextNo;
  for (const group of packChunks(events, eventBytes, limit, CHUNK_BYTES - ENVELOPE_BYTES)) {
    const key = chunkKey(state, no++);
    chunks[key] = { key, events: group, bytes: sumBytes(group), savedAt: null, firstAt, ...(env ? { env } : {}) };
  }
  return no;
}

function absorbRows(state: OutboxState, rows: readonly Row[], now: number): OutboxState {
  const mine = state.principal;
  const toDelete = new Set(state.toDelete);
  const drops = { ...state.drops };
  const chunks: Record<string, Chunk> = { ...state.chunks };
  for (const { key, value } of rows) {
    if (!storedOk(value)) {
      toDelete.add(key);
      continue;
    }
    const id = parseKey(key);
    if (now - bornAt(value) >= MAX_AGE_MS) {
      toDelete.add(key);
      if (id && id.principal === mine && !chunks[key]) drops.expired += value.events.length;
      continue;
    }
    if (mine === null || !id || toDelete.has(key) || chunks[key]) continue;
    if (id.principal === mine && id.docId !== state.docId) {
      const events = value.events.map(outboxEvent);
      chunks[key] = {
        key, events, bytes: sumBytes(events), savedAt: value.savedAt, firstAt: bornAt(value), ...(value.env ? { env: value.env } : {}),
      };
    }
  }
  return bound({ ...state, chunks, bytes: sizeOf(state.pending, chunks), toDelete: [...toDelete], drops });
}

const acked = (status: number, body: unknown) =>
  status === 200 && typeof body === "object" && body !== null &&
  (body as { ok?: unknown }).ok === true && (body as { v?: unknown }).v === 2;

export function outboxReduce(state: OutboxState, action: OutboxAction): OutboxState {
  switch (action.type) {
    case "principal": {
      const { principal } = action;
      if (principal === state.principal) return state;
      if (state.principal === null) return { ...state, principal };
      const lost = state.pending.length + Object.values(state.chunks).reduce((n, c) => n + c.events.length, 0);
      return {
        ...state, principal, off: false, pending: [], chunks: {}, bytes: 0,
        backoffMs: 0, retryAt: 0, heldUntil: 0,
        drops: { ...state.drops, principal: state.drops.principal + lost },
      };
    }
    case "add": {
      if (state.off || action.events.length === 0) return state;
      const events = action.events.map(outboxEvent);
      return bound({ ...state, pending: [...state.pending, ...events], bytes: state.bytes + sumBytes(events) });
    }
    case "seal": {
      if (state.principal === null || state.pending.length === 0) return state;
      const chunks = { ...state.chunks };
      const nextNo = seal(state, state.pending, chunks, state.limit, action.now);
      return { ...state, chunks, nextNo, pending: [] };
    }
    case "saved": {
      const chunks = { ...state.chunks };
      for (const { key, events } of action.saved) {
        if (chunks[key]?.events === events) chunks[key] = { ...chunks[key], savedAt: action.now };
      }
      return { ...state, chunks };
    }
    case "rows":
      return absorbRows(state, action.rows, action.now);
    case "reply": {
      const c = state.chunks[action.key];
      if (acked(action.status, action.body)) {
        const toDelete = [...state.toDelete, action.key];
        if (!c) return { ...state, toDelete, backoffMs: 0, retryAt: 0, heldUntil: 0 };
        const chunks = { ...state.chunks };
        delete chunks[action.key];
        return { ...state, chunks, bytes: state.bytes - c.bytes, toDelete, backoffMs: 0, retryAt: 0, heldUntil: 0 };
      }
      if (!c) return state;
      if (action.status === 413) {
        const chunks = { ...state.chunks };
        delete chunks[c.key];
        const toDelete = [...state.toDelete, c.key];
        if (c.events.length === 1) {
          return { ...state, chunks, bytes: state.bytes - c.bytes, toDelete, retryAt: 0, drops: { ...state.drops, full: state.drops.full + 1 } };
        }
        const limit = Math.min(state.limit, Math.ceil(c.events.length / 2));
        const nextNo = seal(state, c.events, chunks, limit, c.firstAt, c.env);
        return { ...state, chunks, nextNo, limit, toDelete, retryAt: 0 };
      }
      const backoffMs = state.backoffMs ? Math.min(BACKOFF_MAX_MS, state.backoffMs * 2) : BACKOFF_MIN_MS;
      const wait = Math.round(backoffMs * (0.8 + 0.4 * action.rand));
      const floor = action.retryAfterMs == null ? 0 : jitterMs(action.rand, action.retryAfterMs);
      const heldUntil = action.retryAfterMs == null ? state.heldUntil : action.now + action.retryAfterMs;
      return { ...state, backoffMs, retryAt: action.now + Math.max(wait, floor), heldUntil };
    }
    case "retryNow":
      return { ...state, retryAt: Math.min(state.retryAt, action.now) };
    case "expire": {
      const { now } = action;
      const { state: next, removed } = filterEvents(state, (e, c) => now - e.ts < MAX_AGE_MS && (!c || now - c.firstAt < MAX_AGE_MS));
      return removed ? { ...next, drops: { ...next.drops, expired: next.drops.expired + removed } } : state;
    }
    case "captureOff":
      return {
        ...state, off: true, pending: [], chunks: {}, bytes: 0,
        toDelete: [...new Set([...state.toDelete, ...Object.keys(state.chunks)])],
      };
    case "captureOn":
      return state.off ? { ...state, off: false } : state;
    case "deleted": {
      if (action.keys.length === 0) return state;
      const gone = new Set(action.keys);
      return { ...state, toDelete: state.toDelete.filter((k) => !gone.has(k)) };
    }
    case "ack": {
      const ids = new Set(action.ids);
      return filterEvents(state, (e) => !ids.has(eventId(e))).state;
    }
  }
}

export function nextDue(state: OutboxState, now: number, skip: ReadonlySet<string>): Chunk | null {
  if (state.principal === null || state.off || now < state.retryAt) return null;
  for (const c of Object.values(state.chunks)) if (!skip.has(c.key)) return c;
  return null;
}

export interface OutboxStore {
  list(): Promise<Row[]>;
  get(key: string): Promise<StoredChunk | undefined>;
  apply(puts: readonly Row[], dels: readonly string[]): Promise<void>;
}

export function memoryStore(): OutboxStore {
  const rows = new Map<string, StoredChunk>();
  return {
    list: async () => [...rows].map(([key, value]) => ({ key, value })),
    get: async (key) => rows.get(key),
    apply: async (puts, dels) => {
      for (const k of dels) rows.delete(k);
      for (const r of puts) rows.set(r.key, { ...r.value });
    },
  };
}

export function idbStore(): OutboxStore | null {
  if (typeof indexedDB === "undefined") return null;
  let db: Promise<IDBDatabase> | null = null;
  const open = () => db ??= new Promise<IDBDatabase>((resolve, reject) => {
    const req = indexedDB.open(STORE, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => {
      req.result.onclose = () => { db = null; };
      resolve(req.result);
    };
    req.onerror = () => { db = null; reject(req.error); };
  });
  const tx = async <T>(mode: IDBTransactionMode, op: (s: IDBObjectStore) => () => T) => {
    const d = await open();
    return new Promise<T>((resolve, reject) => {
      const t = d.transaction(STORE, mode);
      const result = op(t.objectStore(STORE));
      if (mode === "readwrite") t.commit?.();
      t.oncomplete = () => resolve(result());
      t.onerror = t.onabort = () => reject(t.error);
    });
  };
  return {
    list: () => tx("readonly", (s) => {
      const keys = s.getAllKeys();
      const values = s.getAll();
      return () => keys.result.map((key, i) => ({ key: String(key), value: values.result[i] as StoredChunk }));
    }),
    get: (key) => tx("readonly", (s) => {
      const req = s.get(key);
      return () => req.result as StoredChunk | undefined;
    }),
    apply: (puts, dels) => tx("readwrite", (s) => {
      for (const k of dels) s.delete(k);
      for (const r of puts) s.put(r.value, r.key);
      return () => undefined;
    }),
  };
}

export interface PerfOutboxDeps {
  docId: string;
  send: (principal: string, events: PerfEvent[], env?: ChunkEnv) => Promise<SendResult>;
  env?: ChunkEnv;
  store?: OutboxStore | null;
  now?: () => number;
  rand?: () => number;
}

export function createPerfOutbox(deps: PerfOutboxDeps) {
  const now = deps.now ?? Date.now;
  const rand = deps.rand ?? Math.random;
  let store = deps.store === undefined ? idbStore() : deps.store;
  let state = outboxInit(deps.docId);
  let retryTimer: ReturnType<typeof setTimeout> | null = null;
  let flushing: Promise<void> | null = null;
  let chain: Promise<unknown> = Promise.resolve();
  let persistedKnown = false;
  let persistedKeys = new Set<string>();

  const unsent = () => state.pending.length > 0 || Object.keys(state.chunks).length > 0;
  const dispatch = (a: OutboxAction) => { state = outboxReduce(state, a); };

  function serial<T>(fn: () => Promise<T>): Promise<T> {
    const p = chain.then(fn, fn);
    chain = p.catch(() => undefined);
    return p;
  }

  async function io<T, F>(op: (s: OutboxStore) => Promise<T>, fallback: F): Promise<T | F> {
    if (!store) return fallback;
    try {
      return await op(store);
    } catch {
      store = null;
      return fallback;
    }
  }

  function syncPersisted(rows: readonly Row[]) {
    persistedKnown = true;
    persistedKeys = new Set(rows.map((r) => r.key));
  }

  async function write(puts: readonly Chunk[], t: number) {
    const dels = state.toDelete;
    const realDels = persistedKnown ? dels.filter((k) => persistedKeys.has(k)) : dels;
    if (store && (puts.length || realDels.length)) {
      const value = (c: Chunk): StoredChunk => {
        const env = c.env ?? deps.env;
        return { events: c.events, savedAt: t, firstAt: c.firstAt, ...(env ? { env } : {}) };
      };
      const ok = await io((s) => s.apply(puts.map((c) => ({ key: c.key, value: value(c) })), realDels).then(() => true), false);
      if (!ok) return;
      for (const k of realDels) persistedKeys.delete(k);
      for (const c of puts) persistedKeys.add(c.key);
      dispatch({ type: "saved", saved: puts.map(({ key, events }) => ({ key, events })), now: t });
    }
    dispatch({ type: "deleted", keys: dels });
  }

  function scan(): Promise<void> {
    return serial(async () => {
      if (!store || state.principal === null || state.off) return;
      const rows = await io((s) => s.list(), null);
      if (!rows) return;
      syncPersisted(rows);
      if (rows.length === 0 && state.toDelete.length === 0) return;
      const before = new Set(Object.keys(state.chunks));
      const t = now();
      dispatch({ type: "rows", rows, now: t });
      if (state.toDelete.length) await write([], t);
      if (Object.keys(state.chunks).some((k) => !before.has(k))) void flush();
    });
  }

  function unload(): Promise<void> {
    if (!store || state.principal === null || state.off) return Promise.resolve();
    const t = now();
    dispatch({ type: "expire", now: t });
    dispatch({ type: "seal", now: t });
    const unsaved = Object.values(state.chunks).filter((c) => c.savedAt === null);
    if (!unsaved.length && !state.toDelete.length) return Promise.resolve();
    return write(unsaved, t);
  }

  function scheduleRetry() {
    if (retryTimer) clearTimeout(retryTimer);
    retryTimer = null;
    const wait = state.retryAt - now();
    if (wait > 0 && unsent()) retryTimer = setTimeout(() => { retryTimer = null; void flush(); }, wait);
  }

  async function sendOne(principal: string, key: string): Promise<boolean> {
    const c = state.principal === principal && !state.off ? state.chunks[key] : undefined;
    if (!c) return true;
    const saved = c.savedAt !== null;
    let r: SendResult;
    try {
      r = await deps.send(principal, c.events, c.env ?? deps.env);
    } catch {
      r = { status: 0 };
    }
    const before = new Set(Object.keys(state.chunks));
    dispatch({ type: "reply", key, status: r.status, body: r.body, now: now(), rand: rand(), retryAfterMs: r.retryAfterMs });
    const split = saved ? Object.values(state.chunks).filter((x) => !before.has(x.key)) : [];
    const hasRealDel = !persistedKnown || state.toDelete.some((k) => persistedKeys.has(k));
    if (split.length || hasRealDel) await serial(() => write(split, now()));
    else if (state.toDelete.length) dispatch({ type: "deleted", keys: state.toDelete });
    return state.retryAt <= now();
  }

  async function sendDue() {
    const t = now();
    dispatch({ type: "expire", now: t });
    dispatch({ type: "seal", now: t });
    const skip = new Set<string>();
    for (;;) {
      const c = nextDue(state, now(), skip);
      if (!c || state.principal === null) break;
      skip.add(c.key);
      if (!(await sendOne(state.principal, c.key))) break;
    }
    if (state.backoffMs > 0) await unload();
    scheduleRetry();
  }

  function flush(): Promise<void> {
    flushing ??= sendDue().finally(() => { flushing = null; });
    return flushing;
  }

  async function setPrincipal(principal: string | null) {
    const leaving = state.principal !== null && principal !== state.principal ? unload() : null;
    dispatch({ type: "principal", principal });
    await leaving;
    if (principal !== null) await scan();
  }

  async function captureOff() {
    const principal = state.principal;
    dispatch({ type: "captureOff" });
    await serial(async () => {
      if (principal !== null && store) {
        const rows = await io((s) => s.list(), null);
        if (rows) syncPersisted(rows);
        const mine = (rows ?? []).filter((r) => parseKey(r.key)?.principal === principal).map((r) => r.key);
        const dels = [...new Set([...state.toDelete, ...mine])];
        if (dels.length && !(await io((s) => s.apply([], dels).then(() => true), false))) return;
        for (const k of dels) persistedKeys.delete(k);
      }
      dispatch({ type: "deleted", keys: state.toDelete });
    });
  }

  function retryNow(): Promise<void> {
    dispatch({ type: "retryNow", now: now() });
    return flush();
  }

  return {
    state: () => state,
    setPrincipal,
    add: (events: readonly PerfEvent[]) => dispatch({ type: "add", events }),
    flush,
    ack: (ids: readonly string[]) => dispatch({ type: "ack", ids }),
    scan,
    hidden: unload,
    pagehide: unload,
    online: retryNow,
    visible: retryNow,
    captureOff,
    captureOn: () => dispatch({ type: "captureOn" }),
    dispose() {
      if (retryTimer) clearTimeout(retryTimer);
      retryTimer = null;
    },
  };
}
