"use client";

import { useRef } from "react";

import { IfButton } from "@/components/ui/ifControls";
import { IfModal } from "@/components/ui/ifModal";
import { useUpdateWait } from "@/hooks/useVisibleWait";
import { BRAND_NAME } from "@/lib/brand";
import { dispatchDeployNotice, fmtCountdown } from "@/lib/deployNotice";

export function PrePopup({ left, total, accountId }: { left: number; total: number; accountId: string | null }) {
  const ref = useRef<HTMLDivElement>(null);
  useUpdateWait("wait.update.modal", ref, accountId);
  const ok = () => dispatchDeployNotice({ type: "ok" });
  const pct = total > 0 ? Math.max(0, Math.min(100, (left / total) * 100)) : 0;
  return (
    <IfModal
      width={440}
      closable={false}
      keyboard
      onClose={ok}
      title={<>{BRAND_NAME} is updating in <span className="tabular-nums">{fmtCountdown(left)}</span></>}
      footer={<IfButton variant="primary" onClick={ok} autoFocus>OK</IfButton>}
    >
      <div ref={ref} data-deploy-notice="pre" className="space-y-4">
        <p className="leading-[22px] text-fg/70">
          Please wait about 5 minutes while it restarts. Finish the message you&apos;re typing; sends may fail during the restart.
        </p>
        <div className="h-1 overflow-hidden rounded-full bg-nav-surface" aria-hidden>
          <div className="h-full rounded-full bg-accent transition-[width] duration-1000 ease-linear" style={{ width: `${pct}%` }} />
        </div>
      </div>
    </IfModal>
  );
}
