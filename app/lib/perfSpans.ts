export type UpdateKind = "wait.update.modal" | "wait.update.banner" | "wait.update.unreachable" | "wait.update.done";
export type WaitKind = "wait.inbox.grey" | "wait.inbox.loading" | "wait.inbox.down" | "wait.inbox.cached";
export type SpanKind = WaitKind | "wait.inbox.empty" | "chat.open" | "chat.warm" | "model.switch" | UpdateKind;
export type WaitCause = "deadline" | "map_failed" | "stream_down" | "roster" | "answer_failed";
export const WAIT_KINDS: readonly WaitKind[] = ["wait.inbox.grey", "wait.inbox.loading", "wait.inbox.down", "wait.inbox.cached"];

export const CHAT_OPEN_KEY = "chat.open";
export const MODEL_SWITCH_KEY = "model.switch";
export type OpenStart = "press" | "click" | "focus" | "tab" | "link" | "auto";
export type WarmTrigger = "hover" | "focus" | "press";
export type WarmHit = "hit" | "miss" | "partial";
export type WarmedBy = "hover" | "prefetch" | "none";
const WARM_CAP = 50;
export const HOVER_TTL_MS = 30_000;
export const CHECKPOINT_MS = 60_000;

export interface Span {
  opId: string;
  kind: SpanKind;
  accountId: string | null;
  cell?: string | null;
  view: string;
  owner?: string;
  fg0: number;
  checkpointed: boolean;
  falseEmpty: boolean;
  start?: OpenStart;
  cause?: WaitCause;
  warm?: WarmHit;
  warmedBy?: WarmedBy;
}

export interface SpanRow {
  opId: string;
  kind: SpanKind;
  phase: "start" | "waiting" | "done" | "error";
  meta: {
    accountId: string | null; cell?: string | null; start?: OpenStart; cause?: WaitCause; fgMs?: number; empty?: boolean;
    falseEmpty?: boolean; errName?: string; warm?: WarmHit; warmedBy?: WarmedBy; trigger?: WarmTrigger;
  };
}

export interface SpansState {
  open: Readonly<Record<string, Span>>;
  out: readonly SpanRow[];
  warm: readonly { view: string; at: number }[];
}

export type SpanAction =
  | { type: "start"; key: string; kind: SpanKind; view: string; opId: string; accountId: string | null; cell?: string | null; fg: number; start?: OpenStart; cached?: boolean; at?: number }
  | { type: "end"; key: string; opId: string; fg: number; empty?: boolean; errName?: string }
  | {
    type: "visible"; kind?: WaitKind; owner: string; ids: readonly string[]; lost?: readonly string[];
    causes?: Readonly<Record<string, WaitCause>>; opIds: readonly string[]; fg: number;
  }
  | { type: "empty"; owner: string; shown: boolean; opId: string; fg: number; unanswered?: boolean }
  | { type: "abandon"; kind: SpanKind; owner?: string; fg: number }
  | { type: "tick"; fg: number }
  | { type: "falseEmpty"; owner: string; fg: number; unanswered?: boolean }
  | { type: "warm"; view: string; trigger: WarmTrigger; opId: string; accountId: string; at: number };

const isWait = (kind: SpanKind): kind is WaitKind => (WAIT_KINDS as readonly string[]).includes(kind);

export function spansInit(): SpansState {
  return { open: {}, out: [], warm: [] };
}

const fgMs = (span: Span, fg: number) => Math.max(0, fg - span.fg0);

const row = (span: Span, phase: SpanRow["phase"], meta: Omit<SpanRow["meta"], "accountId"> = {}): SpanRow => ({
  opId: span.opId, kind: span.kind, phase,
  meta: {
    accountId: span.accountId, ...(span.cell !== undefined && { cell: span.cell }), ...(span.start && { start: span.start }),
    ...(span.cause && { cause: span.cause }), ...(span.warm && { warm: span.warm, warmedBy: span.warmedBy }), ...meta,
  },
});

const checkpointDue = (span: Span, fg: number) =>
  isWait(span.kind) && !span.checkpointed && fgMs(span, fg) >= CHECKPOINT_MS;

const closing = (span: Span, fg: number, terminal: SpanRow): SpanRow[] =>
  checkpointDue(span, fg) ? [row(span, "waiting", { fgMs: fgMs(span, fg) }), terminal] : [terminal];

const aborted = (span: Span, fg: number) => row(span, "error", { fgMs: fgMs(span, fg), errName: "aborted" });

const without = (open: SpansState["open"], keys: string[]) => {
  const next = { ...open };
  for (const k of keys) delete next[k];
  return next;
};

const emptyKey = (owner: string) => `empty:${owner}`;
const ownsGrey = (open: SpansState["open"], owner: string) =>
  Object.values(open).some((s) => s.kind === "wait.inbox.grey" && s.owner === owner);

function latchEmpty(open: SpansState["open"], owner: string, unanswered = false): SpansState["open"] {
  const span = open[emptyKey(owner)];
  if (!span || span.falseEmpty || !(unanswered || ownsGrey(open, owner))) return open;
  return { ...open, [emptyKey(owner)]: { ...span, falseEmpty: true } };
}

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
    .filter((s) => isWait(s.kind) && !s.checkpointed)
    .map((s) => Math.max(0, CHECKPOINT_MS - fgMs(s, fg)));
  return left.length ? Math.min(...left) : null;
}

function warmOf(hovered: boolean, cached: boolean): Pick<Span, "warm" | "warmedBy"> {
  if (hovered) return { warm: cached ? "hit" : "partial", warmedBy: "hover" };
  return cached ? { warm: "hit", warmedBy: "prefetch" } : { warm: "miss", warmedBy: "none" };
}

export function threadCached(data: unknown): boolean {
  return Array.isArray(data) && data.length > 0;
}

export type SwitchState = "loading" | "painted" | "error";

export function modelSwitchState(
  accountId: string, rowAccountIds: readonly (string | null | undefined)[], listState: string, isError: boolean,
): SwitchState {
  const painted = rowAccountIds.length === 0 ? listState === "empty" : rowAccountIds.every((id) => id === accountId);
  if (painted) return "painted";
  return isError ? "error" : "loading";
}

export function spansReduce(state: SpansState, action: SpanAction): SpansState {
  if (action.type === "warm") {
    const rest = state.warm.filter((w) => w.view !== action.view);
    return {
      open: state.open,
      out: [{ opId: action.opId, kind: "chat.warm", phase: "start", meta: { accountId: action.accountId, trigger: action.trigger } }],
      warm: action.trigger === "press" ? state.warm : [...rest.slice(1 - WARM_CAP), { view: action.view, at: action.at }],
    };
  }
  const opens = action.type === "start" && action.kind === "chat.open";
  const warm = opens ? state.warm.filter((w) => w.view !== action.view) : state.warm;
  return { ...spanStep(state, action), warm: warm.length === state.warm.length ? state.warm : warm };
}

function hoveredRecently(state: SpansState, view: string, at: number | undefined): boolean {
  const w = state.warm.find((x) => x.view === view);
  return !!w && at != null && at - w.at <= HOVER_TTL_MS;
}

function spanStep(state: SpansState, action: Exclude<SpanAction, { type: "warm" }>): Omit<SpansState, "warm"> {
  const { open } = state;
  switch (action.type) {
    case "start": {
      const prev = open[action.key];
      if (prev?.view === action.view) return { open, out: [] };
      const span: Span = {
        opId: action.opId, kind: action.kind, accountId: action.accountId, view: action.view,
        fg0: action.fg, checkpointed: false, falseEmpty: false, ...(action.start && { start: action.start }),
        ...(action.cell !== undefined && { cell: action.cell }),
        ...(action.kind === "chat.open" && warmOf(hoveredRecently(state, action.view, action.at), !!action.cached)),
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
      const kind = action.kind ?? "wait.inbox.grey";
      const key = (id: string) => `${kind}:${id}`;
      const want = new Set(action.ids);
      const lost = new Set(action.lost);
      const gone = Object.entries(open)
        .filter(([, s]) => s.kind === kind && s.owner === action.owner && !want.has(s.view));
      const kept: [string, Span][] = action.ids.flatMap((id) => {
        const s = open[key(id)];
        return s && s.owner !== action.owner ? [[key(id), { ...s, owner: action.owner }]] : [];
      });
      const added: [string, Span][] = action.ids.flatMap((id, i) => open[key(id)] ? [] : [[key(id), {
        opId: action.opIds[i], kind, accountId: id, view: id, owner: action.owner,
        fg0: action.fg, checkpointed: false, falseEmpty: false, ...(action.causes?.[id] && { cause: action.causes[id] }),
      }]]);
      if (gone.length === 0 && added.length === 0 && kept.length === 0) return { open, out: [] };
      const next = { ...without(open, gone.map(([k]) => k)), ...Object.fromEntries([...kept, ...added]) };
      return {
        open: kind === "wait.inbox.grey" ? latchEmpty(next, action.owner) : next,
        out: [
          ...added.map(([, s]) => row(s, "start")),
          ...gone.flatMap(([, s]) => closing(s, action.fg, lost.has(s.view)
            ? row(s, "error", { fgMs: fgMs(s, action.fg), errName: "timeout" })
            : row(s, "done", { fgMs: fgMs(s, action.fg) }))),
        ],
      };
    }
    case "empty": {
      const key = emptyKey(action.owner);
      const prev = open[key];
      if (!action.shown) {
        if (!prev) return { open, out: [] };
        return { open: without(open, [key]), out: [row(prev, "done", { fgMs: fgMs(prev, action.fg), falseEmpty: prev.falseEmpty })] };
      }
      if (prev) return { open, out: [] };
      const falseEmpty = !!action.unanswered || ownsGrey(open, action.owner);
      const span: Span = {
        opId: action.opId, kind: "wait.inbox.empty", accountId: null, view: action.owner, owner: action.owner,
        fg0: action.fg, checkpointed: false, falseEmpty,
      };
      return { open: { ...open, [key]: span }, out: [row(span, "start", { falseEmpty })] };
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
      const base = action.type === "falseEmpty" ? latchEmpty(open, action.owner, action.unanswered) : open;
      const due = Object.entries(base).filter(([, s]) => action.type === "tick"
        ? checkpointDue(s, action.fg)
        : s.kind === "wait.inbox.grey" && s.owner === action.owner && !s.falseEmpty);
      if (due.length === 0) return { open: base, out: [] };
      const flag = action.type === "tick" ? { checkpointed: true } : { falseEmpty: true };
      return {
        open: { ...base, ...Object.fromEntries(due.map(([k, s]) => [k, { ...s, ...flag }])) },
        out: due.map(([, s]) => row(s, "waiting", action.type === "tick"
          ? { fgMs: fgMs(s, action.fg) }
          : { fgMs: fgMs(s, action.fg), falseEmpty: true })),
      };
    }
  }
}

export type CreatorOutcome = "rows" | "empty" | "cached" | "grey" | "down";

export interface CreatorView {
  down: boolean; grey: boolean; loading: boolean; settling: boolean; hasRows: boolean; live: boolean;
}

export function creatorCached(v: Omit<CreatorView, "settling">): boolean {
  return !v.down && v.hasRows && (v.grey || v.loading || !v.live);
}

export function creatorOutcome(v: CreatorView): CreatorOutcome | null {
  if (v.down) return "down";
  if (v.loading || v.settling) return null;
  if (v.grey || !v.live) return creatorCached(v) ? "cached" : "grey";
  return v.hasRows ? "rows" : "empty";
}

export function waitCauses(ids: Iterable<string>, found: ReadonlyMap<string, WaitCause>): Record<string, WaitCause> {
  return Object.fromEntries([...ids].flatMap((id) => {
    const cause = found.get(id);
    return cause ? [[id, cause]] : [];
  }));
}

export interface InboxCreator { accountId: string; outcome: CreatorOutcome | null; cell?: string }
export interface InboxLoad { key: string; fg0: number; done: readonly string[]; fetching: boolean }
export interface CreatorRow { accountId: string; outcome: CreatorOutcome; fgMs: number; cell?: string }

export function inboxLoadStep(
  load: InboxLoad | null, key: string, creators: readonly InboxCreator[] | null, fetching: boolean, fg: number,
): { load: InboxLoad | null; out: CreatorRow[] } {
  if (!creators) return { load, out: [] };
  const base: Omit<InboxLoad, "fetching"> = !load || load.key !== key || (fetching && !load.fetching) ? { key, fg0: fg, done: [] } : load;
  const out = creators.flatMap((c) => c.outcome && !base.done.includes(c.accountId)
    ? [{ accountId: c.accountId, outcome: c.outcome, fgMs: Math.max(0, fg - base.fg0), ...(c.cell && { cell: c.cell }) }]
    : []);
  return { load: { ...base, fetching, done: [...base.done, ...out.map((r) => r.accountId)] }, out };
}
