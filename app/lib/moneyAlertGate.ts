import type { QueryClient } from "@tanstack/react-query";

import type { FanId } from "@/lib/fanId";
import type { InboxGroupPicks } from "@/lib/inboxGroupPicks";
import { effectiveInboxScope, splitInboxKey, splitInboxQueryOptions, type SplitInboxResponse, type SplitRead } from "@/lib/splitInbox";

export type Verdict = boolean | Promise<boolean>;

export function whenAllowed(v: Verdict, then: () => void): void {
  if (v === true) then();
  else if (v !== false) void v.then((ok) => { if (ok) then(); });
}

function inSplit(picks: InboxGroupPicks, aid: string, fanId: FanId, r: SplitInboxResponse | undefined): boolean {
  const split: SplitRead = r ? { status: "success", config: r.config, myGroup: r.my_group ?? null } : { status: "error", myGroup: null };
  const of = effectiveInboxScope(new Map([[aid, split]]), picks).of;
  return !of || of(aid, fanId);
}

// Reads a Creator's split only when its money arrives (picked group, or a fan the browser resolved, which the server could not narrow): a window load reads none.
export function fanInPickedSplit(
  qc: QueryClient, picks: InboxGroupPicks, aid: string, fanId: FanId, resolvedHere = false,
): Verdict {
  if (!resolvedHere && !Object.hasOwn(picks, aid)) return true;
  const cached = qc.getQueryData<SplitInboxResponse>(splitInboxKey(aid));
  if (cached) return inSplit(picks, aid, fanId, cached);
  return qc.fetchQuery(splitInboxQueryOptions(aid)).then((r) => inSplit(picks, aid, fanId, r), () => inSplit(picks, aid, fanId, undefined));
}
