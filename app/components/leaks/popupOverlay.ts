import { leakKind } from "./leakTable";
import type { LeakPill, LeakPreview } from "./leakView";
import type { SlideLeak } from "./removalCompare";

export type SceneKind = "google" | "google_images" | "mega" | "forum" | "x";
export type CueKind = SceneKind | "end";
export type Cue = { t_s: number; kind: CueKind };
export type OfferVideo = { duration_s: number; has_poster: boolean; cues: Cue[] | null };
export type SceneLeak = { leak_id: string; leak_site: string; kind: string; title: string; pill: LeakPill; preview: LeakPreview | null; fill?: boolean };
export type Scenes = Record<SceneKind, SceneLeak[]>;

export const FILL_NOTE = "Not found here · seen on other sites";
export type ScenePic = SlideLeak & { fill: boolean };

export const sceneSlide = (l: SceneLeak): ScenePic | null => l.preview && {
  key: l.leak_id, leakId: l.leak_id, site: l.leak_site, title: l.title, kind: leakKind(l), thumb: true, at: null, vertical: l.preview.vertical, fill: l.fill === true,
};

export function scenePics(scenes: Scenes | null, kind: SceneKind, n: number): ScenePic[] {
  const pool = (scenes?.[kind] ?? []).map(sceneSlide).filter((pic) => pic !== null);
  return pool.length ? Array.from({ length: n }, (_, i) => pool[i % pool.length]) : [];
}
