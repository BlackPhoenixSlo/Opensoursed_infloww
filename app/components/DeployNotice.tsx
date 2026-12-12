"use client";

import { useEffect, useRef } from "react";
import { CircleCheck, X } from "lucide-react";

import { IfButton } from "@/components/ui/ifControls";
import { IF_MODAL_BOX, IfModal } from "@/components/ui/ifModal";
import { useScopeAccountId } from "@/contexts/ScopeContext";
import { useNow } from "@/hooks/useNow";
import { episodeFlush } from "@/hooks/useUpdateEpisode";
import { useUpdateWait } from "@/hooks/useVisibleWait";
import { BRAND_NAME } from "@/lib/brand";
import {
  dispatchDeployNotice, fmtCountdown, fromFrame, pollDeployBuild,
  useDeployNotice,
} from "@/lib/deployNotice";
import { eventBus } from "@/lib/events";
import { reloadFor } from "@/lib/reloadCause";
import { watchStaleBuild } from "@/lib/staleTab";
import { cn } from "@/lib/utils";

const FLOAT = "fixed left-1/2 -translate-x-1/2 top-[calc(var(--shell-top,0px)+12px)] z-[45]";

export function DeployNotice() {
  useEffect(() => eventBus.on("deploy_notice", (event) => {
    const action = fromFrame(event);
    if (action) dispatchDeployNotice(action);
  }), []);
  useEffect(() => watchStaleBuild(), []);
  const n = useDeployNotice();
  const accountId = useScopeAccountId();
  const doneRef = useRef<HTMLDivElement>(null);
  const leaveDone = useUpdateWait(n.phase === "done" ? "wait.update.done" : null, doneRef, accountId);
  const now = useNow(n.phase === "pre" && n.open);
  const until = n.phase === "pre" ? n.until : null;
  const expires = n.phase === "pre" ? n.expires : null;
  useEffect(() => {
    if (until == null || expires == null) return;
    const deadline = setTimeout(() => dispatchDeployNotice({ type: "deadline", until }), Math.max(0, until - Date.now()));
    const expire = setTimeout(() => dispatchDeployNotice({ type: "expire", until }), Math.max(0, expires - Date.now()));
    const stop = pollDeployBuild(until, expires);
    return () => { stop(); clearTimeout(deadline); clearTimeout(expire); };
  }, [until, expires]);

  if (n.phase === "pre") {
    return n.open ? <PrePopup left={n.until - now} total={n.total} accountId={accountId} /> : null;
  }
  if (n.phase === "done") {
    return (
      <div ref={doneRef} role="status" data-deploy-notice="done"
        className={cn(FLOAT, IF_MODAL_BOX, "flex w-[min(440px,calc(100vw-32px))] items-center gap-3 border border-border py-3 pl-4 pr-3")}>
        <CircleCheck className="h-5 w-5 shrink-0 text-ok" aria-hidden />
        <p className="min-w-0 flex-1 text-[14px] text-fg">
          {BRAND_NAME} updated{" "}
          <span className="text-fg/70">— reload to get the latest version</span>
        </p>
        <IfButton variant="primary" onClick={() => { episodeFlush(); leaveDone(); reloadFor("deploy_notice"); }}>Reload</IfButton>
        <button type="button" aria-label="Close" onClick={() => dispatchDeployNotice({ type: "close" })}
          className="grid h-6 w-6 shrink-0 place-items-center rounded text-fg/70 hover:text-fg">
          <X className="h-4 w-4" aria-hidden />
        </button>
      </div>
    );
  }
  return null;
}

function PrePopup({ left, total, accountId }: { left: number; total: number; accountId: string | null }) {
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
