import { perfRoute } from "./perfKinds";
import REGISTRY from "./perfKinds.json";

export interface FgState { fgMs: number; since: number | null }

export type FgAction = { type: "visible"; at: number } | { type: "hidden"; at: number };

export function fgInit(visible: boolean, at: number): FgState {
  return { fgMs: 0, since: visible ? at : null };
}

export function fgReduce(state: FgState, action: FgAction): FgState {
  switch (action.type) {
    case "visible":
      return state.since == null ? { ...state, since: action.at } : state;
    case "hidden":
      return state.since == null ? state : { fgMs: fgMsAt(state, action.at), since: null };
  }
}

export function fgMsAt(state: FgState, at: number): number {
  return state.since == null ? state.fgMs : state.fgMs + Math.max(0, at - state.since);
}

export const SLOW_MS = 200;
const SEEN_MAX = 64;

export interface SlowBucket {
  name: string;
  count: number;
  maxMs: number;
  maxInputMs?: number;
  maxProcMs?: number;
  route?: string;
}

export interface SlowState {
  counts: Record<string, number>;
  buckets: Record<string, SlowBucket>;
  seen: number[];
  seenBucket: Record<number, string>;
}

export type SlowAction =
  | { type: "entry"; id: number; name: string; duration: number; inputMs?: number; procMs?: number; route?: string }
  | { type: "drain" };

const round1 = (ms: number) => Math.round(ms * 10) / 10;
const maxOpt = (a: number | undefined, b: number | undefined): number | undefined =>
  b == null ? a : a == null ? round1(b) : Math.max(a, round1(b));

export function slowInit(): SlowState {
  return { counts: {}, buckets: {}, seen: [], seenBucket: {} };
}

export function slowReduce(state: SlowState, action: SlowAction): SlowState {
  switch (action.type) {
    case "drain":
      return { counts: {}, buckets: {}, seen: state.seen, seenBucket: {} };
    case "entry": {
      if (action.duration < SLOW_MS || !(action.id > 0)) return state;
      const dur = round1(action.duration);
      if (state.seen.includes(action.id)) {
        const key = state.seenBucket[action.id];
        const prev = key ? state.buckets[key] : undefined;
        if (!prev) return state;
        const nextMax = Math.max(prev.maxMs, dur);
        const nextInput = maxOpt(prev.maxInputMs, action.inputMs);
        const nextProc = maxOpt(prev.maxProcMs, action.procMs);
        if (nextMax === prev.maxMs && nextInput === prev.maxInputMs && nextProc === prev.maxProcMs) return state;
        const updated: SlowBucket = {
          ...prev,
          maxMs: nextMax,
          ...(nextInput != null ? { maxInputMs: nextInput } : {}),
          ...(nextProc != null ? { maxProcMs: nextProc } : {}),
        };
        return { ...state, buckets: { ...state.buckets, [key]: updated } };
      }
      const route = action.route ? perfRoute(action.route) ?? undefined : undefined;
      const key = route ? `${action.name}\0${route}` : action.name;
      const prev = state.buckets[key];
      const maxInputMs = maxOpt(prev?.maxInputMs, action.inputMs);
      const maxProcMs = maxOpt(prev?.maxProcMs, action.procMs);
      const bucket: SlowBucket = {
        name: action.name,
        count: (prev?.count ?? 0) + 1,
        maxMs: prev ? Math.max(prev.maxMs, dur) : dur,
        ...(maxInputMs != null ? { maxInputMs } : {}),
        ...(maxProcMs != null ? { maxProcMs } : {}),
        ...(route ? { route } : {}),
      };
      const seen = [...state.seen, action.id].slice(-SEEN_MAX);
      const seenBucket = { ...state.seenBucket, [action.id]: key };
      if (state.seen.length >= SEEN_MAX) delete seenBucket[state.seen[0]];
      return {
        counts: { ...state.counts, [action.name]: (state.counts[action.name] ?? 0) + 1 },
        buckets: { ...state.buckets, [key]: bucket },
        seen,
        seenBucket,
      };
    }
  }
}

const KINDS: Record<string, Record<string, unknown> | undefined> = REGISTRY.kinds;
const NAMES = new Set((KINDS["interaction.slow"]?.name as string[] | undefined) ?? []);
const INPUT_ROLE: Record<string, string> = {
  "": "textbox", text: "textbox", email: "textbox", tel: "textbox", url: "textbox", search: "searchbox",
  checkbox: "checkbox", radio: "radio", range: "slider", number: "spinbutton",
  button: "button", submit: "button", reset: "button", image: "button",
};

function implicitRole(el: Element): string | undefined {
  switch (el.tagName) {
    case "BUTTON": case "SUMMARY": return "button";
    case "A": return el.hasAttribute("href") ? "link" : undefined;
    case "TEXTAREA": return "textbox";
    case "IMG": return el.getAttribute("aria-hidden") === "true" || el.getAttribute("alt") === "" ? undefined : "img";
    case "DIALOG": return "dialog";
    case "OPTION": return "option";
    case "TR": return "row";
    case "SELECT": return (el as HTMLSelectElement).multiple || (el as HTMLSelectElement).size > 1 ? "listbox" : "combobox";
    case "INPUT": return INPUT_ROLE[(el.getAttribute("type") ?? "").toLowerCase()];
  }
  return undefined;
}

export function slowName(target: Node | null): string {
  const start: Element | null = target instanceof Element ? target : target?.parentElement ?? null;
  let el: Element | null = start;
  for (let depth = 0; el && depth < 20; depth++, el = el.parentElement) {
    for (const v of [el.getAttribute("data-track"), el.getAttribute("role")?.split(" ")[0], implicitRole(el)]) {
      if (v && NAMES.has(v)) return v;
    }
    if (el.tagName === "LABEL") {
      const ctrl = (el as HTMLLabelElement).control;
      if (ctrl) {
        const ctrlName = implicitRole(ctrl) ?? ctrl.getAttribute("role")?.split(" ")[0];
        if (ctrlName && NAMES.has(ctrlName)) return ctrlName;
      }
    }
  }
  const tracked = start?.closest("[data-track]")?.getAttribute("data-track");
  return tracked && NAMES.has(tracked) ? tracked : "";
}
