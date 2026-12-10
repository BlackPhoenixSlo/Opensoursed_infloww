"use client";

import { useReducer, useRef, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";

import DeniedPageGate from "@/components/shell/DeniedPage";
import { DesktopUpdateBanner } from "@/components/shell/DesktopUpdateBanner";
import { DRAWER_CLOSED, drawerOn, drawerReducer } from "@/components/shell/drawerState";
import { FreeTrialExpiredModal } from "@/components/shell/FreeTrial";
import PlatformGate, { PlatformSync } from "@/components/shell/PlatformGate";
import Sidebar from "@/components/shell/Sidebar";
import TopBar from "@/components/shell/TopBar";
import { DeployNotice } from "@/components/DeployNotice";
import { useIsDesktop } from "@/hooks/useIsDesktop";
import { useExitGhost } from "@/hooks/useExitGhost";
import { OPEN_DIALOG, OS_EDGE_PX, useSwipe } from "@/hooks/useSwipe";
import { hasCreatorColumn, isPopoutRoute } from "@/lib/nav";
import { AllPlatformsContext } from "@/lib/platform";

const SIDEBAR_ID = "app-sidebar";
const DRAWER_ID = "app-sidebar-drawer";

export default function FullAppShell({
  pathname,
  children,
}: {
  pathname: string;
  children: React.ReactNode;
}) {
  const docked = useIsDesktop();
  const ofRail = hasCreatorColumn(pathname) || pathname === "/settings" || pathname.startsWith("/settings/");
  const locked = docked && ofRail;
  const [collapsed, setCollapsed] = useState(false);
  const [drawer, dispatchDrawer] = useReducer(drawerReducer, DRAWER_CLOSED);
  const drawerIs = docked ? "closed" : drawerOn(drawer, pathname);
  const drawerShown = drawerIs !== "closed";
  const drawerOpen = drawerIs === "open";
  const drawerRef = useRef<HTMLDivElement>(null);
  const backdropRef = useRef<HTMLDivElement>(null);
  useSwipe(null, {
    enabled: !docked && !drawerShown, dir: "right", onSwipe: () => dispatchDrawer({ type: "open", path: pathname }),
    edgeGuard: OS_EDGE_PX, ignoreWhile: OPEN_DIALOG,
  });
  useSwipe(null, {
    enabled: drawerShown, dir: "left", onSwipe: () => dispatchDrawer({ type: "slid" }),
    sheet: { panel: drawerRef, backdrop: backdropRef, onLetGo: () => dispatchDrawer({ type: "letGo" }) },
  });
  useExitGhost(drawerShown, backdropRef, drawerRef);

  return (
    <>
      <TopBar
        onToggleSidebar={() => {
          if (locked) return;
          if (docked) setCollapsed((c) => !c);
          else dispatchDrawer({ type: "toggle", path: pathname });
        }}
        sidebarExpanded={locked ? false : docked ? !collapsed : drawerOpen}
        sidebarId={docked ? SIDEBAR_ID : DRAWER_ID}
        sidebarLocked={locked}
      />
      <div className="flex bg-chrome">
        <Sidebar
          id={SIDEBAR_ID}
          collapsed={ofRail || collapsed}
          className="hidden lg:flex sticky top-[var(--chrome-top)] h-[calc(100dvh-var(--chrome-top))]"
        />
        <Dialog.Root
          open={drawerOpen}
          onOpenChange={(open) => { if (!open) dispatchDrawer({ type: "close" }); }}
        >
          {drawerShown && <Dialog.Portal forceMount>
            <Dialog.Overlay ref={backdropRef} className="pop-backdrop lg:hidden fixed inset-0 z-40 bg-black/50" />
            <Dialog.Content
              ref={drawerRef}
              id={DRAWER_ID}
              aria-describedby={undefined}
              className="sheet-left lg:hidden fixed inset-y-0 left-0 z-50 flex max-w-[85vw] outline-none before:absolute before:inset-y-0 before:right-full before:w-32 before:bg-chrome"
            >
              <Dialog.Title className="sr-only">Menu</Dialog.Title>
              <Sidebar
                className="flex h-dvh pt-[max(0.75rem,env(safe-area-inset-top))] pb-[max(1rem,env(safe-area-inset-bottom))]"
                onNavigate={() => dispatchDrawer({ type: "close" })}
              />
            </Dialog.Content>
          </Dialog.Portal>}
        </Dialog.Root>
        {/* overflow-clip, not hidden: the window still scrolls, so sticky headers in the page hold. */}
        <main className="flex-1 min-w-0 bg-bg rounded-tl-xl overflow-clip">
          <AllPlatformsContext value={isPopoutRoute(pathname)}>
            <DeniedPageGate>{children}</DeniedPageGate>
          </AllPlatformsContext>
        </main>
      </div>
      <FreeTrialExpiredModal />
      <PlatformSync />
      <PlatformGate />
      <DesktopUpdateBanner />
      <DeployNotice />
    </>
  );
}
