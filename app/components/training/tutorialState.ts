export type Track = "chatter" | "team" | "hiring";
export type SavedProgress = Partial<Record<Track, number | "done">>;

export interface TutorialState {
  loaded: boolean;
  saved: SavedProgress;
  replaying: Track | null;
}

export const INITIAL_TUTORIAL: TutorialState = { loaded: false, saved: {}, replaying: null };

export type TutorialAction =
  | { type: "load"; saved: SavedProgress }
  | { type: "syncRoute"; track: Track }
  | { type: "replay"; track: Track; saved: SavedProgress }
  | { type: "move"; track: Track; to: number | "done"; length: number };

export function tutorialStoreKey(principalKey?: string | null): string {
  return principalKey ? `trainingTutorial:${principalKey}` : "trainingTutorial";
}

export function activeTrackOf(state: TutorialState, here: Track | null): Track | null {
  if (!state.loaded) return null;
  if (state.replaying && state.saved[state.replaying] !== "done") return state.replaying;
  if (!here) return null;
  return state.saved[here] === "done" ? null : here;
}

export function tutorialReducer(s: TutorialState, a: TutorialAction): TutorialState {
  switch (a.type) {
    case "load":
      return { loaded: true, saved: a.saved, replaying: null };
    case "syncRoute": {
      const nextReplaying = s.replaying && s.replaying !== a.track ? null : s.replaying;
      if (s.saved[a.track] !== undefined) {
        return nextReplaying === s.replaying ? s : { ...s, replaying: nextReplaying };
      }
      return { ...s, saved: { ...s.saved, [a.track]: 0 }, replaying: nextReplaying };
    }
    case "replay":
      return { loaded: true, saved: { ...a.saved, [a.track]: 0 }, replaying: a.track };
    case "move": {
      const val: number | "done" = a.to === "done" || a.to >= a.length ? "done" : a.to;
      return {
        ...s,
        saved: { ...s.saved, [a.track]: val },
        replaying: val === "done" && s.replaying === a.track ? null : s.replaying,
      };
    }
  }
}
