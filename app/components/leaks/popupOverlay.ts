import type { LeakPill } from "./leakView";

export type SceneKind = "google" | "google_images" | "mega" | "forum" | "x";
export type CueKind = SceneKind | "end";
export type Cue = { t_s: number; kind: CueKind };
export type OfferVideo = { duration_s: number; has_poster: boolean; cues: Cue[] | null };
export type SceneLeak = { leak_id: string; leak_site: string; kind: string; title: string; pill: LeakPill; preview: null };
export type Scenes = Record<SceneKind, SceneLeak[]>;
