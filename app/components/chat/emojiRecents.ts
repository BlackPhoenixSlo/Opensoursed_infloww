import { parseJSON } from "@/lib/persist";
import { createStoredValue, readStored } from "@/lib/storageSync";
import { QUICK_EMOJIS } from "./emojiData";

const LS_RECENTS_KEY = "chatterly:emoji_recents";
const MAX_RECENTS = 24;
const NONE: string[] = [];

function decodeRecents(raw: string | null): string[] {
  const arr = parseJSON<unknown>(raw);
  return Array.isArray(arr) ? arr.slice(0, MAX_RECENTS).filter((s) => typeof s === "string") : NONE;
}

const stored = createStoredValue<string[]>(LS_RECENTS_KEY, "chatterly:emoji_recents:changed", NONE, decodeRecents, (v) => JSON.stringify(v));
const { read: loadRecents } = stored;
const useRecents = () => stored.use()[0];

function pushRecent(emoji: string) {
  stored.set([emoji, ...decodeRecents(readStored(LS_RECENTS_KEY)).filter((e) => e !== emoji)].slice(0, MAX_RECENTS));
}

function buildQuickRow(recents: string[], slots: number): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const e of recents) {
    if (out.length >= slots) break;
    if (seen.has(e)) continue;
    seen.add(e);
    out.push(e);
  }
  for (const e of QUICK_EMOJIS) {
    if (out.length >= slots) break;
    if (seen.has(e)) continue;
    seen.add(e);
    out.push(e);
  }
  return out;
}

export { LS_RECENTS_KEY, buildQuickRow, loadRecents, pushRecent, useRecents };
