import type { OfferVideo } from "./popupOverlay";
import type { CapCue } from "./videoStage";

export type PlayerState = { failed: boolean; t: number; playing: boolean; muted: boolean; captions: CapCue[] };
export type PlayerAction =
  | { type: "video_failed" }
  | { type: "captions_failed" }
  | { type: "captions"; cues: CapCue[] }
  | { type: "time"; t: number }
  | { type: "playing"; playing: boolean }
  | { type: "muted"; muted: boolean };

export const PLAYER_START: PlayerState = { failed: false, t: 0, playing: false, muted: false, captions: [] };

export function playerReducer(state: PlayerState, action: PlayerAction): PlayerState {
  switch (action.type) {
    case "video_failed":
    case "captions_failed":
      return state.failed ? state : { ...state, failed: true };
    case "captions":
      return { ...state, captions: action.cues };
    case "time":
      return Number.isFinite(action.t) && action.t !== state.t ? { ...state, t: action.t } : state;
    case "playing":
      return action.playing === state.playing ? state : { ...state, playing: action.playing };
    case "muted":
      return action.muted === state.muted ? state : { ...state, muted: action.muted };
  }
}

export function playerView(video: OfferVideo | null, state: PlayerState): { player: boolean; poster: boolean; overlay: boolean } {
  const player = !!video && !state.failed;
  return { player, poster: player && video.has_poster, overlay: player && !!video.cues };
}
