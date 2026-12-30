"use client";


import { memo, useEffect, useMemo, useRef, useState } from "react";
import { Users } from "lucide-react";

import { NotificationBell, type OpenNotificationFan } from "@/components/NotificationBell";
import { massMessageComposerMod } from "@/components/compose/massMessageChunk";
import { useScope } from "@/contexts/ScopeContext";
import { usePlatformAccounts } from "@/hooks/useAccounts";
import { useCanOrFallback } from "@/hooks/useCan";
import { useOnlineCapableIds } from "@/hooks/useOnlineSubscribers";
import { cellMode } from "@/lib/cellFlag";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { MassSendingCards, massSendingListMod } from "./MassSendingCards";
import type { FanTab } from "./useFanTabs";

const onlineFansPanelMod = lazyModule(() => import("./OnlineFansPanel"));
const createMessageMod = lazyModule(() => import("@/components/growth/CreateMessagePopUp"));

const G = MP.fanList;
const PANEL = MP.ours.FanListButtons.panel;

const BELL = { button: G.button, icon: G.buttonIcon, badge: G.notifBadge, panel: MP.ours.FanListButtons.notifPanel };

export const FanListButtons = memo(function FanListButtons({ rowAccountIds, onOpenFan, onOpenOnlineFan }: {
  rowAccountIds: readonly string[];
  onOpenFan: OpenNotificationFan;
  onOpenOnlineFan: (tab: FanTab) => void;
}) {
  const [shown, setShown] = useState<null | "online" | "compose">(null);
  const ref = useRef<HTMLDivElement | null>(null);
  const { scope } = useScope();
  const creatorId = scope.kind === "model" ? scope.accountId : null;
  const canMassMessage = useCanOrFallback(creatorId, "mass_message");
  const accountIds = useMemo(() => creatorId ? [creatorId] : rowAccountIds, [creatorId, rowAccountIds]);
  const accounts = usePlatformAccounts(undefined, cellMode());
  const scopedSig = creatorId ?? accounts.map((a) => a.id).join("\n");
  const scopedIds = useMemo(() => (scopedSig ? scopedSig.split("\n") : []), [scopedSig]);
  const canReadOnline = useOnlineCapableIds(accountIds).length > 0;
  const canMessageAll = creatorId && canReadOnline && canMassMessage;
  const open = canReadOnline && shown === "online";
  const onlinePanel = useLazyModule(onlineFansPanelMod, open);
  const composeFor = shown === "compose" && canMessageAll ? creatorId : null;
  const createMessage = useLazyModule(createMessageMod, composeFor !== null);
  const warmCompose = open && !!canMessageAll;

  useEffect(() => {
    if (!warmCompose) return;
    preloadQuietly(createMessageMod);
    preloadQuietly(massMessageComposerMod);
    preloadQuietly(massSendingListMod);
  }, [warmCompose]);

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
    <div>
      <MassSendingCards accountIds={scopedIds} />
      <div className={cn(G.buttons, "relative flex")}>
        <div ref={ref} className="flex flex-1">
          {canReadOnline && <button
            type="button"
            aria-expanded={open}
            aria-haspopup="dialog"
            onPointerEnter={() => preloadQuietly(onlineFansPanelMod)}
            onFocus={() => preloadQuietly(onlineFansPanelMod)}
            onClick={() => setShown(open ? null : "online")}
            title="Fans online now"
            className={cn(
              G.button, open && G.buttonPressed,
              "relative flex flex-1 items-center justify-center bg-accent text-white hover:bg-accent-hover ring-fg",
            )}
          >
            <Users aria-hidden className={G.buttonIcon} />
            Online Fans
          </button>}
          {open && onlinePanel && (
            <onlinePanel.OnlineFansPanel
              className={PANEL}
              accountIds={accountIds}
              showCreator={!creatorId}
              onOpenFan={(tab) => { setShown(null); onOpenOnlineFan(tab); }}
              onMessageAll={canMessageAll ? () => setShown("compose") : undefined}
            />
          )}
        </div>
        <NotificationBell variant="messages-pro" onOpenFan={onOpenFan} classNames={BELL} />
        {composeFor !== null && createMessage && (
          <createMessage.default
            open
            accountId={composeFor}
            initialView={{ mode: "standard", preset: { onlineOnly: true } }}
            onClose={() => setShown(null)}
          />
        )}
      </div>
    </div>
  );
});
