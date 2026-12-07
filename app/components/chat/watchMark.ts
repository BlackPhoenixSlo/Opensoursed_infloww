import type { CreatorWatch } from "@/hooks/useRosterCounts";

export const NOBODY_WATCHING_AFTER_MS = 5 * 60_000;

export interface WatchMark { nobody: boolean; noChatter: boolean }

export const NO_MARK: WatchMark = { nobody: false, noChatter: false };

export function watchMark(w: CreatorWatch | undefined, now: number | undefined): WatchMark {
  if (!w) return NO_MARK;
  const nobody = w.state === "none" && w.waiting_since != null && now != null
    && now - w.waiting_since >= NOBODY_WATCHING_AFTER_MS;
  return nobody || w.no_chatter ? { nobody, noChatter: !!w.no_chatter } : NO_MARK;
}

export const NOBODY_TITLE = "No inbox connected: nobody has this Creator open and fans have waited 5+ min";
export const NO_CHATTER_TITLE = "No chatter has access: fans wrote in the last 24 h but no chatter is granted this Creator";
