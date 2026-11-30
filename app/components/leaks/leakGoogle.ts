import type { BlurMode } from "@/hooks/useBlurMode";

import type { Tile } from "./leakPreview";

export type GoogleTab = "all" | "images" | "videos";
export const GOOGLE_TABS: { value: GoogleTab; label: string }[] = [
  { value: "all", label: "All" }, { value: "images", label: "Images" }, { value: "videos", label: "Videos" },
];

export type GoogleState = { all: boolean; flips: Record<string, boolean>; tab: GoogleTab; query: string; typed: boolean; seed: string; blur: BlurMode };
export type GoogleAction =
  | { type: "revealAll" }
  | { type: "flip"; key: string }
  | { type: "tab"; tab: GoogleTab }
  | { type: "query"; query: string }
  | { type: "sync"; query: string; blur: BlurMode };

export const googleStart = (query: string, blur: BlurMode = "off"): GoogleState => ({ all: blur === "off", flips: {}, tab: "all", query, typed: false, seed: query, blur });

export const isRevealed = (s: Pick<GoogleState, "all" | "flips">, key: string): boolean => s.flips[key] ?? s.all;

export function googleReducer(s: GoogleState, a: GoogleAction): GoogleState {
  switch (a.type) {
    case "revealAll": return { ...s, all: !s.all, flips: {} };
    case "flip": return { ...s, flips: { ...s.flips, [a.key]: !isRevealed(s, a.key) } };
    case "tab": return { ...s, tab: a.tab };
    case "query": return { ...s, query: a.query, typed: true };
    case "sync": {
      if (s.seed === a.query && s.blur === a.blur) return s;
      const next = { ...s, seed: a.query, blur: a.blur, query: s.typed ? s.query : a.query };
      return s.blur === a.blur ? next : { ...next, all: a.blur === "off", flips: {} };
    }
  }
}

export const imageTiles = (tiles: Tile[]): Tile[] => tiles.filter((t) => t.vertical !== "videos");

const plus = (n: number, more: boolean) => `${n}${more ? "+" : ""}`;

export function leakLine(tiles: Tile[], more: boolean): string {
  const live = tiles.filter((t) => t.pill === "live").length;
  const n = plus(tiles.length, more);
  return `${n} image ${tiles.length === 1 && !more ? "result is a Leak" : "results are Leaks"} · ${live} live`;
}

export function stripLine(tiles: Tile[]): string {
  const creators = new Set(tiles.map((t) => t.accountId)).size;
  return `Latest ${tiles.length} ${tiles.length === 1 ? "result" : "results"} across ${creators} ${creators === 1 ? "Creator" : "Creators"}`;
}

export const tabCount = (n: number, more: boolean) => plus(n, more);

const FAVICON = ["#4285f4", "#34a853", "#ea4335", "#7e57c2", "#00897b", "#f4511e", "#3949ab", "#c2185b"];

export function favicon(site: string): { letter: string; color: string } {
  const host = site.replace(/^www\./i, "");
  const letter = (host.match(/[a-z0-9]/i)?.[0] ?? "?").toUpperCase();
  let h = 0;
  for (const c of host) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return { letter, color: FAVICON[h % FAVICON.length] };
}

export const DRIFT_PX_S = 24;
export const DRIFT_HOLD_MS = 2500;

export type Drift = { x: number; dir: 1 | -1; holdUntil: number };

export function driftStep(d: Drift, max: number, dtMs: number, now: number): Drift {
  if (max <= 0 || now < d.holdUntil) return d;
  const x = d.x + (d.dir * DRIFT_PX_S * dtMs) / 1000;
  if (x >= max) return { x: max, dir: -1, holdUntil: now + DRIFT_HOLD_MS };
  if (x <= 0) return { x: 0, dir: 1, holdUntil: now + DRIFT_HOLD_MS };
  return { ...d, x };
}
