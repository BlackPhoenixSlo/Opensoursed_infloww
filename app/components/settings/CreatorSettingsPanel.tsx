"use client";


import { useState, type ReactNode } from "react";

import { useScope } from "@/contexts/ScopeContext";
import { useAccounts, useActiveAccounts } from "@/hooks/useAccounts";
import { SettingsPanel } from "@/components/settings/SettingsPanel";
import { EmptyState, IfCreatorSelect } from "@/components/ui/infloww";
import { Skeleton } from "@/components/ui/Skeleton";

import { canAccount, type Capability } from "@/lib/platform";

export function CreatorSettingsPanel({ title, emptyText, card, linked = null, capability }: {
  title: string;
  emptyText: string;
  card: (accountId: string) => ReactNode;
  linked?: string | null;
  capability?: Capability;
}) {
  const { accountId: scoped } = useScope();
  const active = useActiveAccounts();
  const excluded = new Set(capability
    ? active.filter((account) => !canAccount(account, capability)).map((account) => account.id)
    : []);
  const accounts = active.filter((account) => !excluded.has(account.id));
  const accountsLoading = useAccounts().isLoading;
  const [picked, setPicked] = useState<string | null>(null);
  const inPicker = (id: string | null) => id && accounts.some((a) => a.id === id) ? id : null;
  const ok = (id: string | null) => id && !excluded.has(id) ? id : null;
  const accountId = ok(picked) ?? inPicker(linked) ?? ok(scoped) ?? accounts[0]?.id ?? null;
  const picker = accounts.length > 0 && <IfCreatorSelect accounts={accounts} value={accountId} onChange={setPicked} />;
  return (
    <SettingsPanel title={title} actions={picker}>
      {accountId ? (
        <div key={accountId} className="max-w-xl">{card(accountId)}</div>
      ) : accountsLoading ? (
        <div className="max-w-xl space-y-3" aria-busy="true"><Skeleton className="h-4 w-40" /><Skeleton className="h-10 w-full" /></div>
      ) : (
        <EmptyState kind="data" text={emptyText} className="h-[260px]" />
      )}
    </SettingsPanel>
  );
}
