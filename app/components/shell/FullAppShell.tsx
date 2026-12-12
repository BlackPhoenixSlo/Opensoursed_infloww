"use client";

/**
 * FullAppShell — Infloww's chrome: top bar across the full width, the sidebar on
 * the left, the page on the right in a panel with a rounded top-left corner
 * set into the black chrome. At lg+ the sidebar is a sticky column the
 * top bar's collapse button folds to Infloww's 60px icon rail (the icons
 * stay); below lg it is an off-canvas drawer (a
 * Radix dialog: focus trap, Escape, backdrop click) opened from that same
 * button, or by a swipe right that starts anywhere on the page but the OS's
 * edge zones, outside any open dialog (`useSwipe`). The drawer closes on any
 * route change, or on a swipe left on it or its backdrop. That closing swipe
 * is an iOS sheet gesture: the drawer follows the finger and its backdrop
 * fades with it, and it closes when the release would carry it 75% out (or on
 * a flick); once that release lets it go its Radix layer is closed, so its
 * focus trap lets go (a tap on a field in the page during the slide keeps its
 * focus), while the drawer stays mounted to slide off (`drawerState`). Its
 * other holds (the page `aria-hidden`, scroll lock) go when it unmounts. The opening swipe does not
 * track the finger: on release the drawer slides in (CSS). Closed any other
 * way it leaves on a non-blocking copy (`useExitGhost`).
 *
 * On OF Manager (`hasCreatorColumn`) the docked sidebar is that icon rail,
 * locked: the toggle is disabled from lg up, as Infloww's OfManagerWrap
 * `toggleMenu(true, true)` does (docs/infloww-of-manager-rea.md §1.4). It is
 * read from the path, so the server render already draws the rail. Leaving OF
 * Manager brings back the sidebar as the user had it; below lg the drawer is
 * the full sidebar as everywhere. Settings locks the same rail: Infloww draws
 * its Settings as an overlay right of the 60px rail.
 *
 * Outside Messages Pro an expired free trial shows its nag once per
 * mount, i.e. once per app start (`FreeTrialExpiredModal`).
 *
 * Outside Messages Pro PlatformSync keeps the platform, the page and the scope
 * agreeing (a route, the selector, another window's switch), and PlatformGate
 * prompts a Fansly login in Fansly mode when no Fansly account has a session.
 * Messages Pro lists every platform's Creators (AllPlatformsContext).
 */

import { useReducer, useRef, useState } from "react";

import { ErrorBoundary } from "@/components/ErrorBoundary";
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
import { useLazyModule } from "@/lib/lazyModule";
import * as navData from "@/lib/navData";
import { navDataMod } from "@/lib/navDataLazy";
import { hasCreatorColumn, isPopoutRoute } from "@/lib/popoutRoute";
import { mobileDrawerMod } from "@/components/shell/shellChunks";

navDataMod.prime(navData);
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
  const drawerMod = useLazyModule(mobileDrawerMod, drawerShown);
  const MobileDrawer = drawerMod?.default;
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
        {docked && (
          <ErrorBoundary scope="sidebar" compact>
            <Sidebar
              id={SIDEBAR_ID}
              collapsed={ofRail || collapsed}
              className="hidden lg:flex sticky top-[var(--chrome-top)] h-[calc(100dvh-var(--chrome-top))]"
            />
          </ErrorBoundary>
        )}
        {drawerShown && MobileDrawer && (
          <MobileDrawer
            id={DRAWER_ID}
            open={drawerOpen}
            drawerRef={drawerRef}
            backdropRef={backdropRef}
            onClose={() => dispatchDrawer({ type: "close" })}
          />
        )}
        {/* overflow-clip, not hidden: the window still scrolls, so sticky headers in the page hold. */}
        <main className="flex-1 min-w-0 bg-bg rounded-tl-xl overflow-clip">
          <AllPlatformsContext value={isPopoutRoute(pathname)}>
            <ErrorBoundary scope="page" resetKey={pathname}>
              <DeniedPageGate>{children}</DeniedPageGate>
            </ErrorBoundary>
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
