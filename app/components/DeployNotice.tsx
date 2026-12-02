"use client";

import { useEffect, useRef, useState } from "react";
import { CircleCheck, X } from "lucide-react";

import { IfButton } from "@/components/ui/infloww";
import { IF_MODAL_BOX, IfModal } from "@/components/ui/ifModal";
import { BRAND_NAME } from "@/lib/brand";
import {
  buildChanged, deployNotice, dispatchDeployNotice, DONE_TOAST_MS, fmtCountdown, fromFrame, LINGER_MS, linkStep,
  useDeployNotice,
} from "@/lib/deployNotice";
import { eventBus } from "@/lib/events";
import { useRelayUpdating } from "@/lib/relayUpdating";
import { cn } from "@/lib/utils";

const FLOAT = "fixed left-1/2 -translate-x-1/2 top-[calc(var(--shell-top,0px)+12px)] z-[45]";

export function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const tick = () => setNow(Date.now());
    const first = setTimeout(tick, 0);
    const t = setInterval(tick, 1_000);
    return () => { clearTimeout(first); clearInterval(t); };
  }, [active]);
  return now;
}

function useDeployFeed(): void {
  const updating = useRelayUpdating();
  const link = useRef({ updating, live: false, wasLive: false });
  const run = useRef(() => {
    const step = linkStep(deployNotice(), link.current);
    if (step === "down") dispatchDeployNotice({ type: "down" });
    if (step === "back") void buildChanged().then((c) => dispatchDeployNotice({ type: "back", buildChanged: c }));
  });
  useEffect(() => {
    const offFrame = eventBus.on("deploy_notice", (e) => {
      const a = fromFrame(e);
      if (a) dispatchDeployNotice(a);
    });
    const offState = eventBus.onStateChange((live) => {
      link.current = { ...link.current, live, wasLive: link.current.wasLive || live };
      run.current();
    });
    return () => { offFrame(); offState(); };
  }, []);
  useEffect(() => {
    link.current = { ...link.current, updating };
    run.current();
  }, [updating]);
}

export function DeployNotice() {
  useDeployFeed();
  const n = useDeployNotice();
  const now = useNow(n.phase === "pre" && n.open);
  useEffect(() => {
    if (n.phase === "done" && !n.reload) {
      const t = setTimeout(() => dispatchDeployNotice({ type: "close" }), DONE_TOAST_MS);
      return () => clearTimeout(t);
    }
    if (n.phase !== "pre") return;
    const left = Math.max(0, n.until - Date.now());
    const collapse = n.open ? setTimeout(() => dispatchDeployNotice({ type: "ok" }), left) : undefined;
    const expire = setTimeout(() => dispatchDeployNotice({ type: "expire" }), left + LINGER_MS);
    return () => { clearTimeout(collapse); clearTimeout(expire); };
  }, [n]);

  if (n.phase === "pre") {
    return n.open ? <PrePopup left={n.until - now} total={n.total} /> : null;
  }
  if (n.phase === "done") {
    return (
      <div role="status" data-deploy-notice="done"
        className={cn(FLOAT, IF_MODAL_BOX, "flex w-[min(440px,calc(100vw-32px))] items-center gap-3 border border-border py-3 pl-4 pr-3")}>
        <CircleCheck className="h-5 w-5 shrink-0 text-ok" aria-hidden />
        <p className="min-w-0 flex-1 text-[14px] text-fg">
          {BRAND_NAME} updated{" "}
          <span className="text-fg/70">— {n.reload ? "reload to get the latest version" : "you're on the latest version"}</span>
        </p>
        {n.reload && (
          <IfButton variant="primary" onClick={() => window.location.reload()}>Reload</IfButton>
        )}
        <button type="button" aria-label="Close" onClick={() => dispatchDeployNotice({ type: "close" })}
          className="grid h-6 w-6 shrink-0 place-items-center rounded text-fg/70 hover:text-fg">
          <X className="h-4 w-4" aria-hidden />
        </button>
      </div>
    );
  }
  return null;
}

function PrePopup({ left, total }: { left: number; total: number }) {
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
      <div data-deploy-notice="pre" className="space-y-4">
        <p className="leading-[22px] text-fg/70">
          Please wait about 5 minutes while it restarts. Finish the message you&apos;re typing; sending pauses during the update.
        </p>
        <div className="h-1 overflow-hidden rounded-full bg-nav-surface" aria-hidden>
          <div className="h-full rounded-full bg-accent transition-[width] duration-1000 ease-linear" style={{ width: `${pct}%` }} />
        </div>
      </div>
    </IfModal>
  );
}
