export type InboxListState = "rows" | "skeleton" | "wait" | "empty";

export interface InboxListInput {
  rows: number;
  isError: boolean;
  unknownAccount: boolean;
  gated: boolean;
  fetched: boolean;
  fetching: boolean;
  fetchedLive: boolean;
  fromSeed: boolean;
  groupFilling: boolean;
  groupsFailed: number;
  groupsPending: number;
  waits: { grey: number; loading: number; cellDown: number };
}

export function inboxListState(s: InboxListInput): InboxListState {
  if (s.rows > 0) return "rows";
  if (s.isError) return "wait";
  const settled = s.gated || (s.fetched && (!s.fetching || s.fetchedLive));
  if (!settled) return s.fromSeed ? "wait" : "skeleton";
  if (s.unknownAccount) return "wait";
  if (s.groupFilling || s.groupsFailed > 0 || s.groupsPending > 0) return "wait";
  if (s.waits.grey > 0 || s.waits.loading > 0 || s.waits.cellDown > 0) return "wait";
  return "empty";
}
