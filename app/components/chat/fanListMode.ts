import type { ActiveChip } from "./FanListFilters";

export interface FanListMode {
  chip: ActiveChip;
  aiRequested: boolean;
  picks: ReadonlySet<string> | null;
  scope: string;
}

export type Action =
  | { type: "pickChip"; chip: ActiveChip }
  | { type: "chipShown"; chip: ActiveChip }
  | { type: "toggleAi" }
  | { type: "aiChipHidden" }
  | { type: "scopeChanged"; scope: string }
  | { type: "selectStart" }
  | { type: "togglePick"; key: string }
  | { type: "setPicks"; keys: readonly string[] }
  | { type: "selectDone" };

export const initialFanListMode = (scope: string): FanListMode => ({
  chip: { kind: "builtin", key: "all" }, aiRequested: false, picks: null, scope,
});

export function fanListModeReducer(state: FanListMode, action: Action): FanListMode {
  switch (action.type) {
    case "pickChip":
      return { ...state, chip: action.chip, aiRequested: false };
    case "chipShown":
      return action.chip === state.chip ? state : { ...state, chip: action.chip };
    case "toggleAi":
      return state.aiRequested ? { ...state, aiRequested: false } : { ...state, aiRequested: true, picks: null };
    case "aiChipHidden":
      return state.aiRequested ? { ...state, aiRequested: false } : state;
    case "scopeChanged":
      return action.scope === state.scope ? state : { ...state, scope: action.scope, aiRequested: false };
    case "selectStart":
      return { ...state, picks: new Set() };
    case "togglePick": {
      const next = new Set(state.picks);
      if (!next.delete(action.key)) next.add(action.key);
      return { ...state, picks: next };
    }
    case "setPicks":
      return { ...state, picks: new Set(action.keys) };
    case "selectDone":
      return { ...state, picks: null };
  }
}

export const aiRepliesShown = (state: FanListMode, hasFullAi: boolean) => state.aiRequested && hasFullAi;
