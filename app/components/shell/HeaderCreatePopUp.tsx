"use client";

import { AutomatedMessageCards } from "@/components/growth/AutomatedMessagesTab";
import CreateMessage from "@/components/growth/CreateMessagePopUp";
import { useActiveAccounts } from "@/hooks/useAccounts";
import { accountPlatform, can, type AccountPlatform } from "@/lib/platform";
import type { AccountMeta } from "@/lib/relay";

export function HeaderCreatePopUp({
  open,
  onClose,
  accountId: scopedAccountId = null,
  accounts,
  scopePlatforms,
}: {
  open: boolean;
  onClose: () => void;
  accountId?: string | null;
  accounts?: readonly Pick<AccountMeta, "platform" | "live_check">[];
  scopePlatforms?: readonly AccountPlatform[];
}) {
  const active = useActiveAccounts();
  const firstOfAccountId = active.find((a) => can(accountPlatform(a), "mass_message"))?.id ?? active[0]?.id ?? null;
  const accountId = scopedAccountId ?? firstOfAccountId;
  return (
    <CreateMessage
      open={open}
      onClose={onClose}
      accountId={scopedAccountId}
      accounts={accounts}
      scopePlatforms={scopePlatforms}
      automatedMessageCards={<AutomatedMessageCards accountId={accountId} />}
    />
  );
}
