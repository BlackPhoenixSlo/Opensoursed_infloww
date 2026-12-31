import { ALL_ENTRIES, CATEGORIES } from "./emojiData";

export const EMOJI_PANEL_SIZE = { width: 384, height: 400 } as const;

export interface PickerState {
  tab: string;
  search: string;
}

export type PickerAction =
  | { type: "tabSet"; tab: string }
  | { type: "searchSet"; search: string };

export const initialPickerState: PickerState = {
  tab: CATEGORIES[0].id,
  search: "",
};

export function emojiPickerReducer(state: PickerState, action: PickerAction): PickerState {
  switch (action.type) {
    case "tabSet":
      return { ...state, tab: action.tab };
    case "searchSet":
      return { ...state, search: action.search };
  }
}

export function liveTab(tab: string, recents: readonly string[], favourites: readonly string[]): string {
  const empty = (tab === "favourites" && !favourites.length) || (tab === "recents" && !recents.length);
  return empty ? initialPickerState.tab : tab;
}

export function tabEmojis(tab: string, recents: readonly string[], favourites: readonly string[]): readonly string[] {
  const activeCategory = CATEGORIES.find((c) => c.id === tab) ?? CATEGORIES[0];
  return tab === "favourites" && favourites.length > 0 ? favourites
    : tab === "recents" && recents.length > 0 ? recents
      : activeCategory.items.map(([e]) => e);
}

export function filterEmojis(search: string): string[] {
  const q = search.trim().toLowerCase();
  if (!q) return [];
  return [...new Set(ALL_ENTRIES
    .filter(([e, kws]) => e.includes(q) || kws.some((k) => k.toLowerCase().includes(q)))
    .map(([e]) => e))];
}
