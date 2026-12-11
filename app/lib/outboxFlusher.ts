import { CHATTER_ME_PATH, ME_PATH } from "@/lib/bootPaths";
import { cellMode } from "@/lib/cellFlag";
import { currentCellMap, refreshCellMap } from "@/lib/cellMap";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { cellReadiness, type Readiness } from "@/lib/cellUpdating";
import {
  canEnqueue, chatterLogin, EMPTY_OUTBOX, KEEP_ENDED_MS, nextToFlush, outboxReducer, principalOf, WAITING,
  type Action, type Answer, type Outbox, type RowStatus,
} from "@/lib/outbox";
import { outboxStore, type OutboxRequest, type StoredRow } from "@/lib/outboxStore";
import { RelayError, request } from "@/lib/relay";

export type OutboxSend = OutboxRequest & { opId: string };

export interface Identity { login: string; agencyOf(accountId: string): string | null }

export interface OutboxDeps {
  cellNow(accountId: string): string | null;
  cellOf(accountId: string): Promise<string | null>;
  readiness(cell: string, timeoutMs?: number): Promise<Readiness>;
  identity(): Promise<Identity | null>;
  replay(row: StoredRow): Promise<unknown>;
}

type Outcome = "sent" | "check-chat" | "not-sent" | "deleted";
type WireError = { status: number; body: unknown };
interface Settled { opId: string; outcome: Outcome; result?: unknown; error?: WireError }

export const RETRY_MS = 2_000;
const LOCK = "oi-outbox";
const opLock = (opId: string) => `oi-outbox-op:${opId}`;
const fanLock = (fan: string) => `oi-outbox-fan:${fan}`;
const LEDGER_KEY = "oi-outbox-ledger:";
const PROBE_MS = 1_500;
const REPLAY_TIMEOUT_MS = 30_000;
const DONE: Partial<Record<RowStatus, Outcome>> = { sent: "sent", "check-chat": "check-chat", "not-sent": "not-sent" };

const placed = (accountId: string, m: { accounts: { account_id: string; cell: string }[] } | null) =>
  m?.accounts.find((a) => a.account_id === accountId)?.cell ?? null;

async function getJSON<T>(path: string): Promise<T | null> {
  const r = await fetch(path, { credentials: "same-origin", cache: "no-store", headers: { Accept: "application/json" } });
  if (!r.ok) throw new Error(`${path} ${r.status}`);
  return (await r.json()) as T | null;
}

async function liveIdentity(): Promise<Identity | null> {
  const user = await getJSON<{ user_id?: string }>(ME_PATH);
  if (user?.user_id) {
    const agency = user.user_id;
    return { login: agency, agencyOf: () => agency };
  }
  const chatter = await getJSON<{ chatter_id?: string }>(CHATTER_ME_PATH);
  if (!chatter?.chatter_id) return null;
  const owners = new Map((await chatterAccountsQuery.queryFn()).map((a) => [a.account_id, a.owner_id]));
  return { login: chatterLogin(chatter.chatter_id), agencyOf: (accountId) => owners.get(accountId) ?? null };
}

let deps: OutboxDeps = {
  cellNow: (accountId) => (cellMode() ? placed(accountId, currentCellMap()) : ""),
  cellOf: async (accountId) => {
    if (!cellMode()) return "";
    try { return placed(accountId, await refreshCellMap()); } catch { return null; }
  },
  readiness: cellReadiness,
  identity: liveIdentity,
  replay: (row) => request(`/api/of/v2/chats/${row.request.fanId}/messages`, {
    method: "POST", body: row.request.body, signal: AbortSignal.timeout(REPLAY_TIMEOUT_MS),
  }, {
    accountId: row.request.accountId, employeeId: row.request.employeeId, opId: row.opId,
  }),
};

let principal: string | null = null;
const ledgerByCell = new Map<string, boolean>();
const waiters = new Map<string, (s: Settled) => void>();
let channel: BroadcastChannel | null = null;
let passing: Promise<void> | null = null;
let again = false;
let timer: ReturnType<typeof setTimeout> | null = null;

export function setOutboxDeps(d: Partial<OutboxDeps>): void {
  deps = { ...deps, ...d };
}

export function setOutboxPrincipal(p: string | null): void {
  principal = p;
}

// Remembered per Cell so a tab opened while its Cell is down still saves before POSTing; a browser that never saw ledger:on sends direct (old relays have no ledger).
function noteLedger(cell: string, ledger: boolean | null): void {
  try {
    if (ledger !== null) localStorage.setItem(LEDGER_KEY + cell, ledger ? "on" : "off");
    else if (!ledgerByCell.has(cell) && localStorage.getItem(LEDGER_KEY + cell) === "on") ledger = true;
  } catch { }
  if (ledger !== null) ledgerByCell.set(cell, ledger);
}

const lockManager = (): LockManager | null => (typeof navigator !== "undefined" && navigator.locks) || null;

function deliver(s: Settled): void {
  const w = waiters.get(s.opId);
  if (!w) return;
  waiters.delete(s.opId);
  if (s.outcome === "check-chat" || s.outcome === "not-sent") void outboxStore.delete(s.opId).catch(() => {});
  w(s);
}

function broadcast(s: Settled): void {
  listen();
  deliver(s);
  channel?.postMessage(s);
}

function listen(): void {
  if (channel || typeof BroadcastChannel === "undefined") return;
  channel = new BroadcastChannel(LOCK);
  channel.onmessage = (e: MessageEvent<Settled>) => deliver(e.data);
}

class OutboxDeleted extends Error {}
export const isOutboxDeleted = (e: unknown): boolean => e instanceof OutboxDeleted;
class OutboxNotSent extends Error {}
export const isOutboxNotSent = (e: unknown): boolean => e instanceof OutboxNotSent;
class OutboxCheckChat extends Error {}
export const isOutboxCheckChat = (e: unknown): boolean => e instanceof OutboxCheckChat;

function waitFor<T>(opId: string): Promise<T> {
  listen();
  return new Promise<T>((resolve, reject) => {
    waiters.set(opId, (s) => {
      if (s.outcome === "sent") resolve(s.result as T);
      else if (s.outcome === "deleted") reject(new OutboxDeleted("Send deleted"));
      else if (s.outcome === "check-chat") reject(new OutboxCheckChat("May have sent — check the chat"));
      else reject(s.error ? new RelayError(s.error.status, s.error.body) : new OutboxNotSent("Not sent: the server stayed unavailable"));
    });
  });
}

export function answerOf(err: unknown): Answer {
  if (!(err instanceof RelayError)) return { status: null };
  const d = (err.body as { detail?: { error?: unknown; op_state?: unknown } } | null)?.detail;
  return { status: err.status, error: typeof d?.error === "string" ? d.error : undefined, uncertain: d?.op_state === "uncertain" };
}

async function liveOps(rows: StoredRow[], locks: LockManager): Promise<{ live: string[]; gone: Set<string> }> {
  const live: string[] = [];
  const gone = new Set<string>();
  for (const r of rows) {
    if (r.status !== "flushing") continue;
    const seen = await locks.request(opLock(r.opId), { ifAvailable: true }, async (l) =>
      l === null ? "live" : (await outboxStore.get(r.opId)) ? "dead" : "gone");
    if (seen === "live") live.push(r.opId);
    else if (seen === "gone") gone.add(r.opId);
  }
  return { live, gone };
}

function loaded(rows: StoredRow[], p: string, live: readonly string[]): Outbox {
  const own = rows.filter((r) => r.principal === p);
  return [
    { type: "principal", principal: p }, { type: "load", rows: own, live },
  ].reduce<Outbox>((s, a) => outboxReducer(s, a as Action), EMPTY_OUTBOX);
}

const rowOf = (s: Outbox, opId: string) => s.rows.find((r) => r.opId === opId) as StoredRow | undefined;

async function finish(row: StoredRow, result?: unknown, error?: unknown): Promise<void> {
  const outcome = DONE[row.status] ?? "not-sent";
  const wire = error instanceof RelayError ? { status: error.status, body: error.body } : undefined;
  // Kept until a chat hook adopts it: a broadcast nobody hears would lose the bubble.
  if (outcome === "sent") await outboxStore.delete(row.opId);
  else await outboxStore.put(wire ? { ...row, error: wire } : row);
  broadcast({ opId: row.opId, outcome, result, error: wire });
}

const stale = (r: StoredRow, now: number): boolean => !!DONE[r.status] && now - r.createdAt > KEEP_ENDED_MS;

async function pass(p: string, locks: LockManager): Promise<number | null> {
  const all = await outboxStore.all();
  const now = Date.now();
  for (const r of all) if (stale(r, now)) await outboxStore.delete(r.opId);
  const own = all.filter((r) => r.principal === p && !stale(r, now));
  const { live, gone } = await liveOps(own, locks);
  const stored = own.filter((r) => !gone.has(r.opId));
  let s = outboxReducer(loaded(stored, p, live), { type: "age", now: Date.now() });
  for (const row of s.rows as StoredRow[]) {
    const before = stored.find((r) => r.opId === row.opId);
    if (before?.status === row.status) continue;
    if (DONE[row.status]) await finish(row);
    else await outboxStore.put(row);
  }
  s = { ...s, rows: s.rows.filter((r) => !DONE[r.status]) };
  const blocked = new Set<string>();
  let who: Identity | null | undefined;
  for (;;) {
    const row = nextToFlush(s, Date.now(), blocked) as StoredRow | null;
    if (!row) break;
    const cell = await deps.cellOf(row.request.accountId);
    const ready = cell === null ? null : await deps.readiness(cell);
    if (cell !== null && ready) noteLedger(cell, ready.ledger);
    if (cell === null || !ready?.ready || ready.ledger !== true) { blocked.add(row.fan); continue; }
    if (who === undefined) who = await deps.identity().catch(() => null);
    if (principal !== p || !who || principalOf(who.login, row.request.employeeId) !== p) return RETRY_MS;
    if (!row.request.agency || who.agencyOf(row.request.accountId) !== row.request.agency) { blocked.add(row.fan); continue; }
    s = outboxReducer(s, { type: "flush", opId: row.opId, now: Date.now(), cell });
    const flushed = rowOf(s, row.opId)!;
    if (DONE[flushed.status]) {
      await finish(flushed);
      s = { ...s, rows: s.rows.filter((r) => r !== flushed) };
      continue;
    }
    await outboxStore.put(flushed);
    if (principal !== p) {
      await outboxStore.put(row);
      return RETRY_MS;
    }
    let result: unknown, error: unknown, answer: Answer;
    try {
      result = await deps.replay(row);
      answer = { status: 200 };
    } catch (e) {
      error = e;
      answer = answerOf(e);
    }
    s = outboxReducer(s, { type: "answer", opId: row.opId, answer, at: Date.now() });
    const next = rowOf(s, row.opId)!;
    if (DONE[next.status]) {
      await finish(next, result, error);
      s = { ...s, rows: s.rows.filter((r) => r !== next) };
    } else {
      await outboxStore.put(next);
      blocked.add(next.fan);
    }
  }
  return s.rows.some((r) => WAITING.has(r.status) || r.status === "flushing") ? RETRY_MS : null;
}

function schedule(delay: number | null): void {
  if (delay === null) return;
  if (timer !== null) clearTimeout(timer);
  timer = setTimeout(() => { timer = null; void kickOutbox(); }, delay);
}

export function kickOutbox(): Promise<void> {
  const locks = lockManager();
  const p = principal;
  if (!locks || !p) return Promise.resolve();
  if (passing) { again = true; return passing; }
  listen();
  passing = (async () => {
    let delay: number | null = RETRY_MS;
    try {
      delay = await locks.request(LOCK, () => pass(p, locks));
    } catch { }
    passing = null;
    schedule(again ? 0 : delay);
    again = false;
  })();
  return passing;
}

export async function warmOutbox(accountId: string): Promise<void> {
  const cell = deps.cellNow(accountId) ?? await deps.cellOf(accountId);
  if (cell !== null && !ledgerByCell.has(cell)) noteLedger(cell, (await deps.readiness(cell)).ledger);
  await kickOutbox();
}

export async function savedOutbox(accountId: string, fanId: string): Promise<StoredRow[]> {
  const locks = lockManager();
  const p = principal;
  if (!locks || !p) return [];
  const fan = `${accountId}:${fanId}`;
  const rows = (await outboxStore.all())
    .filter((r) => r.fan === fan && r.principal === p && !stale(r, Date.now())
      && (WAITING.has(r.status) || r.status === "flushing" || !!DONE[r.status]));
  const { live, gone } = await liveOps(rows, locks);
  return rows.filter((r) => !live.includes(r.opId) && !gone.has(r.opId)).sort((x, y) => x.createdAt - y.createdAt);
}

export function adoptOutbox<T>(opId: string): Promise<T> | null {
  if (waiters.has(opId)) return null;
  const wait = waitFor<T>(opId);
  void outboxStore.get(opId).then((r) => {
    if (!r) deliver({ opId, outcome: "check-chat" });
    else if (DONE[r.status]) deliver({ opId, outcome: DONE[r.status]!, error: r.error });
  }, () => {});
  return wait;
}

export async function discardQueued(opId: string): Promise<boolean> {
  const locks = lockManager();
  if (!locks) return false;
  return locks.request(LOCK, async () => {
    const row = await outboxStore.get(opId).catch(() => undefined);
    if (!row || row.status === "flushing") return false;
    await outboxStore.delete(opId);
    if (row.tried) {
      broadcast({ opId, outcome: "check-chat" });
      return false;
    }
    broadcast({ opId, outcome: "deleted" });
    return true;
  });
}

type Saved<T> = { kind: "direct" } | { kind: "done"; value: T } | { kind: "wait"; wait: Promise<T> };

export async function sendVia<T>(send: OutboxSend, post: () => Promise<T>, onQueued: () => void): Promise<T> {
  const locks = lockManager();
  const p = principal;
  const cell = locks && p && send.agency ? deps.cellNow(send.accountId) : null;
  if (!locks || !p || cell === null) return post();
  if (!ledgerByCell.has(cell)) noteLedger(cell, (await deps.readiness(cell, PROBE_MS)).ledger);
  if (!ledgerByCell.get(cell)) return post();
  const { opId, ...req } = send;
  const fan = `${req.accountId}:${req.fanId}`;
  const saved = await locks.request(opLock(opId), async (): Promise<Saved<T>> => {
    const saving = await locks.request(fanLock(fan), async (): Promise<{ s: Outbox; row: StoredRow } | null> => {
      try {
        const rows = await outboxStore.all();
        let s = loaded(rows, p, rows.filter((r) => r.status === "flushing").map((r) => r.opId));
        if (!canEnqueue(s, opId)) return null;
        s = outboxReducer(s, { type: "enqueue", opId, fan, at: Date.now(), cell });
        const row: StoredRow = { ...rowOf(s, opId)!, request: req };
        await outboxStore.put(row);
        return { s, row };
      } catch {
        return null;
      }
    });
    if (!saving) return { kind: "direct" };
    const { s, row } = saving;
    if (row.status === "queued") return { kind: "wait", wait: waitFor<T>(opId) };
    try {
      const value = await post();
      await outboxStore.delete(opId).catch(() => {});
      return { kind: "done", value };
    } catch (err) {
      const next = rowOf(outboxReducer(s, { type: "answer", opId, answer: answerOf(err), at: Date.now() }), opId)!;
      if (!WAITING.has(next.status)) {
        await outboxStore.delete(opId).catch(() => {});
        throw err;
      }
      await outboxStore.put({ ...next, request: req });
      return { kind: "wait", wait: waitFor<T>(opId) };
    }
  });
  if (saved.kind === "direct") return post();
  if (saved.kind === "done") return saved.value;
  onQueued();
  void kickOutbox();
  return saved.wait;
}
