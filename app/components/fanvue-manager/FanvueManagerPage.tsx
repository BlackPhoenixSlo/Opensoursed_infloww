"use client";

import { notifyManager, useQuery, useQueryClient } from "@tanstack/react-query";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useMemo, useSyncExternalStore, type ComponentType, type ReactNode } from "react";

import { CreatorsAction } from "@/components/shell/NoCreators";
import { EmptyState, IfCreatorSelect, InflowwPageHeader } from "@/components/ui/infloww";
import { Skeleton } from "@/components/ui/Skeleton";
import { useAccounts, useActiveAccounts } from "@/hooks/useAccounts";
import { withCreator } from "@/lib/creatorHref";
import { FIXTURE_ACCOUNT } from "@/lib/fanvueFixtures";
import { fanvueRosterSettled, inventoryRow, isFanvueAccount, type InventoryKey } from "@/lib/fanvueManagerRoute";
import { fanvueFixturesOn, fanvueQuery, readFailure, useFanvueReads } from "@/lib/fanvueReads";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import type { AccountMeta } from "@/lib/relayTypes";
import { liveSession } from "@/lib/sessionConnectivity";
import { useManagerControl } from "@/lib/useManagerControl";

import { FanvueAvatar } from "./FanvueAvatar";
import { FanvueCreatorProvider } from "./fanvueCreator";
import { FanvueEarnings, FanvueEarningsList } from "./FanvueEarnings";
import { FanvueAutomations } from "./FanvueFullAi";
import { FanvueGreyed, FanvueHub, HubBackLink } from "./FanvueGenericPages";
import { FanvueHome } from "./FanvueHome";
import { FanvueInsights } from "./FanvueInsights";
import { FanvueCustomListMembers, FanvueLists, FanvueSmartListMembers } from "./FanvueLists";
import { FanvueMassMessages } from "./FanvueMassMessages";
import { FanvueMessages } from "./FanvueMessages";
import { FanvueNotifications } from "./FanvueNotifications";
import { FanvueAccountInfo, FanvueProfile, FanvueProfileInfo } from "./FanvueProfile";
import { FanvueQueue, FanvueQueueDay } from "./FanvueQueue";
import { FanvueSettingsAccount } from "./FanvueSettingsAccount";
import { FanvueTopSpenders } from "./FanvueTopSpenders";
import { FanvueTrackingLinks } from "./FanvueTrackingLinks";
import { FanvueVault } from "./FanvueVault";

export const PAGE_BODIES: Partial<Record<InventoryKey, ComponentType>> = {
  "/home": FanvueHome,
  "/{username}": FanvueProfile,
  "/myprofile/edit/profile-info": FanvueProfileInfo,
  "/settings/account/info": FanvueAccountInfo,
  "/insights": FanvueInsights,
  "/insights/top-spenders": FanvueTopSpenders,
  "/notifications/{type}": FanvueNotifications,
  "/messages": FanvueMessages,
  "/vault": FanvueVault,
  "/queue": FanvueQueue,
  "/queue/{isoDay}": FanvueQueueDay,
  "/mass-messages": FanvueMassMessages,
  "/settings/payouts/earnings-and-payouts": FanvueEarnings,
  "/settings/payouts/earnings-and-payouts/list": FanvueEarningsList,
  "/lists": FanvueLists,
  "/lists/{smartList}": FanvueSmartListMembers,
  "/lists/custom/{uuid}": FanvueCustomListMembers,
  "/tracking-links": FanvueTrackingLinks,
  "/settings/account": FanvueSettingsAccount,
  "/automations": FanvueAutomations,
};

const PAGE_SHELL = "flex min-h-[calc(100dvh-var(--shell-top,56px))] flex-col bg-bg";

export function FanvueManagerPage({ pageKey, title }: { pageKey: InventoryKey; title: string }) {
  const row = inventoryRow(pageKey);
  if (row?.kind === "hub" || row?.kind === "greyed") {
    return (
      <div className={PAGE_SHELL}>
        <InflowwPageHeader title={title} className="h-auto min-h-12 py-2 max-lg:px-4" />
        {row.hub && <HubBackLink hub={row.hub} />}
        {row.kind === "hub" ? <FanvueHub pattern={pageKey} /> : <FanvueGreyed pattern={pageKey} />}
      </div>
    );
  }
  return <CreatorPage pageKey={pageKey} title={title} hub={row?.hub} />;
}

function CreatorPage({ pageKey, title, hub }: { pageKey: InventoryKey; title: string; hub?: InventoryKey }) {
  const fixtures = fanvueFixturesOn();
  const roster = useAccounts();
  const loaded = roster.isSuccess;
  const rosterSettled = loaded && roster.fetchStatus !== "fetching" && fanvueRosterSettled(roster.data);
  const active = useActiveAccounts();
  const candidates = useMemo(
    () => (fixtures ? [FIXTURE_ACCOUNT] : active.filter((a) => isFanvueAccount(a) && liveSession(a))),
    [fixtures, active],
  );
  const [accountId, setAccountId] = useCreatorFromUrl(candidates);
  const anyDead = !fixtures && active.some((a) => isFanvueAccount(a) && a.session_dead_at && (!accountId || a.id === accountId));
  const account = candidates.find((a) => a.id === accountId);
  const pick = useManagerControl("shell#creator");
  const Body = PAGE_BODIES[pageKey] ?? NoBody;
  const allowLegacyChat = (fixtures || rosterSettled) && candidates.length === 1;
  const creator = useMemo(() => account && { accountId: account.id, account, allowLegacyChat }, [account, allowLegacyChat]);

  const fill = pageKey === "/messages";

  return (
    <div className={fill ? "flex h-[calc(var(--vvh,100dvh)-var(--shell-top,56px))] flex-col bg-bg" : PAGE_SHELL}>
      <InflowwPageHeader
        title={title}
        className="h-auto min-h-12 flex-wrap gap-y-2 py-2 max-lg:gap-x-0 max-lg:px-4"
        extra={pick && candidates.length > 0 && (
          <div className="relative" {...pick.props}>
            <IfCreatorSelect accounts={candidates} value={accountId} onChange={setAccountId} placeholder="Select creator" searchable />
            {pick.note}
          </div>
        )}
        actions={account && <HeaderIdentity key={account.id} account={account} />}
      />
      {hub && <HubBackLink hub={hub} />}
      {creator ? (
        <FanvueCreatorProvider key={creator.accountId} value={creator}>
          <RelinkGate accountId={creator.accountId} fill={fill}><Body /></RelinkGate>
        </FanvueCreatorProvider>
      ) : (fixtures || loaded) && (anyDead ? <ReconnectState /> : (
        <EmptyState kind="creator" className="mt-24" text={accountId ? "This Fanvue creator is unavailable." : "No Fanvue creator is connected."} action={<ManageCreators />} />
      ))}
    </div>
  );
}

const NoBody = () => null;

function useCreatorFromUrl(candidates: AccountMeta[]): [string | null, (accountId: string) => void] {
  const router = useRouter();
  const pathname = usePathname() ?? "";
  const search = useSearchParams();
  const want = search?.get("creator") ?? null;
  const id = want && (search?.get("chat") || candidates.some((a) => a.id === want))
    ? want : candidates[0]?.id ?? null;
  const pick = useCallback((next: string) => router.replace(withCreator(pathname, next), { scroll: false }), [router, pathname]);
  return [id, pick];
}

function HeaderIdentity({ account }: { account: AccountMeta }) {
  const reads = useFanvueReads(account.id);
  const q = useQuery(fanvueQuery(reads, account.id, "me"));
  if (q.isPending) {
    return (
      <div data-testid="fanvue-identity" className="hidden items-center gap-2 lg:flex">
        <Skeleton className="size-8 rounded-full" />
        <Skeleton className="hidden h-3 w-24 lg:block" />
      </div>
    );
  }
  const me = !q.error && (q.data?.name || q.data?.username) ? q.data : null;
  const name = me?.name || account.nickname || "";
  return (
    <div data-testid="fanvue-identity" className="hidden min-w-0 items-center gap-2 lg:flex">
      <FanvueAvatar src={me ? proxyImage(me.avatar, account.id, null, thumbWidth(32), "cover") : ""} name={name} className="size-8" />
      <div className="hidden min-w-0 lg:block">
        <p className="truncate text-[14px] font-medium text-fg">{name}</p>
        {me?.username && <p className="truncate text-[12px] text-fg-dim">@{me.username}</p>}
      </div>
    </div>
  );
}

function useRelink(accountId: string): boolean {
  const cache = useQueryClient().getQueryCache();
  const subscribe = useCallback((cb: () => void) => cache.subscribe(notifyManager.batchCalls(cb)), [cache]);
  const snapshot = useCallback(
    () => cache.findAll({ queryKey: ["fanvue-manager", accountId] }).some((q) =>
      q.state.status === "error" && q.getObserversCount() > 0 && readFailure(q.state.error).kind === "relink"),
    [cache, accountId],
  );
  return useSyncExternalStore(subscribe, snapshot, () => false);
}

function RelinkGate({ accountId, fill, children }: { accountId: string; fill?: boolean; children: ReactNode }) {
  const relink = useRelink(accountId);
  return (
    <>
      {relink && <ReconnectState />}
      <div hidden={relink} className={relink || !fill ? undefined : "flex min-h-0 flex-1 flex-col"}>{children}</div>
    </>
  );
}

const ReconnectState = () => (
  <EmptyState kind="creator" className="mt-24" text="Reconnect Fanvue" action={<ManageCreators />}
    help={<p className="mt-1 text-[14px] text-fg-dim">This creator&apos;s Fanvue connection needs to be linked again.</p>} />
);

function ManageCreators() {
  const c = useManagerControl("shell#manage-creators");
  if (!c) return null;
  return (
    <span className="relative inline-flex">
      <CreatorsAction label="Manage creators" className="text-[14px] text-accent hover:text-accent-hover" {...c.props} />
      {c.note}
    </span>
  );
}
