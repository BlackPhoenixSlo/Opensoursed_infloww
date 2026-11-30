import { leakKind } from "./leakTable";
import type { LeakPill, LeakPreview } from "./leakView";
import type { SlideLeak } from "./removalCompare";

export type SceneKind = "google" | "google_images" | "mega" | "forum" | "x";
export type CueKind = SceneKind | "end";
export type Cue = { t_s: number; kind: CueKind };
export type OfferVideo = { duration_s: number; has_poster: boolean; cues: Cue[] | null };
export type SceneLeak = { leak_id: string; leak_site: string; kind: string; title: string; pill: LeakPill; preview: LeakPreview | null; fill?: boolean };
export type Scenes = Record<SceneKind, SceneLeak[]>;

export const sceneSlide = (l: SceneLeak): SlideLeak | null => l.preview && {
  key: l.leak_id, leakId: l.leak_id, site: l.leak_site, title: l.title, kind: leakKind(l), thumb: true, at: null, vertical: l.preview.vertical,
};

const ORDER: SceneKind[] = ["google_images", "google", "forum", "x", "mega"];

export function scenePics(scenes: Scenes | null, kind: SceneKind, n: number, skip = 0): SlideLeak[] {
  if (!scenes) return [];
  const all = [...new Map(ORDER.flatMap((k) => scenes[k] ?? []).map((l) => [l.leak_id, l])).values()];
  const own = (scenes[kind] ?? []).filter((l) => l.preview);
  const rest = all.filter((l) => l.preview && !own.includes(l));
  const pool = [...own, ...rest.slice(skip % Math.max(rest.length, 1)), ...rest.slice(0, skip % Math.max(rest.length, 1))];
  if (!pool.length) return [];
  return Array.from({ length: n }, (_, i) => sceneSlide(pool[i % pool.length])!);
}
