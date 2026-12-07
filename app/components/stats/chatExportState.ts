import type { ChatExportRow } from "@/hooks/useStats";
import type { FanId } from "@/lib/fanId";

export const MAX_PICKS = 50;
export const PAGE_SIZE = 50;
export type RankedRow = ChatExportRow & { rank: number };

export type ExportRun =
  | { phase: "idle" }
  | { phase: "pulling"; settled: number; need: number; total: number; current: string }
  | { phase: "running"; done: number; total: number; current: string }
  | { phase: "done"; exported: number; partial: number; skipped: string[] };

export interface ChatExportState {
  scope: string;
  minText: string;
  maxText: string;
  range: { min: number; max: number };
  rangeError: string | null;
  offset: number;
  open: FanId | null;
  picks: RankedRow[];
  run: ExportRun;
}

export type Action =
  | { type: "edit"; field: "minText" | "maxText"; value: string }
  | { type: "apply" }
  | { type: "page"; offset: number }
  | { type: "creator"; id: string }
  | { type: "toggleOpen"; fanId: FanId; creator: string }
  | { type: "togglePick"; row: RankedRow; creator: string }
  | { type: "pickAll"; rows: RankedRow[]; creator: string }
  | { type: "clearPicks" }
  | { type: "runStart"; total: number; need: number }
  | { type: "runPulling"; settled: number; current: string }
  | { type: "runStep"; done: number; current: string }
  | { type: "runDone"; exported: number; partial: number; skipped: string[] }
  | { type: "runDismiss" };

export const INITIAL_STATE: ChatExportState = {
  scope: "",
  minText: "10",
  maxText: "500",
  range: { min: 1000, max: 50000 },
  rangeError: null,
  offset: 0,
  open: null,
  picks: [],
  run: { phase: "idle" },
};

export function dollarsToCents(text: string): number | null {
  const t = text.trim().replace(/^\$/, "");
  if (!/^\d+(\.\d{1,2})?$/.test(t)) return null;
  return Math.round(Number(t) * 100);
}

const same = (a: FanId, b: FanId) => String(a) === String(b);
const picked = (s: ChatExportState, fanId: FanId) => s.picks.some((r) => same(r.fan_id, fanId));
export const isPicked = (s: ChatExportState, creator: string, fanId: FanId) => s.scope === creator && picked(s, fanId);
export const openFan = (s: ChatExportState, creator: string) => (s.scope === creator ? s.open : null);
export const isRunning = (s: ChatExportState) => s.run.phase === "pulling" || s.run.phase === "running";

function adopt(s: ChatExportState, creator: string): ChatExportState {
  return s.scope === creator ? s : { ...s, scope: creator, open: null, picks: [] };
}

export function chatExportReducer(state: ChatExportState, action: Action): ChatExportState {
  switch (action.type) {
    case "edit":
      return { ...state, [action.field]: action.value };
    case "apply": {
      const min = dollarsToCents(state.minText);
      const max = dollarsToCents(state.maxText);
      if (min === null || max === null) return { ...state, rangeError: "Enter amounts, like 10 or 500" };
      if (max < min) return { ...state, rangeError: "Max must be at least min" };
      if (min === state.range.min && max === state.range.max) return state.rangeError ? { ...state, rangeError: null } : state;
      return { ...state, range: { min, max }, rangeError: null, offset: 0, open: null, picks: isRunning(state) ? state.picks : [] };
    }
    case "page":
      return { ...state, offset: Math.max(0, action.offset), open: null };
    case "creator":
      return isRunning(state) ? state
        : { ...INITIAL_STATE, scope: action.id, minText: state.minText, maxText: state.maxText, range: state.range };
    case "toggleOpen": {
      if (isRunning(state) && state.scope !== action.creator) return state;
      const base = adopt(state, action.creator);
      return { ...base, open: base.open !== null && same(base.open, action.fanId) ? null : action.fanId };
    }
    case "togglePick": {
      if (isRunning(state)) return state;
      const base = adopt(state, action.creator);
      if (picked(base, action.row.fan_id)) {
        return { ...base, picks: base.picks.filter((r) => !same(r.fan_id, action.row.fan_id)) };
      }
      if (base.picks.length >= MAX_PICKS) return base;
      return { ...base, picks: [...base.picks, action.row] };
    }
    case "pickAll": {
      if (isRunning(state)) return state;
      const base = adopt(state, action.creator);
      const fresh = action.rows.filter((r) => !picked(base, r.fan_id));
      const room = MAX_PICKS - base.picks.length;
      if (!fresh.length || room <= 0) return base;
      return { ...base, picks: [...base.picks, ...fresh.slice(0, room)] };
    }
    case "clearPicks":
      return isRunning(state) || !state.picks.length ? state : { ...state, picks: [] };
    case "runStart":
      if (isRunning(state)) return state;
      return {
        ...state,
        run: action.need > 0
          ? { phase: "pulling", settled: 0, need: action.need, total: action.total, current: "" }
          : { phase: "running", done: 0, total: action.total, current: "" },
      };
    case "runPulling":
      return state.run.phase === "pulling"
        ? { ...state, run: { ...state.run, settled: action.settled, current: action.current } } : state;
    case "runStep":
      return state.run.phase === "pulling" || state.run.phase === "running"
        ? { ...state, run: { phase: "running", done: action.done, total: state.run.total, current: action.current } } : state;
    case "runDone":
      return isRunning(state)
        ? { ...state, run: { phase: "done", exported: action.exported, partial: action.partial, skipped: action.skipped } }
        : state;
    case "runDismiss":
      return isRunning(state) ? state : { ...state, run: { phase: "idle" } };
  }
}

export function canExport(s: ChatExportState, creator: string): boolean {
  return !isRunning(s) && s.scope === creator && s.picks.length > 0 && s.picks.length <= MAX_PICKS;
}

export function runText(run: ExportRun): string | null {
  switch (run.phase) {
    case "idle":
      return null;
    case "pulling":
      return `Pulling full chats ${run.settled} of ${run.need}${run.current ? ` · ${run.current}` : ""}…`;
    case "running":
      return `Exporting ${run.done + 1} of ${run.total}${run.current ? ` · ${run.current}` : ""}…`;
    case "done": {
      const head = run.exported
        ? `Exported ${run.exported} chat${run.exported === 1 ? "" : "s"}${run.partial ? ` · ${run.partial} with partial history` : ""}`
        : "No chats exported";
      return run.skipped.length ? `${head} · skipped ${run.skipped.length}: ${run.skipped.join(", ")}` : head;
    }
  }
}
