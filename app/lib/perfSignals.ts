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

export interface SlowState { counts: Record<string, number>; seen: number[] }

export type SlowAction = { type: "entry"; id: number; name: string; duration: number } | { type: "drain" };

export function slowInit(): SlowState {
  return { counts: {}, seen: [] };
}

export function slowReduce(state: SlowState, action: SlowAction): SlowState {
  switch (action.type) {
    case "drain":
      return { counts: {}, seen: state.seen };
    case "entry": {
      if (action.duration < SLOW_MS || !(action.id > 0) || state.seen.includes(action.id)) return state;
      return {
        counts: { ...state.counts, [action.name]: (state.counts[action.name] ?? 0) + 1 },
        seen: [...state.seen, action.id].slice(-SEEN_MAX),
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
    case "IMG": return "img";
    case "DIALOG": return "dialog";
    case "OPTION": return "option";
    case "TR": return "row";
    case "SELECT": return (el as HTMLSelectElement).multiple || (el as HTMLSelectElement).size > 1 ? "listbox" : "combobox";
    case "INPUT": return INPUT_ROLE[(el.getAttribute("type") ?? "").toLowerCase()];
  }
  return undefined;
}

export function slowName(target: Node | null): string {
  let el: Element | null = target instanceof Element ? target : target?.parentElement ?? null;
  for (let depth = 0; el && depth < 12; depth++, el = el.parentElement) {
    for (const v of [el.getAttribute("data-track"), el.getAttribute("role")?.split(" ")[0], implicitRole(el)]) {
      if (v && NAMES.has(v)) return v;
    }
  }
  return "";
}
