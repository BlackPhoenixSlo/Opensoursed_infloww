import { CHATTER_ME_PATH, ME_PATH } from "@/lib/bootPaths";
import { cellMode } from "@/lib/cellFlag";
import { currentCellMap, refreshCellMap } from "@/lib/cellMap";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { cellReadiness, type Readiness } from "@/lib/cellUpdating";
import {
  canEnqueue, canFlush, chatterLogin, EMPTY_OUTBOX, KEEP_ENDED_MS, outboxReducer, principalOf, WAITING,
  type Action, type Answer, type Outbox, type RowStatus,
} from "@/lib/outbox";
import { hasRequest, outboxStore, type AnyRow, type EndedRow, type OutboxRequest, type StoredRow } from "@/lib/outboxStore";
import { RelayError, request, sendTransportOutcome } from "@/lib/relay";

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
interface Settled { opId: string; outcome: Outcome; result?: unknown; error?: StoredRow["error"] }

export const RETRY_MS = 2_000;
const LOCK = "oi-outbox";
const opLock = (opId: string) => `oi-outbox-op:${opId}`;
const fanLock = (fan: string) => `oi-outbox-fan:${fan}`;
const LEDGER_KEY = "oi-outbox-ledger:";
const PROBE_MS = 4_000;
const HOLD_MS = 1_000;
const REPLAY_TIMEOUT_MS = 30_000;
const DONE: Partial<Record<RowStatus, Outcome>> = { sent: "sent", "check-chat": "check-chat", "not-sent": "not-sent", "attach-again": "not-sent" };
// Only endings the chatter can still retry keep the request; a may-have-sent ending keeps no text or ids (owner).
const KEPT: ReadonlySet<RowStatus> = new Set(["not-sent", "attach-again"]);
const LOCKED: ReadonlySet<RowStatus> = new Set(["uploading", "queued", "pending-wait", "flushing"]);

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
const presented = new Set<string>();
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
  presented.add(s.opId);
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
const notSent = new WeakSet<object>();
export const isOutboxNotSent = (e: unknown): boolean => typeof e === "object" && e !== null && notSent.has(e);
const markedNotSent = <E>(e: E): E => {
  if (typeof e === "object" && e !== null) notSent.add(e);
  return e;
};
class OutboxCheckChat extends Error {}
export const isOutboxCheckChat = (e: unknown): boolean => e instanceof OutboxCheckChat;
const checkChat = () => new OutboxCheckChat("May have sent — check the chat");

function waitFor<T>(opId: string): Promise<T> {
  listen();
  return new Promise<T>((resolve, reject) => {
    waiters.set(opId, (s) => {
      if (s.outcome === "sent") resolve(s.result as T);
      else if (s.outcome === "deleted") reject(new OutboxDeleted("Send deleted"));
      else if (s.outcome === "check-chat") reject(checkChat());
      else reject(markedNotSent(s.error ? new RelayError(s.error.status, s.error.body) : new Error("Not sent: the server stayed unavailable")));
    });
  });
}

export function answerOf(err: unknown): Answer {
  if (!(err instanceof RelayError)) return { status: null };
  const body = err.body;
  const relay = typeof body === "object" && body !== null && "detail" in body;
  const raw = relay ? (body as { detail: unknown }).detail : undefined;
  const d = (typeof raw === "object" && raw !== null ? raw : {}) as { error?: unknown; upstream_status?: unknown; op_state?: unknown };
  const error = typeof d.error === "string" ? d.error : typeof d.upstream_status === "string" ? d.upstream_status : undefined;
  return { status: err.status, error, uncertain: d.op_state === "uncertain", relay };
}

async function liveOps(rows: StoredRow[], locks: LockManager): Promise<{ live: string[]; current: StoredRow[] }> {
  const live: string[] = [];
  const current: StoredRow[] = [];
  for (const r of rows) {
    if (!LOCKED.has(r.status)) { current.push(r); continue; }
    const now = await locks.request(opLock(r.opId), { ifAvailable: true }, async (l) =>
      l === null ? r : outboxStore.get(r.opId));
    if (now === r) live.push(r.opId);
    if (now && hasRequest(now)) current.push(now);
  }
  return { live, current };
}

function loaded(rows: StoredRow[], p: string, live: readonly string[]): Outbox {
  const own = rows.filter((r) => r.principal === p);
  return [
    { type: "principal", principal: p }, { type: "load", rows: own, live },
  ].reduce<Outbox>((s, a) => outboxReducer(s, a as Action), EMPTY_OUTBOX);
}

const rowOf = (s: Outbox, opId: string) => s.rows.find((r) => r.opId === opId) as StoredRow | undefined;
const errorOf = (e: unknown): StoredRow["error"] => (e instanceof RelayError ? { status: e.status, body: e.body } : undefined);
const outcomeOnly = ({ opId, status, createdAt }: AnyRow): EndedRow => ({ opId, status, createdAt });
const keptRow = (row: StoredRow, error: StoredRow["error"]): AnyRow => (KEPT.has(row.status) ? { ...row, error } : outcomeOnly(row));
const keepsRequest = (r: AnyRow): boolean => !DONE[r.status] || KEPT.has(r.status);
const stuck = new Set<string>();
const endRow = (row: AnyRow): Promise<void> =>
  outboxStore.put(row)
    .catch(() => ("error" in row && row.error ? outboxStore.put({ ...row, error: undefined }) : Promise.reject()))
    .catch(() => outboxStore.delete(row.opId)).catch(() => { stuck.add(row.opId); });
const lostAck = (r: AnyRow): boolean => hasRequest(r) && r.status === "not-sent" && r.cell === undefined && !!r.error &&
  sendTransportOutcome(new RelayError(r.error.status, r.error.body)) === "uncertain";

async function finish(row: StoredRow, result?: unknown, error?: unknown): Promise<void> {
  const outcome = DONE[row.status] ?? "not-sent";
  const err = errorOf(error) ?? row.error;
  if (outcome !== "sent") await endRow(keptRow(row, err));
  else await outboxStore.delete(row.opId);
  broadcast({ opId: row.opId, outcome, result, error: outcome === "not-sent" ? err : undefined });
}

const stale = (r: AnyRow, now: number): boolean => !!DONE[r.status] && now - r.createdAt > KEEP_ENDED_MS;

async function pass(p: string, locks: LockManager): Promise<number | null> {
  const all = await outboxStore.all();
  const now = Date.now();
  const expiries: number[] = [];
  const keep = (row: AnyRow) => { expiries.push(row.createdAt + KEEP_ENDED_MS); };
  for (const r of all) {
    if (stale(r, now) || (!hasRequest(r) && !DONE[r.status])) await outboxStore.delete(r.opId);
    else if (lostAck(r)) {
      await endRow({ opId: r.opId, status: "check-chat", createdAt: r.createdAt });
      keep(r);
    } else if (!keepsRequest(r) || !hasRequest(r)) {
      if (hasRequest(r)) await endRow(outcomeOnly(r));
      keep(r);
    }
  }
  const own = all.filter((r): r is StoredRow =>
    hasRequest(r) && keepsRequest(r) && !lostAck(r) && !stuck.has(r.opId) && r.principal === p && !stale(r, now));
  const { live, current: stored } = await liveOps(own, locks);
  let s = outboxReducer(loaded(stored, p, live), { type: "age", now: Date.now() });
  for (const row of s.rows as StoredRow[]) {
    const before = stored.find((r) => r.opId === row.opId);
    if (before && DONE[before.status]) keep(row);
    else if (DONE[row.status]) {
      await finish(row);
      if (row.status !== "sent") keep(row);
    } else if (before?.status !== row.status) await outboxStore.put(row);
  }
  s = { ...s, rows: s.rows.filter((r) => !DONE[r.status]) };
  const blocked = new Set<string>();
  let who: Identity | null | undefined;
  for (;;) {
    const row = [...s.rows].sort((x, y) => x.createdAt - y.createdAt)
      .find((r) => !blocked.has(r.fan) && !live.includes(r.opId) && canFlush(s, r.opId, Date.now())) as StoredRow | undefined;
    if (!row) break;
    const cell = await deps.cellOf(row.request.accountId);
    const ready = cell === null ? null : await deps.readiness(cell);
    if (cell !== null && ready) noteLedger(cell, ready.ledger);
    if (cell === null || !ready?.ready || ready.ledger !== true) { blocked.add(row.fan); continue; }
    if (who === undefined) who = await deps.identity().catch(() => null);
    if (principal !== p || !who || principalOf(who.login, row.request.employeeId) !== p) return RETRY_MS;
    if (!row.request.agency || who.agencyOf(row.request.accountId) !== row.request.agency) { blocked.add(row.fan); continue; }
    const step = await locks.request(opLock(row.opId), { ifAvailable: true }, async (held): Promise<"busy" | "retry" | "done"> => {
      if (held === null) return "busy";
      if ((await outboxStore.get(row.opId))?.status !== row.status) return "busy";
      s = outboxReducer(s, { type: "flush", opId: row.opId, now: Date.now(), cell });
      const flushing = rowOf(s, row.opId)!;
      if (DONE[flushing.status]) {
        await finish(flushing);
        if (flushing.status !== "sent") keep(flushing);
        s = { ...s, rows: s.rows.filter((r) => r !== flushing) };
        return "done";
      }
      if (flushing.status !== "flushing") return "busy";
      await outboxStore.put(flushing);
      if (principal !== p) {
        await outboxStore.put(row);
        return "retry";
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
        if (next.status !== "sent") keep(next);
        s = { ...s, rows: s.rows.filter((r) => r !== next) };
      } else {
        await outboxStore.put(next);
        blocked.add(next.fan);
      }
      return "done";
    });
    if (step === "retry") return RETRY_MS;
    if (step === "busy") blocked.add(row.fan);
  }
  if (s.rows.some((r) => WAITING.has(r.status) || r.status === "flushing")) return RETRY_MS;
  return expiries.length ? Math.max(Math.min(...expiries) - Date.now(), 0) + 1 : null;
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
    .filter((r): r is StoredRow => hasRequest(r) && r.fan === fan && r.principal === p && !stale(r, Date.now()) &&
      !lostAck(r) && !stuck.has(r.opId) && (LOCKED.has(r.status) || KEPT.has(r.status)));
  const { live, current } = await liveOps(rows, locks);
  return current.filter((r) => !live.includes(r.opId)).sort((x, y) => x.createdAt - y.createdAt);
}

export function adoptOutbox<T>(opId: string): Promise<T> | null {
  if (waiters.has(opId) || presented.has(opId)) return null;
  const wait = waitFor<T>(opId);
  void outboxStore.get(opId).then((r) => {
    if (!r) deliver({ opId, outcome: "check-chat" });
    else if (lostAck(r)) deliver({ opId, outcome: "check-chat" });
    else if (DONE[r.status]) deliver({ opId, outcome: DONE[r.status]!, error: hasRequest(r) ? r.error : undefined });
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
    if (hasRequest(row) && row.tried) {
      broadcast({ opId, outcome: "check-chat" });
      return false;
    }
    broadcast({ opId, outcome: "deleted" });
    return true;
  });
}

type Saved<T> = { kind: "direct" } | { kind: "done"; value: T } | { kind: "wait"; wait: Promise<T> };

async function ledgerCell(accountId: string): Promise<string | null> {
  const cell = deps.cellNow(accountId) ?? await deps.cellOf(accountId);
  if (cell === null) return null;
  if (!ledgerByCell.has(cell)) noteLedger(cell, (await deps.readiness(cell, PROBE_MS)).ledger);
  return ledgerByCell.get(cell) === true ? cell : null;
}

const flushingIds = (rows: StoredRow[]) => rows.filter((r) => r.status === "flushing").map((r) => r.opId);
const replaceable = (rows: AnyRow[], opId: string) =>
  rows.filter((r): r is StoredRow => hasRequest(r) && (r.opId !== opId || DONE[r.status] !== "not-sent"));

export interface OutboxHold {
  send<T>(body: string, post: () => Promise<T>, onQueued: () => void, at: number): Promise<T>;
  cancel(): Promise<void>;
  uploadFailed(): Promise<void>;
  end(): void;
}

class Held implements OutboxHold {
  private chain: Promise<unknown> = Promise.resolve();
  constructor(
    private readonly op: OutboxSend, private readonly locks: LockManager, private readonly p: string,
    private readonly on: Promise<string | null>, private readonly release: () => void,
  ) {
    void on.then((cell) => { if (cell === null) void this.owned(() => outboxStore.delete(op.opId).catch(() => {})); });
  }

  private owned<T>(fn: () => Promise<T>): Promise<T> {
    const run = this.chain.then(fn);
    this.chain = run.catch(() => {});
    return run;
  }

  end(): void {
    void this.owned(async () => this.release());
  }

  cancel(): Promise<void> {
    return this.owned(() => outboxStore.delete(this.op.opId).catch(() => {})).finally(() => this.end());
  }

  uploadFailed(): Promise<void> {
    const { opId } = this.op;
    return this.owned(async () => {
      const row = await outboxStore.get(opId).catch(() => undefined);
      if (!row || !hasRequest(row)) return;
      const s = outboxReducer(loaded([row], this.p, [opId]), { type: "upload-failed", opId });
      await outboxStore.put({ ...rowOf(s, opId)!, request: row.request }).catch(() => {});
      presented.add(opId);
    }).finally(() => this.end());
  }

  private async keepDirect(err: unknown, request: OutboxRequest, at: number): Promise<void> {
    const { opId } = this.op;
    const row: StoredRow = { opId, fan: `${request.accountId}:${request.fanId}`, principal: this.p, createdAt: at, status: "flushing", request };
    const answer = answerOf(err);
    const uncertain = answer.uncertain || sendTransportOutcome(err) === "uncertain";
    const next = rowOf(outboxReducer(loaded([row], this.p, [opId]), { type: "answer", opId, answer: { ...answer, uncertain }, at: Date.now() }), opId)!;
    if (!DONE[next.status]) return;
    presented.add(opId);
    await this.owned(() => endRow(keptRow(next, errorOf(err))));
    void kickOutbox();
  }

  async send<T>(body: string, post: () => Promise<T>, onQueued: () => void, at: number): Promise<T> {
    const { opId, ...op } = this.op;
    const req = { ...op, body };
    const fan = `${req.accountId}:${req.fanId}`;
    let saved: Saved<T>;
    try {
      saved = await this.owned(async (): Promise<Saved<T>> => {
        const cell = await this.on;
        if (cell === null) return { kind: "direct" };
        const saving = await this.locks.request(fanLock(fan), async (): Promise<{ s: Outbox; row: StoredRow } | "gone" | null> => {
          try {
            const rows = replaceable(await outboxStore.all(), opId);
            let s = loaded(rows, this.p, [...flushingIds(rows), opId]);
            if (!rowOf(s, opId)) return "gone";
            s = outboxReducer(s, { type: "uploaded", opId, at });
            s = outboxReducer(s, { type: "flush", opId, now: Date.now(), cell });
            const row: StoredRow = { ...rowOf(s, opId)!, request: req };
            if (!WAITING.has(row.status) && row.status !== "flushing") {
              await outboxStore.delete(opId);
              return null;
            }
            await outboxStore.put(row);
            return { s, row };
          } catch {
            await outboxStore.delete(opId).catch(() => {});
            return null;
          }
        });
        if (saving === "gone") throw new OutboxDeleted("Send deleted");
        if (!saving) return { kind: "direct" };
        const { s, row } = saving;
        if (row.status !== "flushing") return { kind: "wait", wait: waitFor<T>(opId) };
        try {
          const value = await post();
          await outboxStore.delete(opId).catch(() => {});
          return { kind: "done", value };
        } catch (err) {
          const next = rowOf(outboxReducer(s, { type: "answer", opId, answer: answerOf(err), at: Date.now() }), opId)!;
          if (!WAITING.has(next.status)) {
            await (DONE[next.status] ? endRow(keptRow({ ...next, request: req }, errorOf(err))) : outboxStore.delete(opId).catch(() => {}));
            presented.add(opId);
            void kickOutbox();
            throw next.status === "check-chat" ? checkChat() : markedNotSent(err);
          }
          await outboxStore.put({ ...next, request: req });
          return { kind: "wait", wait: waitFor<T>(opId) };
        }
      });
    } finally {
      this.end();
    }
    if (saved.kind === "direct") {
      try {
        return await post();
      } catch (err) {
        await this.keepDirect(err, req, at);
        throw err;
      }
    }
    if (saved.kind === "done") return saved.value;
    onQueued();
    void kickOutbox();
    return saved.wait;
  }
}

export function holdOutbox(send: OutboxSend, { uploading, at }: { uploading: boolean; at: number }): Promise<OutboxHold | null> {
  const locks = lockManager();
  const p = principal;
  if (!locks || !p || !send.agency) return Promise.resolve(null);
  const on = ledgerCell(send.accountId).catch(() => null);
  const { opId, ...req } = send;
  const fan = `${req.accountId}:${req.fanId}`;
  return new Promise<OutboxHold | null>((resolve) => {
    let late = false;
    const quit = new AbortController();
    const timer = setTimeout(() => { late = true; quit.abort(); resolve(null); }, HOLD_MS);
    const done = (hold: OutboxHold | null) => { clearTimeout(timer); resolve(hold); };
    locks.request(opLock(opId), { signal: quit.signal }, async () => {
      if (late) return;
      const saved = await locks.request(fanLock(fan), { signal: quit.signal }, async () => {
        if (late) return false;
        try {
          const rows = replaceable(await outboxStore.all(), opId);
          let s = loaded(rows, p, flushingIds(rows));
          if (!canEnqueue(s, opId)) return false;
          s = outboxReducer(s, { type: "enqueue", opId, fan, at, cell: deps.cellNow(send.accountId) ?? "", uploading, held: true });
          await outboxStore.put({ ...rowOf(s, opId)!, request: req });
          return true;
        } catch {
          return false;
        }
      });
      if (!saved) return done(null);
      if (late) {
        await outboxStore.delete(opId).catch(() => {});
        return;
      }
      let release!: () => void;
      const ended = new Promise<void>((r) => { release = r; });
      done(new Held(send, locks, p, on, release));
      await ended;
    }).catch(() => done(null));
  });
}
