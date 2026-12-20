import type { EditableKind } from "@/hooks/useGrowth";

export const MAX_SHARE_LINKS = 100;

export interface ShareModalState {
  name: string;
  picked: number[];
  earnings: boolean;
  search: string;
  err: string | null;
}

export type ShareModalAction =
  | { type: "setName"; value: string }
  | { type: "toggleLink"; id: number; checked: boolean }
  | { type: "setEarnings"; value: boolean }
  | { type: "setSearch"; value: string }
  | { type: "setError"; value: string | null };

export const INITIAL_SHARE_MODAL_STATE: ShareModalState = {
  name: "",
  picked: [],
  earnings: false,
  search: "",
  err: null,
};

export function shareModalReducer(state: ShareModalState, action: ShareModalAction): ShareModalState {
  switch (action.type) {
    case "setName":
      return { ...state, name: action.value, err: null };
    case "toggleLink": {
      if (action.checked) {
        if (state.picked.includes(action.id) || state.picked.length >= MAX_SHARE_LINKS) return state;
        return { ...state, picked: [...state.picked, action.id], err: null };
      }
      return { ...state, picked: state.picked.filter((x) => x !== action.id), err: null };
    }
    case "setEarnings":
      return { ...state, earnings: action.value };
    case "setSearch":
      return { ...state, search: action.value };
    case "setError":
      return { ...state, err: action.value };
  }
}

export function validateShareModal(state: ShareModalState): string | null {
  if (!state.name.trim()) return "This is a required field";
  if (state.picked.length === 0) return "Pick at least one link";
  return null;
}

export function buildSharePayload(state: ShareModalState, kind: EditableKind): {
  kind: EditableKind;
  name: string;
  of_ids: number[];
  include_earnings: boolean;
} {
  return {
    kind,
    name: state.name.trim(),
    of_ids: state.picked,
    include_earnings: state.earnings,
  };
}

export function displayedMetricsSummary(kind: EditableKind, includeEarnings: boolean): string {
  const base = kind === "trial" ? "Claims & clicks" : "Clicks & subscribers";
  return includeEarnings ? `${base} + Earnings` : base;
}

export function filterSharesByName<T extends { name: string }>(shares: T[], query: string): T[] {
  const needle = query.trim().toLowerCase();
  return needle ? shares.filter((s) => s.name.toLowerCase().includes(needle)) : shares;
}

export function linkCountLabel(count: number): string {
  return count === 1 ? "1 link" : `${count} links`;
}
