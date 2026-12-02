import type { Stored } from "./splitInboxForm";

type Snapshot = { stored: Stored | null; round: number };
type Action = { type: "loaded"; stored: Stored } | { type: "reload" };

export const initialSnapshot: Snapshot = { stored: null, round: 0 };

export function splitInboxSnapshotReducer(state: Snapshot, action: Action): Snapshot {
  switch (action.type) {
    case "loaded": return { ...state, stored: action.stored };
    case "reload": return { stored: null, round: state.round + 1 };
  }
}
