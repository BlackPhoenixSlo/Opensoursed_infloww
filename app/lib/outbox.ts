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
}

export interface Outbox {
  rows: OutboxRow[];
  principal: string | null;
  ledger: boolean;
}

export type Answer = { status: number | null; error?: string; uncertain?: boolean };
export type Outcome = "sent" | "queue" | "wait" | "check-chat" | "not-sent";

export type Action =
  | { type: "enqueue"; opId: string; fan: string; at: number; uploading?: boolean }
  | { type: "uploaded"; opId: string; at: number }
  | { type: "upload-failed"; opId: string }
  | { type: "flush"; opId: string; now: number }
  | { type: "answer"; opId: string; answer: Answer; at: number }
  | { type: "age"; now: number }
  | { type: "load"; rows: OutboxRow[]; live?: readonly string[] }
  | { type: "principal"; principal: string }
  | { type: "ledger"; on: boolean }
  | { type: "delete"; opId: string };

export const chatterLogin = (chatterId: string): string => `chatter:${chatterId}`;
export const principalOf = (login: string, employeeId: number | null): string => `${login}:${employeeId ?? ""}`;

export const EMPTY_OUTBOX: Outbox = { rows: [], principal: null, ledger: false };
export const MAX_AGE_MS = 10 * 60_000;
export const PENDING_WAIT_MS = 2_000;

const WAITING: ReadonlySet<RowStatus> = new Set(["queued", "pending-wait"]);

export function classifyAnswer({ status, error, uncertain }: Answer): Outcome {
  if (uncertain) return "check-chat";
  if (status !== null && status >= 200 && status < 300) return "sent";
  if (status === null || (!error && (status === 502 || status === 503 || status === 504))) return "queue";
  if ((status === 503 && error === "writes_paused") || (status === 409 && error === "cell_held")) return "queue";
  if (error === "op_pending") return "wait";
  if (error === "op_conflict" || error === "op_uncertain") return "check-chat";
  return "not-sent";
}

export const canEnqueue = (state: Outbox, opId: string): boolean =>
  state.ledger && state.principal !== null && !state.rows.some((r) => r.opId === opId);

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

const toWaiting = (state: Outbox, row: OutboxRow, next: OutboxRow): OutboxRow =>
  state.principal !== null && row.principal !== state.principal ? ended(next) : next;

export function outboxReducer(state: Outbox, action: Action): Outbox {
  switch (action.type) {
    case "enqueue": {
      if (!canEnqueue(state, action.opId) || state.principal === null) return state;
      const status: RowStatus = action.uploading ? "uploading" : waitsBehind(state, action.fan) ? "queued" : "flushing";
      const row: OutboxRow = { opId: action.opId, fan: action.fan, principal: state.principal, createdAt: action.at, status };
      return { ...state, rows: [...state.rows, row] };
    }
    case "uploaded":
      return patch(state, action.opId, (r) => (r.status === "uploading" ? toWaiting(state, r, { ...r, status: "queued", createdAt: action.at }) : null));
    case "upload-failed":
      return patch(state, action.opId, (r) => (r.status === "uploading" ? { ...r, status: "attach-again" } : null));
    case "flush":
      if (!canFlush(state, action.opId, action.now)) return state;
      return patch(state, action.opId, (r) => ({ ...r, status: "flushing", waitUntil: undefined }));
    case "answer":
      return patch(state, action.opId, (r) => {
        if (r.status !== "flushing") return null;
        switch (classifyAnswer(action.answer)) {
          case "sent": return { ...r, status: "sent" };
          case "queue": {
            const tried = r.tried || action.answer.status === null || !action.answer.error;
            return toWaiting(state, r, { ...r, status: "queued", tried });
          }
          case "wait": return toWaiting(state, r, { ...r, status: "pending-wait", waitUntil: action.at + PENDING_WAIT_MS, tried: true });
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
          if (r.status === "uploading") return { ...r, status: "attach-again" };
          if (r.status === "flushing" && action.live?.includes(r.opId)) return r;
          const next: OutboxRow = r.status === "flushing" ? { ...r, status: "queued", tried: true } : r;
          return WAITING.has(next.status) ? toWaiting(state, r, next) : next;
        }),
      };
    case "principal": {
      const next = { ...state, principal: action.principal };
      return mapRows(next, (r) => (WAITING.has(r.status) ? toWaiting(next, r, r) : r));
    }
    case "ledger":
      return state.ledger === action.on ? state : { ...state, ledger: action.on };
    case "delete": {
      const row = state.rows.find((r) => r.opId === action.opId);
      return row && row.status !== "flushing" ? { ...state, rows: state.rows.filter((r) => r !== row) } : state;
    }
  }
}

const fanHead = (state: Outbox, fan: string): OutboxRow | null =>
  state.rows.reduce<OutboxRow | null>((h, r) => (r.fan === fan && WAITING.has(r.status) && (!h || r.createdAt < h.createdAt) ? r : h), null);

export function canFlush(state: Outbox, opId: string, now: number): boolean {
  const row = state.rows.find((r) => r.opId === opId);
  if (!state.ledger || !row || !WAITING.has(row.status) || row.principal !== state.principal || now - row.createdAt > MAX_AGE_MS) return false;
  if (row.status === "pending-wait" && now < (row.waitUntil ?? 0)) return false;
  return fanHead(state, row.fan) === row && !state.rows.some((r) => r.fan === row.fan && r.status === "flushing");
}

export function nextToFlush(state: Outbox, now: number): OutboxRow | null {
  let best: OutboxRow | null = null;
  for (const r of state.rows) {
    if (canFlush(state, r.opId, now) && (!best || r.createdAt < best.createdAt)) best = r;
  }
  return best;
}
