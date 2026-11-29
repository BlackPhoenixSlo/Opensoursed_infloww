import type { SlideLeak } from "./removalCompare";

export type MockSite = "fapello" | "x" | "reddit";

export const SITE_WEIGHTS: Record<MockSite, number> = { fapello: 3, x: 1, reddit: 1 };
export const SITE_IMAGES: Record<MockSite, number> = { fapello: 5, x: 2, reddit: 1 };
export const MOCK_NOTE = "Mock-up · images from Google previews, may be unrelated";

export function pickSite(r: number, weights: Record<MockSite, number> = SITE_WEIGHTS): MockSite {
  const sites = Object.keys(weights) as MockSite[];
  const total = sites.reduce((n, s) => n + weights[s], 0);
  let edge = 0;
  for (const s of sites) {
    edge += weights[s] / total;
    if (r < edge) return s;
  }
  return sites[sites.length - 1];
}

export function hash(s: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 0x01000193);
  return (h >>> 0) / 2 ** 32;
}

export const pickImages = <T extends { key: string }>(items: T[], n: number, seed: number): T[] =>
  items.map((it) => [hash(`${seed}:${it.key}`), it] as const).sort((a, b) => a[0] - b[0]).slice(0, n).map(([, it]) => it);

const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, "");
const short = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1).replace(/\.0$/, "")}K` : String(n));

type Base = { host: string; name: string; images: SlideLeak[] };
export type SiteMock =
  | Base & { site: "fapello"; aka: string; media: number; likes: number }
  | Base & { site: "x"; author: string; at: string; lines: [string, string]; acts: [string, string, string, string] }
  | Base & { site: "reddit"; sub: string; title: string; votes: string; comments: number };

export function buildMock({ seed, name, handle, leaks }: {
  seed: number; name: string; handle: string | null; leaks: SlideLeak[];
}): SiteMock {
  const site = pickSite(seed);
  const images = pickImages(leaks, SITE_IMAGES[site], seed);
  const id = handle?.replace(/^@/, "") || slug(name) || "creator";
  let k = 0;
  const n = (lo: number, hi: number) => lo + Math.floor(hash(`${seed}#${k++}`) * (hi - lo));
  if (site === "fapello") {
    const aka = [...new Set([id, slug(name)].filter(Boolean))].join(", ");
    return { site, host: "fapello.com", name, images, aka, media: Math.max(leaks.length, images.length), likes: n(1, 40) };
  }
  if (site === "x") {
    return { site, host: "x.com", name, images, author: "Leaks Daily", at: "@leaksdaily_",
      lines: [`${name} full set`, `${name} new photos`], acts: [short(n(20, 90)), short(n(100, 600)), short(n(900, 3000)), short(n(30000, 120000))] };
  }
  return { site, host: "reddit.com", name, images, sub: `r/${slug(id) || "creator"}_leaks`,
    title: `${name} full pack, link in comments`, votes: short(n(400, 2500)), comments: n(40, 300) };
}
