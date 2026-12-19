"use client";

import { AutomatedMessageCards } from "@/components/growth/AutomatedMessagesTab";
import CreateMessage from "@/components/growth/CreateMessagePopUp";
import { useActiveAccounts } from "@/hooks/useAccounts";

export function HeaderCreatePopUp({
  open,
  onClose,
  accountId: scopedAccountId = null,
}: {
  open: boolean;
  onClose: () => void;
  accountId?: string | null;
}) {
  const firstAccountId = useActiveAccounts()[0]?.id ?? null;
  const accountId = scopedAccountId ?? firstAccountId;
  return (
    <CreateMessage
      open={open}
      onClose={onClose}
      accountId={scopedAccountId}
      automatedMessageCards={<AutomatedMessageCards accountId={accountId} />}
    />
  );
}
