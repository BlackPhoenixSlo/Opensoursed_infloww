"use client";


import { useEffect, useRef, useState } from "react";
import { Users } from "lucide-react";

import { NotificationBell, type OpenNotificationFan } from "@/components/NotificationBell";
import { LazyMassMessageComposer } from "@/components/compose/LazyMassMessageComposer";
import { useScope } from "@/contexts/ScopeContext";
import { useCanOrFallback } from "@/hooks/useCan";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { OnlineFansPanel } from "./OnlineFansPanel";
import type { FanTab } from "./useFanTabs";

const G = MP.fanList;
const PANEL = MP.ours.FanListButtons.panel;

const BELL = { button: G.button, icon: G.buttonIcon, badge: G.notifBadge, panel: MP.ours.FanListButtons.notifPanel };

export function FanListButtons({ rowAccountIds, onOpenFan, onOpenOnlineFan }: {
  rowAccountIds: readonly string[];
  onOpenFan: OpenNotificationFan;
  onOpenOnlineFan: (tab: FanTab) => void;
}) {
  const [shown, setShown] = useState<null | "online" | "compose">(null);
  const ref = useRef<HTMLDivElement | null>(null);
  const { scope } = useScope();
  const creatorId = scope.kind === "model" ? scope.accountId : null;
  const massOnline = useCanOrFallback(creatorId, "mass_message");
  const open = shown === "online";

  useEffect(() => {
    if (!open) return;
    const onClick = (e: PointerEvent) => {
      if (!ref.current?.contains(e.target as Node)) setShown(null);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setShown(null); };
    document.addEventListener("pointerdown", onClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div className={cn(G.buttons, "relative flex")}>
      <div ref={ref} className="flex flex-1">
        <button
          type="button"
          aria-expanded={open}
          aria-haspopup="dialog"
          onClick={() => setShown(open ? null : "online")}
          title="Fans online now"
          className={cn(
            G.button, open && G.buttonPressed,
            "relative flex flex-1 items-center justify-center bg-accent text-white hover:bg-accent-hover ring-fg",
          )}
        >
          <Users aria-hidden className={G.buttonIcon} />
          Online Fans
        </button>
        {open && (
          <OnlineFansPanel
            className={PANEL}
            accountIds={creatorId ? [creatorId] : rowAccountIds}
            showCreator={!creatorId}
            onOpenFan={(tab) => { setShown(null); onOpenOnlineFan(tab); }}
            onMessageAll={creatorId && massOnline ? () => setShown("compose") : undefined}
          />
        )}
      </div>
      <NotificationBell variant="messages-pro" onOpenFan={onOpenFan} classNames={BELL} />
      {shown === "compose" && creatorId && (
        <LazyMassMessageComposer mode="online" forcedAccountId={creatorId} onClose={() => setShown(null)} />
      )}
    </div>
  );
}
