export type SpanKind = "wait.inbox.grey" | "chat.open";

export const CHAT_OPEN_KEY = "chat.open";
export type OpenStart = "press" | "click";
export const CHECKPOINT_MS = 60_000;

export interface Span {
  opId: string;
  kind: SpanKind;
  accountId: string | null;
  view: string;
  owner?: string;
  fg0: number;
  checkpointed: boolean;
  falseEmpty: boolean;
  start?: OpenStart;
}

export interface SpanRow {
  opId: string;
  kind: SpanKind;
  phase: "start" | "waiting" | "done" | "error";
  meta: { accountId: string | null; start?: OpenStart; fgMs?: number; empty?: boolean; falseEmpty?: true; errName?: string };
}

export interface SpansState {
  open: Readonly<Record<string, Span>>;
  out: readonly SpanRow[];
}

export type SpanAction =
  | { type: "start"; key: string; kind: SpanKind; view: string; opId: string; accountId: string | null; fg: number; start?: OpenStart }
  | { type: "end"; key: string; opId: string; fg: number; empty?: boolean; errName?: string }
  | { type: "visible"; owner: string; ids: readonly string[]; lost?: readonly string[]; opIds: readonly string[]; fg: number }
  | { type: "abandon"; kind: SpanKind; owner?: string; fg: number }
  | { type: "tick"; fg: number }
  | { type: "falseEmpty"; owner: string; fg: number };

const greyKey = (accountId: string) => `grey:${accountId}`;

export function spansInit(): SpansState {
  return { open: {}, out: [] };
}

const fgMs = (span: Span, fg: number) => Math.max(0, fg - span.fg0);

const row = (span: Span, phase: SpanRow["phase"], meta: Omit<SpanRow["meta"], "accountId"> = {}): SpanRow => ({
  opId: span.opId, kind: span.kind, phase,
  meta: { accountId: span.accountId, ...(span.start && { start: span.start }), ...meta },
});

const checkpointDue = (span: Span, fg: number) =>
  span.kind === "wait.inbox.grey" && !span.checkpointed && fgMs(span, fg) >= CHECKPOINT_MS;

const closing = (span: Span, fg: number, terminal: SpanRow): SpanRow[] =>
  checkpointDue(span, fg) ? [row(span, "waiting", { fgMs: fgMs(span, fg) }), terminal] : [terminal];

const aborted = (span: Span, fg: number) => row(span, "error", { fgMs: fgMs(span, fg), errName: "aborted" });

const without = (open: SpansState["open"], keys: string[]) => {
  const next = { ...open };
  for (const k of keys) delete next[k];
  return next;
};

export function chatOpenOf(state: SpansState, view: string): string | null {
  const span = state.open[CHAT_OPEN_KEY];
  return span?.view === view ? span.opId : null;
}

export type ThreadState = "loading" | "painted" | "empty" | "error";

export interface ThreadView { hasRealHistory: boolean; count: number; isLoading: boolean; isError: boolean; fetchSettled: boolean }

export function chatOpenState(t: ThreadView): ThreadState {
  if (t.hasRealHistory) return "painted";
  if (t.isLoading) return "loading";
  if (t.isError) return "error";
  if (!t.fetchSettled) return "loading";
  return t.count > 0 ? "painted" : "empty";
}

export function nextCheckpointIn(state: SpansState, fg: number): number | null {
  const left = Object.values(state.open)
    .filter((s) => s.kind === "wait.inbox.grey" && !s.checkpointed)
    .map((s) => Math.max(0, CHECKPOINT_MS - fgMs(s, fg)));
  return left.length ? Math.min(...left) : null;
}

export function spansReduce(state: SpansState, action: SpanAction): SpansState {
  const { open } = state;
  switch (action.type) {
    case "start": {
      const prev = open[action.key];
      if (prev?.view === action.view) return { open, out: [] };
      const span: Span = {
        opId: action.opId, kind: action.kind, accountId: action.accountId, view: action.view,
        fg0: action.fg, checkpointed: false, falseEmpty: false, ...(action.start && { start: action.start }),
      };
      return {
        open: { ...open, [action.key]: span },
        out: [...(prev ? [aborted(prev, action.fg)] : []), row(span, "start")],
      };
    }
    case "end": {
      const span = open[action.key];
      if (!span || span.opId !== action.opId) return { open, out: [] };
      const ms = fgMs(span, action.fg);
      const end = action.errName != null
        ? row(span, "error", { fgMs: ms, errName: action.errName })
        : row(span, "done", span.kind === "chat.open" ? { fgMs: ms, empty: !!action.empty } : { fgMs: ms });
      return { open: without(open, [action.key]), out: closing(span, action.fg, end) };
    }
    case "visible": {
      const want = new Set(action.ids);
      const lost = new Set(action.lost);
      const gone = Object.entries(open)
        .filter(([, s]) => s.kind === "wait.inbox.grey" && s.owner === action.owner && !want.has(s.view));
      const kept: [string, Span][] = action.ids.flatMap((id) => {
        const s = open[greyKey(id)];
        return s && s.owner !== action.owner ? [[greyKey(id), { ...s, owner: action.owner }]] : [];
      });
      const added: [string, Span][] = action.ids.flatMap((id, i) => open[greyKey(id)] ? [] : [[greyKey(id), {
        opId: action.opIds[i], kind: "wait.inbox.grey", accountId: id, view: id, owner: action.owner,
        fg0: action.fg, checkpointed: false, falseEmpty: false,
      }]]);
      if (gone.length === 0 && added.length === 0 && kept.length === 0) return { open, out: [] };
      return {
        open: { ...without(open, gone.map(([k]) => k)), ...Object.fromEntries([...kept, ...added]) },
        out: [
          ...added.map(([, s]) => row(s, "start")),
          ...gone.flatMap(([, s]) => closing(s, action.fg, lost.has(s.view)
            ? row(s, "error", { fgMs: fgMs(s, action.fg), errName: "timeout" })
            : row(s, "done", { fgMs: fgMs(s, action.fg) }))),
        ],
      };
    }
    case "abandon": {
      const gone = Object.entries(open)
        .filter(([, s]) => s.kind === action.kind && (action.owner == null || s.owner === action.owner));
      if (gone.length === 0) return { open, out: [] };
      return {
        open: without(open, gone.map(([k]) => k)),
        out: gone.flatMap(([, s]) => closing(s, action.fg, aborted(s, action.fg))),
      };
    }
    case "tick":
    case "falseEmpty": {
      const due = Object.entries(open).filter(([, s]) => s.kind === "wait.inbox.grey" && (action.type === "tick"
        ? checkpointDue(s, action.fg)
        : s.owner === action.owner && !s.falseEmpty));
      if (due.length === 0) return { open, out: [] };
      const flag = action.type === "tick" ? { checkpointed: true } : { falseEmpty: true };
      return {
        open: { ...open, ...Object.fromEntries(due.map(([k, s]) => [k, { ...s, ...flag }])) },
        out: due.map(([, s]) => row(s, "waiting", action.type === "tick"
          ? { fgMs: fgMs(s, action.fg) }
          : { fgMs: fgMs(s, action.fg), falseEmpty: true })),
      };
    }
  }
}
