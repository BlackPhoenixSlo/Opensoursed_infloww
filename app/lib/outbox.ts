export type RowStatus =
  | "uploading" | "queued" | "flushing" | "pending-wait" | "sent" | "not-sent" | "check-chat" | "attach-again";

export interface OutboxRow {
  opId: string;
  fan: string;
  principal: string;
  createdAt: number;
  status: RowStatus;
  waitUntil?: number;
  tried?: boolean;
  cell?: string;
}

export interface Outbox {
  rows: OutboxRow[];
  principal: string | null;
}

export type Answer = { status: number | null; error?: string; uncertain?: boolean; relay?: boolean };
export type Outcome = "sent" | "queue" | "wait" | "check-chat" | "not-sent";

export type Action =
  | { type: "enqueue"; opId: string; fan: string; at: number; cell: string; uploading?: boolean; held?: boolean }
  | { type: "uploaded"; opId: string; at: number }
  | { type: "upload-failed"; opId: string }
  | { type: "flush"; opId: string; now: number; cell: string }
  | { type: "answer"; opId: string; answer: Answer; at: number }
  | { type: "age"; now: number }
  | { type: "load"; rows: OutboxRow[]; live?: readonly string[] }
  | { type: "principal"; principal: string };

export const chatterLogin = (chatterId: string): string => `chatter:${chatterId}`;
export const principalOf = (login: string, employeeId: number | null): string => `${login}:${employeeId ?? ""}`;

export const EMPTY_OUTBOX: Outbox = { rows: [], principal: null };
export const MAX_AGE_MS = 10 * 60_000;
export const KEEP_ENDED_MS = 7 * 24 * 60 * 60_000;
export const PENDING_WAIT_MS = 2_000;

export const WAITING: ReadonlySet<RowStatus> = new Set(["queued", "pending-wait"]);
const QUEUE_ERRORS = new Set(["503 writes_paused", "409 cell_held", "503 signed_pool_busy", "503 session_retired"]);

export function classifyAnswer({ status, error, uncertain, relay }: Answer): Outcome {
  if (uncertain) return "check-chat";
  if (status !== null && status >= 200 && status < 300) return "sent";
  if (status === null || (!relay && (status === 502 || status === 503 || status === 504))) return "queue";
  if (!relay && status >= 500) return "check-chat";
  if (QUEUE_ERRORS.has(`${status} ${error}`)) return "queue";
  if (error === "op_pending") return "wait";
  if (error === "op_conflict" || error === "op_uncertain") return "check-chat";
  return "not-sent";
}

export const canEnqueue = (state: Outbox, opId: string): boolean =>
  state.principal !== null && !state.rows.some((r) => r.opId === opId);

export function waitsBehind(state: Outbox, fan: string): boolean {
  return state.rows.some((r) => r.fan === fan && (WAITING.has(r.status) || r.status === "flushing"));
}

const patch = (state: Outbox, opId: string, fn: (row: OutboxRow) => OutboxRow | null): Outbox => {
  const row = state.rows.find((r) => r.opId === opId);
  const next = row && fn(row);
  return next ? { ...state, rows: state.rows.map((r) => (r === row ? next : r)) } : state;
};

const mapRows = (state: Outbox, fn: (row: OutboxRow) => OutboxRow): Outbox => {
  const rows = state.rows.map(fn);
  return rows.every((r, i) => r === state.rows[i]) ? state : { ...state, rows };
};

// A row whose POST may have reached OF never ends retryable: a Cell restored from an older copy has no ledger row for its opId.
const ended = (row: OutboxRow): OutboxRow => ({ ...row, status: row.tried ? "check-chat" : "not-sent", waitUntil: undefined });

export function outboxReducer(state: Outbox, action: Action): Outbox {
  switch (action.type) {
    case "enqueue": {
      if (!canEnqueue(state, action.opId) || state.principal === null) return state;
      const status: RowStatus = action.uploading ? "uploading" : action.held || waitsBehind(state, action.fan) ? "queued" : "flushing";
      const row: OutboxRow = { opId: action.opId, fan: action.fan, principal: state.principal, createdAt: action.at, status, cell: action.cell };
      return { ...state, rows: [...state.rows, row] };
    }
    case "uploaded":
      return patch(state, action.opId, (r) => (r.status === "uploading" ? { ...r, status: "queued", createdAt: action.at } : null));
    case "upload-failed":
      return patch(state, action.opId, (r) => (r.status === "uploading" ? { ...r, status: "attach-again" } : null));
    case "flush":
      if (!canFlush(state, action.opId, action.now)) return state;
      // The new Cell may lack the ledger row of a POST that reached the old one: replaying there could send twice.
      return patch(state, action.opId, (r) => (r.tried && r.cell !== action.cell
        ? { ...r, status: "check-chat", waitUntil: undefined }
        : { ...r, status: "flushing", waitUntil: undefined, cell: action.cell }));
    case "answer":
      return patch(state, action.opId, (r) => {
        if (r.status !== "flushing") return null;
        switch (classifyAnswer(action.answer)) {
          case "sent": return { ...r, status: "sent" };
          case "queue": {
            const tried = r.tried || action.answer.status === null || !action.answer.error;
            return { ...r, status: "queued", tried };
          }
          case "wait": return { ...r, status: "pending-wait", waitUntil: action.at + PENDING_WAIT_MS, tried: true };
          case "check-chat": return { ...r, status: "check-chat" };
          case "not-sent": return ended(r);
        }
      });
    case "age":
      return mapRows(state, (r) => (WAITING.has(r.status) && action.now - r.createdAt > MAX_AGE_MS ? ended(r) : r));
    case "load":
      return {
        ...state,
        rows: action.rows.map((r) => {
          if ((r.status === "uploading" || r.status === "flushing") && action.live?.includes(r.opId)) return r;
          if (r.status === "uploading") return { ...r, status: "attach-again" };
          return r.status === "flushing" ? { ...r, status: "queued", tried: true } : r;
        }),
      };
    case "principal":
      return { ...state, principal: action.principal };
  }
}

const fanHead = (state: Outbox, fan: string): OutboxRow | null =>
  state.rows.reduce<OutboxRow | null>((h, r) => (r.fan === fan && WAITING.has(r.status) && (!h || r.createdAt < h.createdAt) ? r : h), null);

export function canFlush(state: Outbox, opId: string, now: number): boolean {
  const row = state.rows.find((r) => r.opId === opId);
  if (!row || !WAITING.has(row.status) || row.principal !== state.principal || now - row.createdAt > MAX_AGE_MS) return false;
  if (row.status === "pending-wait" && now < (row.waitUntil ?? 0)) return false;
  return fanHead(state, row.fan) === row && !state.rows.some((r) => r.fan === row.fan && r.status === "flushing");
}

export function nextToFlush(state: Outbox, now: number, skipFans: ReadonlySet<string> = new Set()): OutboxRow | null {
  let best: OutboxRow | null = null;
  for (const r of state.rows) {
    if (!skipFans.has(r.fan) && canFlush(state, r.opId, now) && (!best || r.createdAt < best.createdAt)) best = r;
  }
  return best;
}
