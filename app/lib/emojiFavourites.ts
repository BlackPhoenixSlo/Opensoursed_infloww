import { parseJSON } from "@/lib/persist";
import { createStoredValue } from "@/lib/storageSync";

export const LS_FAVOURITES_KEY = "chatterly:emoji_favourites";
export const MAX_FAVOURITES = 40;

function decode(raw: string | null): string[] | null {
  if (raw === null) return null;
  const arr = parseJSON<unknown>(raw);
  return Array.isArray(arr) ? [...new Set(arr.filter((s): s is string => typeof s === "string"))].slice(0, MAX_FAVOURITES) : [];
}

const stored = createStoredValue<string[] | null>(
  LS_FAVOURITES_KEY, "chatterly:emoji_favourites:changed", null, decode, (v) => v && JSON.stringify(v),
);

export const useFavourites = () => stored.use()[0];
export const loadFavourites = () => stored.read();
export const saveFavourites = (list: string[]) => stored.set(list);
