import { creatorSubreddit } from "./creatorIdentity";
import { favicon } from "./leakGoogle";
import type { Cue, SceneKind, Scenes } from "./popupOverlay";
import { REPORT_ROWS, back, bump, clamp, ease, frame, lens, pop, type Box, type Camera, type Focus, type OfferReport, type ReportCounts, type ScanRow } from "./videoStage";

export type PrefabId = "google" | "google-images" | "x" | "reddit" | "mega";
export type Timed = { live: number; removed: number; out: number; tap: number; slide: boolean };
export type SceneCard = Timed & { id: PrefabId };
export type Vars = Record<`--${string}`, string>;
export type CardView = { style: Vars; w: number };

const IN = 0.45, OUT = 0.4, SHAKE = 0.25, WIPE = 0.95, STAMP = 0.2, BURST = 0.6, KW = 0.6, SLIDE = 160, SWAP = 0.3;

export const PREFAB: Record<SceneKind, PrefabId> = { google: "google", google_images: "google-images", x: "x", forum: "reddit", mega: "mega" };
const OFFSET: Record<PrefabId, { removed: number; out: number; tap?: number }> = {
  google: { removed: 2.36, out: 4.81 },
  "google-images": { removed: 1.2, out: 3.15, tap: 0.45 },
  x: { removed: 1.56, out: 3.51 },
  reddit: { removed: 1.41, out: 3.41 },
  mega: { removed: 1.18, out: 3.13 },
};
const SLID_IN: PrefabId[] = ["google", "google-images"];
const TAP = 0.6;

export const SITES_WIN = { live: 28.2, out: 34.6 };
export const PILL_WIN = { live: 0, out: 2 };
export const CTA_AT = 34.77;

const timed = (live: number, out: number): Timed => ({ live, out, removed: Infinity, tap: Infinity, slide: false });
export const SITES_CARD = timed(SITES_WIN.live, SITES_WIN.out);
export const PILL_CARD = timed(PILL_WIN.live, PILL_WIN.out);
const CTA_MIN_WINDOW = 1;
export const ctaCard = (cues: Cue[], duration: number) => {
  const start = cues.find((c) => c.kind === "end")?.t_s ?? CTA_AT;
  return timed(Math.min(start, Math.max(0, duration - CTA_MIN_WINDOW)), Infinity);
};

export function sceneCards(cues: Cue[] | null): SceneCard[] {
  return (cues ?? []).flatMap((c) => {
    if (c.kind === "end") return [];
    const id = PREFAB[c.kind], o = OFFSET[id], live = c.t_s;
    return [{ id, live, removed: live + o.removed, out: live + o.out, tap: live + (o.tap ?? TAP), slide: SLID_IN.includes(id) }];
  });
}

const kwPop = (k: number): [number, number] => {
  if (k < 0 || k >= 1) return [1, 0];
  return [k < 0.2 ? 0.4 + 4 * k : k < 0.35 ? 1.2 - (k - 0.2) / 0.75 : 1, k < 0.1 ? k * 10 : k > 0.8 ? (1 - k) * 5 : 1];
};

export function cardView(c: Timed, t: number): CardView | null {
  const a = clamp((t - c.live) / IN), b = clamp((t - (c.out - OUT)) / OUT), o = Math.min(clamp(a * 1.5), 1 - b);
  const k = (t - c.removed) / SHAKE, sh = k >= 0 && k < 1 ? 1 - k : 0, r = t - c.removed - SHAKE;
  const w = ease(clamp(r / WIPE)), s = clamp((r - WIPE) / STAMP), bu = clamp((r - WIPE - STAMP) / BURST);
  if (!(o > 0)) return null;
  const kl = kwPop((t - c.live) / KW), kg = kwPop((t - c.removed) / KW);
  return {
    w,
    style: {
      "--o": o.toFixed(3),
      "--x": ((1 - back(a)) * SLIDE + b * b * 70 + (sh && sh * 13 * Math.sin(k * 29))).toFixed(2),
      "--y": (b * b * 110 + (sh && sh * 8 * Math.cos(k * 37))).toFixed(2),
      "--rot": (sh && sh * 1.6 * Math.sin(k * 23)).toFixed(3),
      "--sc": (c.slide ? 1 : pop(a)).toFixed(4),
      "--f": (sh * sh * 0.85).toFixed(3),
      "--tap": clamp((t - c.tap) / 0.4).toFixed(3),
      "--g": ease(clamp((t - c.tap - SWAP) / 0.3)).toFixed(3),
      "--p": (100 - w * 100).toFixed(2),
      "--w": w.toFixed(3),
      "--h": Math.min(1, 6 * Math.min(w, 1 - w)).toFixed(3),
      "--s": (s * s).toFixed(3),
      "--b": (1 - (1 - bu) ** 2).toFixed(3),
      "--bo": (bu > 0 && bu < 1 ? 1 - bu * bu : 0).toFixed(3),
      "--kls": kl[0].toFixed(3),
      "--klo": kl[1].toFixed(3),
      "--kgs": kg[0].toFixed(3),
      "--kgo": kg[1].toFixed(3),
    },
  };
}

const ROLL = /(\d[\d,]*(?:\.\d+)?)(\s*(?:[KMGT]B|videos?|images?|files?|results?)\b)/g;
const thousands = (s: string) => s.replace(/\B(?=(\d{3})+(?!\d))/g, ",");

export function rolled(src: string, to: number, w: number): string {
  if (w <= 0) return src;
  return src.replace(ROLL, (_m, n: string, unit: string) => {
    const v = parseFloat(n.replace(/,/g, "")), d = (n.split(".")[1] || "").length, x = w >= 1 ? to : to + (v - to) * (1 - w);
    const s = d && w < 1 ? x.toFixed(d) : String(Math.round(x));
    return (n.includes(",") ? thousands(s) : s) + unit;
  });
}

export const BURST_PIECES: (Vars & { borderRadius?: string })[] = Array.from({ length: 12 }, (_, i) => {
  const ang = -Math.PI * (0.08 + (0.84 * i) / 11), d = 90 + ((i * 37) % 70);
  return {
    "--cx": (Math.cos(ang) * d).toFixed(1), "--cy": (Math.sin(ang) * d).toFixed(1), "--cr": String((i % 2 ? 1 : -1) * (200 + i * 23)),
    "--c": ["#ffd400", "#ff3b5c", "#23c483", "#2f80ff"][i % 4], ...(i % 3 ? {} : { borderRadius: "50%" }),
  };
});

export const WALL = ["Telegram", "Fapello", "Nudogram", "Erome", "Leakheaven", "Pornhub", "YouPorn", "JustTheGays", "Forums", "Tube sites",
  "Cloud links", "Leak blogs"];
const SITES_STRIKE = 0.7, SITES_STEP = 0.33, SITES_N = 10000, SITES_ROLL: [number, number] = [0.4, 4.6];

export type SitesItem = { name: string; style: Vars };
export function sitesView(t: number, names: string[]): { count: string; items: SitesItem[] } {
  const s = t - SITES_WIN.live, r = clamp((s - SITES_ROLL[0]) / (SITES_ROLL[1] - SITES_ROLL[0])), n = Math.round(SITES_N * (1 - (1 - r) ** 3));
  return {
    count: thousands(String(n)) + (r >= 1 ? "+" : ""),
    items: names.map((name, i) => ({
      name,
      style: {
        "--fs": Math.min(1, 12 / name.length).toFixed(3),
        "--k": clamp((s - SITES_STRIKE - i * SITES_STEP) / 0.2).toFixed(3),
        "--ti": clamp((s - 0.1 - i * 0.04) / 0.15).toFixed(3),
      },
    })),
  };
}

const CYCLE = 10, HOLD = 5, SETTLED = 9.65, NSTEP = 9;
export const STEP_SCENES: [number, number][] = [[0, 4.1], [4.1, 6.8], [6.8, 9.8]];
const WHERE = ["Google", "Google Images", "X", "Reddit", "Mega"];
export const CTA_TABS: [number, number, number] = [87, 12, 31];
const TTL = [" full set", " PPV pack", "", " video bundle", " photo set"];
export const CTA_DOMS = ["mirror-tube.example", "fan-dump.example", "pics-board.example", "free-vault.example", "cloud-drop.example"];

export type CtaRow = ScanRow & { opacity: number };
export type CtaView = ReportCounts & {
  u: number; opacity: number[]; typed: string; vars: Vars; status: string; chipPop: number; rows: CtaRow[];
};

export const ctaU = (t: number, start: number, duration: number) => {
  const available = duration - start;
  const speed = available > 0 && available < SETTLED ? SETTLED / available : 1;
  const v = (Math.max(0, t - start) * speed) % (CYCLE + HOLD);
  return v >= SETTLED ? Math.max(SETTLED, v - HOLD) : v;
};

export function ctaView(t: number, handle: string, report: OfferReport | null, start: number, duration: number): CtaView {
  const u = ctaU(t, start, duration), h = handle;
  const opacity = STEP_SCENES.map(([a0, a1], i) => {
    const a = u - a0, d = a1 - a0;
    return i === 0 && u >= STEP_SCENES[2][1] ? clamp((u - STEP_SCENES[2][1]) / 0.2)
      : a >= 0 && a < d + 0.2 ? Math.min(i ? clamp(a / 0.2) : 1, clamp((d + 0.2 - a) / 0.2)) : 0;
  });
  const n = Math.round(clamp((u - 1.4) / 1.6) * h.length);
  const p = 1 - (1 - clamp((u - 4.4) / 2.2)) ** 2, k = Math.max(1, Math.ceil(p * NSTEP));
  const tabs: ReportCounts["tabs"] = report ? [report.links, report.images, report.sites] : CTA_TABS;
  const links = tabs[0];
  const source: ScanRow[] = report ? report.rows : CTA_DOMS.map((site, i) => ({
    site, title: i === 2 ? `Search results for ${h}` : h + TTL[i], pill: "live",
  }));
  const rows = source.slice(0, REPORT_ROWS).map((row, i) => ({
    ...row, opacity: u < 7 ? 1 : clamp((u - 8.15 - i * 0.08) / 0.2),
  }));
  return {
    u, opacity, typed: h.slice(0, n),
    vars: {
      "--foc": u > 1.2 && u < 3.6 ? "1" : "0",
      "--caret": u > 1.2 && u < 3.5 && (n < h.length || Math.floor(u * 2.5) % 2 === 0) ? "1" : "0",
      "--press": bump((u - 3.55) / 0.4).toFixed(3),
      "--bar": p.toFixed(3),
      "--shim": (1 - ((u * 0.8) % 1)).toFixed(3),
    },
    status: p >= 1 ? `Done: ${NSTEP} of ${NSTEP} steps` : `Searching ${WHERE[Math.min(WHERE.length - 1, Math.floor(p * WHERE.length))]}, step ${k} of ${NSTEP}…`,
    found: links === null ? null : Math.round(links * (1 - (1 - clamp((u - 7.2) / 0.75)) ** 3)),
    chipPop: 1 + 0.2 * bump((u - 7.95) / 0.3),
    tabs, partial: report?.partial ?? false, rows, more: links === null ? 0 : Math.max(0, links - rows.length),
  };
}

export type CtaGeo = { W: number; H: number; pgW: number; pgH: [number, number, number]; fld: Box; car: Box; btn: Box; card: Box; chip: Box };

export function ctaCameras(g: CtaGeo, u: number, reduced: boolean): [Camera, Camera, Camera] {
  const T0 = g.W / g.pgW, TZ = 2.25, vw = g.W / TZ;
  const rest: Focus = [195, 0, T0];
  const field: Focus = [Math.max(g.fld.x + vw / 2 - 10, g.car.x + 34 - vw / 2), g.fld.y + g.fld.h / 2, TZ];
  const press: Focus = [195, (g.fld.y + g.btn.y + g.btn.h) / 2, T0];
  const top = (T: number): Focus => [g.card.x - 6 + g.W / T / 2, g.card.y - 8 + g.H / T / 2, T];
  const chip: Focus = [g.chip.x + g.chip.w / 2, g.chip.y + g.chip.h / 2 - 16, 2.4];
  const hero: [number, Focus][] = u >= STEP_SCENES[2][1] ? [[0, rest]] : [[0.6, rest], [1.4, field], [3.1, field], [3.5, press]];
  const at = (keys: [number, Focus][], i: number) => frame(lens(keys, u, reduced), g.W, g.H, g.pgW, g.pgH[i]);
  return [at(hero, 0), at([[4.1, top(1.3)], [6.8, top(1.42)]], 1), at([[7, top(1.42)], [7.5, chip], [8.1, chip], [8.6, top(0.8)]], 2)];
}

export type Fav = { site: string; letter: string; color: string };
export type SceneTexts = {
  name: string; handle: string; site: string; sub: string; rdTitle: string; xL1: string; xL2: string; megaTitle: string;
  serp: Fav[]; caps: Fav[]; wall: string[];
};

const DEFAULT_FAVS: Fav[] = [
  ["leak-mirror.example", "L", "#4285f4"], ["free-galleries.example", "F", "#ab47bc"], ["pirate-tube.example", "P", "#00acc1"],
  ["forum-dump.example", "F", "#fbbc05"], ["pics-hub.example", "P", "#ea4335"], ["photo-rip.example", "P", "#34a853"],
].map(([site, letter, color]) => ({ site, letter, color }));
export const OVERT = [" OnlyFans leaks", " nude photos", " leaked videos", " nudes: full leak"];
const ORDER: SceneKind[] = ["google", "google_images", "x", "forum", "mega"];

export function sceneTexts(name: string, handle: string, scenes: Scenes | null, report: OfferReport | null): SceneTexts {
  const who = name.trim() || handle;
  const links = [...(report?.rows ?? []).map((r) => r.site), ...ORDER.flatMap((k) => (scenes?.[k] ?? []).map((l) => l.leak_site))]
    .map((s) => s.trim().toLowerCase().replace(/^www\./, "")).filter(Boolean);
  const by = new Map<string, number>();
  links.forEach((s) => by.set(s, (by.get(s) ?? 0) + 1));
  const hosts = [...by.keys()].sort((a, b) => by.get(b)! - by.get(a)!);
  const favs = [...new Set(links)].map((site): Fav => ({ site, ...favicon(site) })).concat(DEFAULT_FAVS).slice(0, DEFAULT_FAVS.length);
  const title = (k: SceneKind) => scenes?.[k]?.[0]?.title?.trim() || "";
  const x = title("x");
  return {
    name: who, handle, site: `onlyfans.com/${handle}`,
    sub: creatorSubreddit(handle, 14),
    rdTitle: title("forum") || `${who} full pack, link in comments`,
    xL1: x || `${who} leaked`, xL2: x ? "" : `${who} onlyfans`,
    megaTitle: title("mega") || `${who} – pack`,
    serp: favs.slice(0, 4),
    caps: DEFAULT_FAVS.map((_, i) => favs[(i + 2) % favs.length]),
    wall: hosts.slice(0, WALL.length).concat(WALL).slice(0, WALL.length),
  };
}
