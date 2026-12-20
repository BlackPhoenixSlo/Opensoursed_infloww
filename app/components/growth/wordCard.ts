export interface WordCardState {
  hover: boolean;
  focus: boolean;
  tapped: boolean;
  pointer: string;
}

export type Action =
  | { type: "enter" }
  | { type: "leave" }
  | { type: "down"; pointerType: string }
  | { type: "focus" }
  | { type: "blur" }
  | { type: "click" }
  | { type: "pick" }
  | { type: "dismiss" };

export const CLOSED: WordCardState = { hover: false, focus: false, tapped: false, pointer: "" };

export const isOpen = (s: WordCardState) => s.hover || s.focus || s.tapped;

const patch = (s: WordCardState, p: Partial<WordCardState>): WordCardState =>
  (Object.keys(p) as (keyof WordCardState)[]).every((k) => s[k] === p[k]) ? s : { ...s, ...p };

export function wordCardReducer(state: WordCardState, action: Action): WordCardState {
  switch (action.type) {
    case "enter":
      return patch(state, { hover: true });
    case "leave":
      return patch(state, { hover: false });
    case "down":
      return patch(state, { pointer: action.pointerType });
    case "focus":
      return state.pointer === "mouse" ? state : patch(state, { focus: true });
    case "blur":
      return patch(state, { focus: false, pointer: "" });
    case "click":
      if (state.pointer !== "touch" && state.pointer !== "pen") return patch(state, { pointer: "" });
      return state.tapped ? CLOSED : patch(state, { tapped: true, pointer: "" });
    case "pick":
      return patch(state, { tapped: false, pointer: "" });
    case "dismiss":
      return isOpen(state) ? CLOSED : state;
  }
}
