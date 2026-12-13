import type { QueryClient } from "@tanstack/react-query";

import type { FanId } from "@/lib/fanId";
import type { InboxGroupPicks } from "@/lib/inboxGroupPicks";
import { effectiveInboxScope, splitInboxKey, splitInboxQueryOptions, type SplitInboxResponse, type SplitRead } from "@/lib/splitInbox";

export type Verdict = boolean | Promise<boolean>;

export function whenAllowed(v: Verdict, then: () => void): void {
  if (v === true) then();
  else if (v !== false) void v.then((ok) => { if (ok) then(); });
}

export function whenDenied(v: Verdict, then: () => void): void {
  if (v === false) then();
  else if (v !== true) void v.then((ok) => { if (!ok) then(); }, () => undefined);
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

export interface AlertCtx {
  activeIds: ReadonlySet<string>;
  targets: readonly string[];
  inGroup: (aid: string) => boolean;
  displayed: (aid: string, fanId: FanId | null | undefined) => boolean;
  inSplit: (aid: string, fanId: FanId, resolvedHere: boolean) => Verdict;
}

export interface AlertArrival {
  aid: string;
  money: boolean;
  newSubscriber?: boolean;
  fanId: FanId | null | undefined;
  resolvedHere?: boolean;
  anyFan?: boolean;
}

export const isCardAlert = (money: boolean, newSubscriber: boolean | undefined, fanId: FanId | null | undefined): boolean =>
  money || (newSubscriber === true && fanId != null);

export function alertInScope(ctx: AlertCtx, aid: string, cardAlert: boolean): boolean {
  return cardAlert ? ctx.activeIds.has(aid) : ctx.targets.includes(aid);
}

export function alertShows(ctx: AlertCtx, a: AlertArrival): Verdict {
  const cardAlert = isCardAlert(a.money, a.newSubscriber, a.fanId);
  if (!alertInScope(ctx, a.aid, cardAlert)) return false;
  if (!cardAlert) return (a.anyFan === true && a.fanId == null) || ctx.displayed(a.aid, a.fanId);
  if (!ctx.inGroup(a.aid)) return false;
  return a.fanId == null
    ? ctx.targets.includes(a.aid) && ctx.displayed(a.aid, null)
    : ctx.inSplit(a.aid, a.fanId, a.resolvedHere === true);
}

export function gateWhy(ctx: AlertCtx, a: AlertArrival): "scope" | "inbox" {
  return alertInScope(ctx, a.aid, isCardAlert(a.money, a.newSubscriber, a.fanId)) ? "inbox" : "scope";
}
