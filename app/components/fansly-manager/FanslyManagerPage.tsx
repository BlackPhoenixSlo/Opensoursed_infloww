"use client";

// The fansly_manager flag is UI only; the Relay checks every data route anyway.

import Link from "next/link";
import { useMemo } from "react";

import { FanslyCreator } from "@/components/fansly-manager/FanslyCreator";
import { FanslyEarnings } from "@/components/fansly-manager/FanslyEarnings";
import { FanslyHome } from "@/components/fansly-manager/FanslyHome";
import { FanslyLists } from "@/components/fansly-manager/FanslyLists";
import { FanslyMessages } from "@/components/fansly-manager/FanslyMessages";
import { FanslyNotifications } from "@/components/fansly-manager/FanslyNotifications";
import { FanslyProfile } from "@/components/fansly-manager/FanslyProfile";
import { FanslyScheduled } from "@/components/fansly-manager/FanslyScheduled";
import { FanslyVault } from "@/components/fansly-manager/FanslyVault";
import { NotAvailable } from "@/components/shell/NotAvailable";
import { useFlag } from "@/components/shell/useFlags";
import { EmptyState, IfCreatorSelect, InflowwPageHeader, useCreatorParam } from "@/components/ui/infloww";
import { useAccounts, useActiveAccounts } from "@/hooks/useAccounts";
import type { NavLink } from "@/lib/nav";
import { accountPlatform } from "@/lib/platform";
import { liveSession } from "@/lib/sessionConnectivity";
import { TableSkeleton } from "@/components/ui/Skeleton";

export const BODIES: Record<string, (p: { accountId: string }) => React.ReactNode> = {
  "/fansly-manager/home": FanslyHome,
  "/fansly-manager/profile": FanslyProfile,
  "/fansly-manager/vault": FanslyVault,
  "/fansly-manager/messages": FanslyMessages,
  "/fansly-manager/notifications": FanslyNotifications,
  "/fansly-manager/lists": FanslyLists,
  "/fansly-manager/scheduled": FanslyScheduled,
  "/fansly-manager/creator": FanslyCreator,
  "/fansly-manager/earning-statistics": FanslyEarnings,
};

export function FanslyManagerPage({ link }: { link: Pick<NavLink, "href" | "label" | "flag"> }) {
  const flagEnabled = useFlag(link.flag);
  const loaded = useAccounts().isSuccess;
  const active = useActiveAccounts();
  const accounts = useMemo(() => active.filter((a) => accountPlatform(a) === "fansly" && liveSession(a)), [active]);
  const [accountId, setAccountId] = useCreatorParam(accounts);
  const Body = BODIES[link.href];

  if (link.flag && flagEnabled === undefined) return <div className="p-4"><TableSkeleton rows={6} /></div>;
  if (link.flag && !flagEnabled) return <NotAvailable label={link.label} />;
  return (
    <div className="flex min-h-[calc(100dvh-var(--shell-top,56px))] flex-col bg-bg">
      <InflowwPageHeader
        title={link.label}
        extra={accounts.length > 0 && <IfCreatorSelect accounts={accounts} value={accountId} onChange={setAccountId} searchable />}
      />
      {accountId ? (
        <Body key={accountId} accountId={accountId} />
      ) : loaded && (
        <EmptyState
          kind="creator"
          className="mt-24"
          text="No Fansly creator is connected."
          action={<Link href="/creators" className="text-[14px] text-accent hover:text-accent-hover">Go to Manage creators</Link>}
        />
      )}
    </div>
  );
}
