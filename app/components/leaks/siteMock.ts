import type { SlideLeak } from "./removalCompare";

export type MockSite = "fapello" | "x" | "reddit";

export const SITE_WEIGHTS: Record<MockSite, number> = { fapello: 3, x: 1, reddit: 1 };
export const SITE_IMAGES: Record<MockSite, number> = { fapello: 5, x: 2, reddit: 1 };
export const MOCK_NOTE = "Mock-up · images from Google previews, may be unrelated";
export const SITE_NOTE = "Mock-up · images from leak sites, may be unrelated";
export const MIXED_NOTE = "Mock-up · images from leak sites and Google previews, may be unrelated";
const X_HOSTS = new Set(["x.com", "twitter.com"]);

export function pickSite<K extends string = MockSite>(r: number, weights: Record<K, number> = SITE_WEIGHTS as Record<K, number>): K {
  const sites = Object.keys(weights) as K[];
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

type Base = { host: string; name: string; images: SlideLeak[]; note: string };
export type SiteMock =
  | Base & { site: "fapello"; brand: string; aka: string; media: number; likes: number }
  | Base & { site: "x"; author: string; at: string; lines: [string, string]; acts: [string, string, string, string] }
  | Base & { site: "reddit"; sub: string; title: string; votes: string; comments: number };

export function sourceHost(leaks: SlideLeak[], seed: number): string | null {
  const counts = new Map<string, number>();
  for (const l of leaks) if (l.vertical === "site" && l.site) counts.set(l.site.toLowerCase(), (counts.get(l.site.toLowerCase()) ?? 0) + 1);
  if (!counts.size) return null;
  const hosts = [...counts.keys()].sort();
  return pickSite(seed, Object.fromEntries(hosts.map((h) => [h, counts.get(h)!])));
}

export function mockNote(images: SlideLeak[]): string {
  const site = images.filter((l) => l.vertical === "site").length;
  return !site ? MOCK_NOTE : site === images.length ? SITE_NOTE : MIXED_NOTE;
}

export function buildMock({ seed, name, handle, leaks }: {
  seed: number; name: string; handle: string | null; leaks: SlideLeak[];
}): SiteMock {
  const source = sourceHost(leaks, seed);
  const site: MockSite = !source ? pickSite(seed) : X_HOSTS.has(source) ? "x" : /(^|\.)reddit\.com$/.test(source) ? "reddit" : "fapello";
  const own = source ? leaks.filter((l) => l.site.toLowerCase() === source) : leaks;
  const picked = pickImages(own, SITE_IMAGES[site], seed);
  const images = [...picked, ...pickImages(leaks.filter((l) => !picked.includes(l)), SITE_IMAGES[site] - picked.length, seed)];
  const note = mockNote(images);
  const id = handle?.replace(/^@/, "") || slug(name) || "creator";
  let k = 0;
  const n = (lo: number, hi: number) => lo + Math.floor(hash(`${seed}#${k++}`) * (hi - lo));
  if (site === "fapello") {
    const aka = [...new Set([id, slug(name)].filter(Boolean))].join(", ");
    const host = source ?? "fapello.com";
    return { site, host, brand: host.split(".")[0], name, images, note, aka, media: Math.max(own.length, images.length), likes: n(1, 40) };
  }
  if (site === "x") {
    return { site, host: source ?? "x.com", name, images, note, author: "Leaks Daily", at: "@leaksdaily_",
      lines: [`${name} full set`, `${name} new photos`], acts: [short(n(20, 90)), short(n(100, 600)), short(n(900, 3000)), short(n(30000, 120000))] };
  }
  return { site, host: source ?? "reddit.com", name, images, note, sub: `r/${slug(id) || "creator"}_leaks`,
    title: `${name} full pack, link in comments`, votes: short(n(400, 2500)), comments: n(40, 300) };
}
