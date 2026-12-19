export interface MassQueueSending {
  queueId: number;
  accountId: string;
  total: number | null;
  startedAt: number;
  done: boolean;
  doneAt?: number;
}

interface Entry extends MassQueueSending {
  framed: boolean;
}

export interface QueueFrame {
  id: number;
  total?: number;
}

export interface QueueProgress {
  queues: ReadonlyMap<number, Entry>;
  ended: ReadonlyMap<number, number>;
}

export type Action =
  | { type: "seeded"; queueId: number; accountId: string; at: number }
  | { type: "updated"; frame: QueueFrame; accountId: string; at: number }
  | { type: "finished"; frame: QueueFrame; accountId: string; at: number }
  | { type: "canceled"; queueId: number; at: number }
  | { type: "cleared"; accounts: readonly string[] | null }
  | { type: "dismissed"; queueId: number }
  | { type: "scoped"; accounts: readonly string[] }
  | { type: "expired"; at: number };

export const ENDED_MS = 2 * 60 * 1000;
export const TTL_MS = 10 * 60 * 1000;
export const STALE_MS = 60 * 60 * 1000;

export const INITIAL_PROGRESS: QueueProgress = { queues: new Map(), ended: new Map() };

const known = (total: number | undefined) => (typeof total === "number" && total > 0 ? total : null);

const recentlyEnded = (s: QueueProgress, queueId: number, at: number) => {
  const t = s.ended.get(queueId);
  return t !== undefined && at - t < ENDED_MS;
};

const freshEnded = (ended: ReadonlyMap<number, number>, at: number) =>
  new Map([...ended].filter(([, t]) => at - t < ENDED_MS));

function end(s: QueueProgress, queueId: number, at: number, queues: ReadonlyMap<number, Entry>): QueueProgress {
  return { queues, ended: freshEnded(s.ended, at).set(queueId, at) };
}

const withEntry = (s: QueueProgress, e: Entry): QueueProgress => ({ ...s, queues: new Map(s.queues).set(e.queueId, e) });

const without = (queues: ReadonlyMap<number, Entry>, queueId: number) => {
  const next = new Map(queues);
  next.delete(queueId);
  return next;
};

export function massQueueProgressReducer(state: QueueProgress, action: Action): QueueProgress {
  switch (action.type) {
    case "seeded": {
      if (state.queues.has(action.queueId) || recentlyEnded(state, action.queueId, action.at)) return state;
      return withEntry(state, {
        queueId: action.queueId, accountId: action.accountId, total: null, startedAt: action.at, done: false, framed: false,
      });
    }
    case "updated": {
      const { id } = action.frame;
      const prev = state.queues.get(id);
      const total = known(action.frame.total);
      if (!prev) {
        if (recentlyEnded(state, id, action.at)) return state;
        return withEntry(state, { queueId: id, accountId: action.accountId, total, startedAt: action.at, done: false, framed: true });
      }
      if (prev.done) return state;
      const nextTotal = total !== null && total > (prev.total ?? 0) ? total : prev.total;
      if (prev.framed && nextTotal === prev.total) return state;
      return withEntry(state, { ...prev, total: nextTotal, framed: true });
    }
    case "finished": {
      const { id } = action.frame;
      const prev = state.queues.get(id);
      const queues = prev
        ? new Map(state.queues).set(id, {
          ...prev, total: known(action.frame.total) ?? prev.total, done: true, doneAt: prev.doneAt ?? action.at, framed: true,
        })
        : state.queues;
      return end(state, id, action.at, queues);
    }
    case "canceled":
      return end(state, action.queueId, action.at, without(state.queues, action.queueId));
    case "cleared": {
      const { accounts } = action;
      const queues = new Map([...state.queues].filter(([, q]) => accounts !== null && !accounts.includes(q.accountId)));
      return queues.size === state.queues.size ? state : { ...state, queues };
    }
    case "scoped": {
      const queues = new Map([...state.queues].filter(([, q]) => action.accounts.includes(q.accountId)));
      return queues.size === state.queues.size ? state : { ...state, queues };
    }
    case "dismissed":
      return state.queues.get(action.queueId)?.done ? { ...state, queues: without(state.queues, action.queueId) } : state;
    case "expired": {
      const { at } = action;
      const queues = new Map([...state.queues].filter(([, q]) =>
        q.done ? at - (q.doneAt ?? at) < TTL_MS : at - q.startedAt < (q.framed ? STALE_MS : TTL_MS)));
      const ended = freshEnded(state.ended, at);
      if (queues.size === state.queues.size && ended.size === state.ended.size) return state;
      return { queues, ended };
    }
  }
}

export const sendingList = (s: QueueProgress): MassQueueSending[] =>
  [...s.queues.values()].map(({ framed: _framed, ...q }) => q);


export function queueFrameAction(
  env: Record<string, unknown>,
  kind: "chat_queue_update" | "chat_queue_finish",
  scope: readonly string[] | null,
  at: number,
): Action | null {
  const accountId = env.__account_id;
  const f = env[kind] as { id?: unknown; total?: unknown; isCanceled?: unknown } | undefined;
  if (typeof accountId !== "string" || (scope !== null && !scope.includes(accountId)) || typeof f?.id !== "number") return null;
  if (f.isCanceled) return { type: "canceled", queueId: f.id, at };
  const frame: QueueFrame = { id: f.id, total: typeof f.total === "number" ? f.total : undefined };
  return { type: kind === "chat_queue_update" ? "updated" : "finished", frame, accountId, at };
}

export function queueSeedAction(env: Record<string, unknown>, scope: readonly string[] | null, at: number): Action | null {
  const accountId = env.__account_id;
  const id = (env.mass_queue_seed as { id?: unknown } | undefined)?.id;
  if (typeof accountId !== "string" || (scope !== null && !scope.includes(accountId)) || typeof id !== "number") return null;
  return { type: "seeded", queueId: id, accountId, at };
}
