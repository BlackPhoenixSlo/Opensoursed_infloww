"use client";

import { useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";

import { useAppliedSettingsAfterMount } from "@/lib/appliedSettings";
import { IfButton } from "@/components/ui/ifControls";
import { IF_MODAL_BOX, IF_MODAL_MASK } from "@/components/ui/ifModal";
import { BUY_URL } from "@/lib/freeTrial";
import { useInNativeShell } from "@/lib/nativeShell";

export default function FreeTrialExpiredDialog() {
  const { settings, failed } = useAppliedSettingsAfterMount(true);
  const allowed = settings ? settings.preferences?.hide_trial_popup !== true : failed;
  const [closed, setClosed] = useState(false);
  const inShell = useInNativeShell();
  return (
    <Dialog.Root open={allowed && !closed && !inShell} onOpenChange={(o) => { if (!o) setClosed(true); }}>
      <Dialog.Portal>
        <Dialog.Overlay className={`fixed inset-0 z-[60] ${IF_MODAL_MASK}`} />
        <Dialog.Content
          className={`fixed left-1/2 top-1/2 z-[60] w-[416px] max-w-[calc(100vw-32px)] -translate-x-1/2 -translate-y-1/2 ${IF_MODAL_BOX}`}
        >
          <Dialog.Title className="px-6 pr-12 pt-[22px] text-[16px] font-semibold">Free trial exceeded</Dialog.Title>
          <Dialog.Close
            className="absolute right-4 top-4 grid h-6 w-6 place-items-center rounded text-muted hover:text-fg"
            aria-label="Close"
          >
            <X aria-hidden className="h-4 w-4" />
          </Dialog.Close>
          <Dialog.Description className="p-6 text-[14px] text-fg-dim">
            Your free trial has expired. Please{" "}
            <a href={BUY_URL} target="_blank" rel="noopener noreferrer" className="text-accent underline">
              click here to buy
            </a>
            .
          </Dialog.Description>
          <div className="flex justify-end gap-2 px-6 pb-5">
            <Dialog.Close asChild>
              <IfButton>Continue</IfButton>
            </Dialog.Close>
            <IfButton variant="primary" onClick={() => window.open(BUY_URL, "_blank", "noopener,noreferrer")}>
              Buy now
            </IfButton>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
