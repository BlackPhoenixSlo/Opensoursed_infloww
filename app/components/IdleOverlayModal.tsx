"use client";

import { createPortal } from "react-dom";

import { IfButton } from "@/components/ui/ifControls";
import { IfModal } from "@/components/ui/ifModal";
import { BRAND_NAME } from "@/lib/brand";

const stay = () => {};

export function IdleOverlayModal() {
  return createPortal(
    <div data-idle-overlay className="relative z-[80]">
      <IfModal title={`${BRAND_NAME} has gone idle due to inactivity`} width={416} closable={false} keyboard={false}
        onClose={stay} footer={<IfButton variant="primary">Return to {BRAND_NAME}</IfButton>}>
        <p className="text-fg-dim">Live updates are paused until you return.</p>
      </IfModal>
    </div>,
    document.body,
  );
}
