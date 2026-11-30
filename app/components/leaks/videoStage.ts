import type { Cue } from "./popupOverlay";
import { TAKE, type TakeGroup, type TakeWord } from "./offerTake";

export type Band = "lo" | "hi";
export type CapCue = { start: number; end: number; text: string; band: Band };
export type CapGroup = { start: number; end: number; words: { text: string; start: number }[]; band: Band };
export type CaptionView = { words: string[]; on: number; scale: number; wordScale: number; band: Band; plain: boolean };
export type Focus = [x: number, y: number, scale: number];
export type Box = { x: number; y: number; w: number; h: number };
export type IntroGeo = { W: number; H: number; pgW: number; pgH: number; card: Box; chip: Box };
export type Camera = { x: number; y: number; z: number };
export type ScanRow = { site: string; title: string; pill: "live" | "cached" };
export type OfferReport = { links: number | null; images: number; sites: number; rows: ScanRow[]; partial: boolean };
export type ReportCounts = { found: number | null; tabs: [number | null, number, number]; partial: boolean; more: number };
export type IntroView = ReportCounts & {
  opacity: number; x: number; y: number; scale: number; u: number;
  chipPop: number; rows: number[];
  build: { opacity: number; scale: number; bar: number };
};

export const INTRO_TITLE = ["Type a name", "get", "YOUR", "video"] as const;
export const BUILD_LINE = ["Building", "YOUR", "video…"] as const;
export const REPORT_KICKER = "Free scan report · OnlyFans";
export const OPEN_REPORT = "Open full report →";
export const REPORT_ROWS = 5;

export const INTRO_IN = 0.3;
const INTRO_GAP = 0.2;
const IN = 0.45, OUT = 0.4, SLIDE = 160;
const INTRO_U = 6.7, BUILD = 6.5, BUILD_BAR = 2.3;
const ROLL: [number, number] = [0.9, 1.65], ZOOM = 2.4;
const CC_POP = 0.12, CC_HOLD = 0.5, WORD_POP = 0.15;
const TAKE_SLACK = 0.1;

export const clamp = (x: number) => (x < 0 ? 0 : x > 1 ? 1 : x);
export const ease = (x: number) => (x < 0.5 ? 4 * x * x * x : 1 - (-2 * x + 2) ** 3 / 2);
export const back = (x: number) => { const c = 1.2, d = x - 1; return 1 + (c + 1) * d ** 3 + c * d * d; };
export const pop = (a: number) => (a < 0.6 ? 0.6 + 0.48 * (1 - (1 - a / 0.6) ** 2) : 1.08 - 0.08 * ease((a - 0.6) / 0.4));
export const bump = (k: number) => (k > 0 && k < 1 ? Math.sin(Math.PI * k) : 0);

export const takeMatches = (duration: number) => Math.abs(duration - TAKE.duration) <= TAKE_SLACK;

export function takeGroups(words: TakeWord[], groups: TakeGroup[]): CapGroup[] {
  const out: CapGroup[] = [];
  groups.forEach(([a, b, band], i) => {
    const first = words[a], last = words[b], next = groups[i + 1] && words[groups[i + 1][0]];
    if (!first || !last) return;
    out.push({
      start: first[1], end: Math.min(last[2] + CC_HOLD, next ? next[1] : Infinity), band: band === "hi" ? "hi" : "lo",
      words: words.slice(a, b + 1).map(([text, start]) => ({ text, start })),
    });
  });
  return out;
}

export function vttGroups(cues: CapCue[]): CapGroup[] {
  return cues.map((cue) => {
    const words = cue.text.split(/\s+/).filter(Boolean);
    const total = words.reduce((n, w) => n + w.length, 0) || 1;
    const dur = cue.end - cue.start, span = Math.max(dur * 0.6, dur - CC_HOLD);
    let seen = 0;
    return {
      start: cue.start, end: cue.end, band: cue.band,
      words: words.map((text) => { const start = cue.start + (span * seen) / total; seen += text.length; return { text, start }; }),
    };
  });
}

export function captionGroups(duration: number, vtt: CapCue[], reduced: boolean): CapGroup[] {
  if (takeMatches(duration)) return takeGroups(TAKE.words, reduced ? TAKE.lines : TAKE.chunks);
  return vttGroups(vtt);
}

export function captionView(groups: CapGroup[], t: number, reduced: boolean): CaptionView | null {
  const g = groups.find((c) => c.start <= t && t < c.end);
  if (!g || !g.words.length) return null;
  const words = g.words.map((w) => w.text);
  if (reduced) return { words, on: -1, scale: 1, wordScale: 1, band: g.band, plain: true };
  let on = 0;
  g.words.forEach((w, i) => { if (w.start <= t) on = i; });
  const k = (t - g.words[on].start) / WORD_POP;
  return {
    words, on, band: g.band, plain: false,
    scale: 0.85 + 0.15 * back(clamp((t - g.start) / CC_POP)),
    wordScale: k < 1 ? 1 + 0.12 * Math.sin(Math.PI * clamp(k)) : 1,
  };
}

export const captionFont = (stageW: number) => Math.max(Math.min(14, stageW * 0.036), stageW * 0.034);

export function introWindow(cues: Cue[] | null): [number, number] | null {
  if (!cues?.length) return null;
  const out = Math.min(...cues.map((c) => c.t_s)) - INTRO_GAP;
  return out > INTRO_IN + IN ? [INTRO_IN, out] : null;
}

export const foundWord = (n: number) => (n === 1 ? " link found" : " links found");

export function introView(cues: Cue[] | null, t: number, report: OfferReport, reduced: boolean): IntroView | null {
  const win = introWindow(cues);
  if (!win || t < win[0] || t >= win[1]) return null;
  const [live, out] = win;
  const a = clamp((t - live) / IN), b = clamp((t - (out - OUT)) / OUT);
  const u = Math.min(Math.max(0, t - live), INTRO_U);
  const roll = reduced ? 1 : 1 - (1 - clamp((u - ROLL[0]) / (ROLL[1] - ROLL[0]))) ** 3;
  const shown = Math.min(REPORT_ROWS, report.rows.length);
  const s = t - live - BUILD;
  return {
    opacity: Math.min(clamp(a * 1.5), 1 - b),
    x: reduced ? 0 : (1 - back(a)) * SLIDE + b * b * 70,
    y: reduced ? 0 : b * b * 110,
    scale: reduced ? 1 : pop(a),
    u,
    found: report.links === null ? null : Math.round(report.links * roll),
    tabs: [report.links, report.images, report.sites],
    partial: report.partial,
    chipPop: reduced ? 1 : 1 + 0.2 * bump((u - ROLL[1]) / 0.3),
    rows: Array.from({ length: shown }, (_, i) => (reduced ? 1 : clamp((u - 1.85 - i * 0.08) / 0.2))),
    more: report.links === null ? 0 : Math.max(0, report.links - shown),
    build: { opacity: clamp(s / 0.25), scale: reduced ? 1 : 0.85 + 0.15 * back(clamp(s / 0.35)), bar: clamp(s / BUILD_BAR) },
  };
}

export function lens(keys: [number, Focus][], u: number, reduced: boolean): Focus {
  let i = 0;
  while (i < keys.length - 1 && u >= keys[i + 1][0]) i++;
  if (i === keys.length - 1 || u < keys[0][0]) return keys[u < keys[0][0] ? 0 : i][1];
  const [ta, fa] = keys[i], [tb, fb] = keys[i + 1];
  let w = clamp((u - ta) / (tb - ta));
  w = reduced ? (w < 0.5 ? 0 : 1) : ease(w);
  return [0, 1, 2].map((j) => fa[j] + (fb[j] - fa[j]) * w) as Focus;
}

export function frame(f: Focus, W: number, H: number, pgW: number, pgH: number): Camera {
  const [fx, fy, T] = f, pw = pgW * T, ph = pgH * T;
  const x = pw <= W ? (W - pw) / 2 : Math.min(0, Math.max(W - pw, W / 2 - fx * T));
  const y = Math.min(0, Math.max(Math.min(0, H - ph), H / 2 - fy * T));
  return { x, y, z: T };
}

export function introCamera(geo: IntroGeo, u: number, reduced: boolean): Camera {
  const { W, H, pgW, pgH, card, chip } = geo;
  const top = (T: number): Focus => [card.x - 6 + W / T / 2, card.y - 8 + H / T / 2, T];
  const on: Focus = [chip.x + chip.w / 2, chip.y + chip.h / 2 - 16, ZOOM];
  return frame(lens([[0.7, top(1.42)], [1.2, on], [1.8, on], [2.3, top(0.8)]], u, reduced), W, H, pgW, pgH);
}
