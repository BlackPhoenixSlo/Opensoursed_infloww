"use client";

/**
 * AppShell — Infloww's chrome: top bar across the full width, the sidebar on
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
 * Messages Pro (`isPopoutRoute`) is a window of its own, as in Infloww: the
 * sidebar opens it with `openPopout`, and on its routes the shell renders
 * only the page's main element: no top bar, no sidebar, no drawer. A Deep
 * link or an old bookmark lands in that same layout. Its `ClockHeartbeat`
 * stands in for the top bar's Clock button, so input there renews an open
 * Clock event. The desktop app's main window never stays on it
 * (`LeaveDesktopMainWindow`); the phone apps keep it in the shell (`rendersAlone`).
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
 *
 * Either way the page sits behind `DeniedPageGate`: a page the Permission
 * role denies renders the denied-page panel instead (spec phase-04, story 34).
 */

import { usePathname } from "next/navigation";
import { useEffect } from "react";

import BootSkeleton from "@/components/shell/BootSkeleton";
import DeniedPageGate from "@/components/shell/DeniedPage";
import { LiveH2Banner, useLiveBlocked } from "@/components/LiveH2Banner";
import { UpdatingBanner } from "@/components/UpdatingBanner";
import { DeployNotice } from "@/components/DeployNotice";
import { ClockHeartbeat } from "@/components/shifts/ClockHeartbeat";
import { lazyModule, useLazyModule } from "@/lib/lazyModule";
import { isPopoutRoute, openPopout, POPOUT_WINDOW, rendersAlone } from "@/lib/nav";
import { useNativeShellConfirmed } from "@/lib/nativeShell";
import { AllPlatformsContext } from "@/lib/platform";
import { useUpdatingBanner } from "@/lib/deployNotice";

export const fullAppShell = lazyModule(() => import("@/components/shell/FullAppShell"));
if (typeof window !== "undefined" && !isPopoutRoute(window.location.pathname)) void fullAppShell.preload();

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() ?? "/";
  const popout = rendersAlone(pathname, useNativeShellConfirmed());
  const liveBlocked = useLiveBlocked();
  const updating = useUpdatingBanner();
  const FullAppShell = useLazyModule(fullAppShell, !popout)?.default;

  if (popout) {
    return (
      <main className="messages-pro-viewport min-w-0" style={{ ["--shell-top" as string]: `${(liveBlocked ? 56 : 0) + (updating ? 56 : 0)}px` }}>
        <LiveH2Banner className="mt-2" />
        <UpdatingBanner className="mt-2" />
        <DeployNotice />
        <LeaveDesktopMainWindow pathname={pathname} />
        <ClockHeartbeat />
        <AllPlatformsContext value>
          <DeniedPageGate>{children}</DeniedPageGate>
        </AllPlatformsContext>
      </main>
    );
  }

  if (!FullAppShell) return <BootSkeleton pathname={pathname} />;
  return <FullAppShell pathname={pathname}>{children}</FullAppShell>;
}

function LeaveDesktopMainWindow({ pathname }: { pathname: string }) {
  useEffect(() => {
    if (window.fasttShell?.isDesktop !== true || window.opener || window.name === POPOUT_WINDOW) return;
    if (pathname !== "/messages-pro") openPopout(`${pathname}${window.location.search}`);
    window.location.replace("/");
  }, [pathname]);
  return null;
}
