"use client";

import type { ReactNode } from "react";
import { createPortal } from "react-dom";

import { IfButton, IfModal } from "@/components/ui/infloww";
import { MP } from "@/lib/messagesPro";
import { PPV_MODAL_WIDTH } from "@/lib/messagesProOurs";
import { cn } from "@/lib/utils";
import { useInflowwPalette } from "./InflowwPalette";

const RULE = "border-[var(--inf-rule,var(--color-border))]";

export function PpvChartModal({ keyboard, onClose, children }: { keyboard: boolean; onClose: () => void; children: ReactNode }) {
  const palette = useInflowwPalette();
  return createPortal(
    <div style={palette} className="contents">
      <IfModal
        title="Spending habits"
        width={PPV_MODAL_WIDTH}
        closable={false}
        keyboard={keyboard}
        onClose={onClose}
        footer={
          <div className={cn(MP.ours.FanDrawer.ppvModalFoot, "flex flex-1 justify-end", RULE)}>
            <IfButton onClick={onClose}>Close</IfButton>
          </div>
        }
      >
        <hr className={cn(MP.ours.FanDrawer.ppvModalRule, RULE)} />
        {children}
      </IfModal>
    </div>,
    document.body,
  );
}
