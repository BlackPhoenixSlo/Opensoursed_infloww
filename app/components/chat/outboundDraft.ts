export interface OutboundDraftState {
  settled: string;
  dirty: boolean;
  hasDraft: boolean;
}

export type OutboundDraftAction =
  | { type: "input"; draft: string }
  | { type: "settle"; draft: string };

export const initialOutboundDraft = (draft: string): OutboundDraftState =>
  ({ settled: draft, dirty: false, hasDraft: draft.length > 0 });

export function outboundDraftReducer(s: OutboundDraftState, a: OutboundDraftAction): OutboundDraftState {
  switch (a.type) {
    case "input": {
      const hasDraft = a.draft.length > 0;
      const dirty = hasDraft && a.draft !== s.settled;
      const settled = hasDraft ? s.settled : "";
      return settled === s.settled && dirty === s.dirty && hasDraft === s.hasDraft
        ? s
        : { settled, dirty, hasDraft };
    }
    case "settle":
      return outboundDraftStale(s, a.draft) ? initialOutboundDraft(a.draft) : s;
  }
}

export const outboundDraftStale = (s: OutboundDraftState, draft: string): boolean =>
  draft !== s.settled || s.dirty || s.hasDraft !== (draft.length > 0);
