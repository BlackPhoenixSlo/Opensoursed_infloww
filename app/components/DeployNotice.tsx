"use client";

import { useEffect, useRef } from "react";
import { CircleCheck, X } from "lucide-react";

import { IfButton } from "@/components/ui/ifControls";
import { IF_MODAL_BOX } from "@/components/ui/ifModalBox";
import { useScopeAccountId } from "@/contexts/ScopeContext";
import { useNow } from "@/hooks/useNow";
import { useUpdateWait } from "@/hooks/useVisibleWait";
import { BRAND_NAME } from "@/lib/brand";
import {
  dispatchDeployNotice, fromFrame, pollDeployBuild, useDeployNotice,
} from "@/lib/deployNotice";
import { eventBus } from "@/lib/events";
import { enqueueIdleChunks } from "@/lib/idlePreload";
import { lazyModule, preloadQuietly, useLazyModuleState } from "@/lib/lazyModule";
import { reloadFor } from "@/lib/reloadCause";
import { watchStaleBuild } from "@/lib/staleTab";
import { cn } from "@/lib/utils";

const FLOAT = "fixed left-1/2 -translate-x-1/2 top-[calc(var(--shell-top,0px)+12px)] z-[45]";
const POPUP_LOAD_MS = 4_000;

export const prePopupMod = lazyModule(() => import("./DeployPrePopup"));
export const updateEpisodeMod = lazyModule(() => import("@/hooks/useUpdateEpisode"));

export function DeployNotice() {
  useEffect(() => eventBus.on("deploy_notice", (event) => {
    const action = fromFrame(event);
    if (action) dispatchDeployNotice(action);
  }), []);
  useEffect(() => watchStaleBuild(), []);
  useEffect(() => enqueueIdleChunks([prePopupMod], 3), []);
  const n = useDeployNotice();
  const popupOpen = n.phase === "pre" && n.open;
  const popup = useLazyModuleState(prePopupMod, popupOpen, false);
  useLazyModuleState(updateEpisodeMod, n.phase === "done", false);
  const popupMissing = popupOpen && !popup.mod;
  useEffect(() => {
    if (!popupMissing) return;
    const t = setTimeout(() => { if (!prePopupMod.current) dispatchDeployNotice({ type: "ok" }); },
      popup.failed ? 0 : POPUP_LOAD_MS);
    return () => clearTimeout(t);
  }, [popupMissing, popup.failed]);
  const accountId = useScopeAccountId();
  const doneRef = useRef<HTMLDivElement>(null);
  const leaveDone = useUpdateWait(n.phase === "done" ? "wait.update.done" : null, doneRef, accountId);
  const now = useNow(popupOpen);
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
    return n.open && popup.mod ? <popup.mod.PrePopup left={n.until - now} total={n.total} accountId={accountId} /> : null;
  }
  if (n.phase === "done") {
    const preloadFlush = () => preloadQuietly(updateEpisodeMod);
    return (
      <div ref={doneRef} role="status" data-deploy-notice="done"
        className={cn(FLOAT, IF_MODAL_BOX, "flex w-[min(440px,calc(100vw-32px))] items-center gap-3 border border-border py-3 pl-4 pr-3")}>
        <CircleCheck className="h-5 w-5 shrink-0 text-ok" aria-hidden />
        <p className="min-w-0 flex-1 text-[14px] text-fg">
          {BRAND_NAME} updated{" "}
          <span className="text-fg/70">— reload to get the latest version</span>
        </p>
        <IfButton
          variant="primary"
          onPointerEnter={preloadFlush}
          onFocus={preloadFlush}
          onClick={() => { updateEpisodeMod.current?.episodeFlush(); leaveDone(); reloadFor("deploy_notice"); }}
        >
          Reload
        </IfButton>
        <button type="button" aria-label="Close" onClick={() => dispatchDeployNotice({ type: "close" })}
          className="grid h-6 w-6 shrink-0 place-items-center rounded text-fg/70 hover:text-fg">
          <X className="h-4 w-4" aria-hidden />
        </button>
      </div>
    );
  }
  return null;
}
