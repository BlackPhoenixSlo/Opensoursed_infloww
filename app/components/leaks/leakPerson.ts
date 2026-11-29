export type Verdict = "unknown" | "person" | "other";

export const SAMPLE_MAX = 150;
export const SKIN_MIN = 0.002;
export const GRAY_CHROMA = 5;

export function skinShare(rgba: Uint8ClampedArray): number {
  const n = rgba.length / 4;
  if (!n) return 0;
  let skin = 0;
  for (let i = 0; i < rgba.length; i += 4) {
    const r = rgba[i], g = rgba[i + 1], b = rgba[i + 2];
    if (rgba[i + 3] >= 128 && r > 95 && g > 40 && b > 20 && Math.max(r, g, b) - Math.min(r, g, b) > 15
      && Math.abs(r - g) > 15 && r > g && r > b) skin++;
  }
  return skin / n;
}

export function meanChroma(rgba: Uint8ClampedArray): number {
  const n = rgba.length / 4;
  if (!n) return 0;
  let sum = 0;
  for (let i = 0; i < rgba.length; i += 4) {
    const r = rgba[i], g = rgba[i + 1], b = rgba[i + 2];
    sum += Math.max(r, g, b) - Math.min(r, g, b);
  }
  return sum / n;
}

export const personLike = (share: number, chroma: number): boolean => chroma < GRAY_CHROMA || share >= SKIN_MIN;

export function classify(img: HTMLImageElement): Verdict {
  if (!img.naturalWidth || !img.naturalHeight) return "person";
  try {
    const k = Math.min(1, SAMPLE_MAX / Math.max(img.naturalWidth, img.naturalHeight));
    const w = Math.max(1, Math.round(img.naturalWidth * k)), h = Math.max(1, Math.round(img.naturalHeight * k));
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (!ctx) return "person";
    ctx.drawImage(img, 0, 0, w, h);
    const { data } = ctx.getImageData(0, 0, w, h);
    return personLike(skinShare(data), meanChroma(data)) ? "person" : "other";
  } catch {
    return "person";
  }
}

let verdicts: ReadonlyMap<string, Verdict> = new Map();
const listeners = new Set<() => void>();

export const verdictSnapshot = () => verdicts;

export function setVerdict(key: string, v: Verdict) {
  if (verdicts.get(key) === v) return;
  verdicts = new Map(verdicts).set(key, v);
  for (const l of listeners) l();
}

export function subscribeVerdicts(l: () => void) {
  listeners.add(l);
  return () => {
    listeners.delete(l);
  };
}

export const verdictOf = (map: ReadonlyMap<string, Verdict>) => (key: string): Verdict => map.get(key) ?? "unknown";

const RANK: Record<Verdict, number> = { person: 0, unknown: 2, other: 4 };

export function bestFirst<T extends { key: string; pill: string }>(tiles: T[], of: (key: string) => Verdict): T[] {
  const rank = (t: T) => RANK[of(t.key)] + (of(t.key) !== "other" && t.pill !== "live" ? 1 : 0);
  return [...tiles].sort((a, b) => rank(a) - rank(b));
}
