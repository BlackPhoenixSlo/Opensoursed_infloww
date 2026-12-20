"use client";

import * as Dialog from "@radix-ui/react-dialog";

import { IfButton } from "@/components/ui/infloww";
import { IF_MODAL_BOX, IF_MODAL_MASK } from "@/components/ui/ifModal";
import { CLOCK_TEXT } from "@/lib/shifts";

export default function ClockConfirmDialog({
  open,
  clockedIn,
  onOpenChange,
  onConfirm,
}: {
  open: boolean;
  clockedIn: boolean;
  onOpenChange: (open: boolean) => void;
  onConfirm: () => void;
}) {
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className={`fixed inset-0 z-50 ${IF_MODAL_MASK}`} />
        <Dialog.Content
          aria-describedby={undefined}
          className={`fixed left-1/2 top-1/2 z-[51] w-[416px] max-w-[calc(100vw-32px)] -translate-x-1/2 -translate-y-1/2 space-y-6 px-6 pb-5 pt-[22px] ${IF_MODAL_BOX}`}
        >
          <Dialog.Title className="text-[14px] font-normal">
            {clockedIn ? CLOCK_TEXT.confirmOut : CLOCK_TEXT.confirmIn}
          </Dialog.Title>
          <div className="flex justify-end gap-2">
            <Dialog.Close asChild>
              <IfButton>Cancel</IfButton>
            </Dialog.Close>
            <IfButton variant="primary" onClick={onConfirm}>
              Yes
            </IfButton>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
