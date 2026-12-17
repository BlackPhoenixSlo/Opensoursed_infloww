"use client";

import { useState } from "react";

import { AutomatedEditor, AutomatedMessageCards, type WiredTrigger } from "@/components/growth/AutomatedMessagesTab";
import CreateMessage from "@/components/growth/CreateMessagePopUp";
import { useActiveAccounts } from "@/hooks/useAccounts";

export function HeaderCreatePopUp({ open, onClose }: { open: boolean; onClose: () => void }) {
  const accountId = useActiveAccounts()[0]?.id ?? null;
  const [opened, setOpened] = useState<WiredTrigger | null>(null);
  return (
    <>
      <CreateMessage
        open={open}
        onClose={onClose}
        automatedMessageCards={<AutomatedMessageCards onOpen={setOpened} accountId={accountId} />}
      />
      {opened && <AutomatedEditor trigger={opened} accountId={accountId} onClose={() => setOpened(null)} />}
    </>
  );
}
