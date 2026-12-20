"use client";

/**
 * Messages Pro (`isPopoutRoute`) is a window of its own, as in Infloww: the
 * sidebar opens it with `openPopout`, and on its routes the shell renders
 * only the page's main element: no top bar, no sidebar, no drawer. A Deep
 * link or an old bookmark lands in that same layout. Its `ClockHeartbeat`
 * stands in for the top bar's Clock button, so input there renews an open
 * Clock event. The desktop app's main window never stays on it
 * (`LeaveDesktopMainWindow`); the phone apps keep it in the shell (`rendersAlone`).
 *
 * Either way the page sits behind `DeniedPageGate`: a page the Permission
 * role denies renders the denied-page panel instead (spec phase-04, story 34).
 */

import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";

import { ErrorBoundary } from "@/components/ErrorBoundary";
import BootSkeleton from "@/components/shell/BootSkeleton";
import DeniedPageGate from "@/components/shell/DeniedPage";
import { LiveH2Banner, useLiveBlocked } from "@/components/LiveH2Banner";
import { UpdatingBanner } from "@/components/UpdatingBanner";
import { DeployNotice } from "@/components/DeployNotice";
import { ClockHeartbeat } from "@/components/shifts/ClockHeartbeat";
import { lazyModule, preloadQuietly, useLazyModuleState } from "@/lib/lazyModule";
import { isPopoutRoute, openPopout, POPOUT_WINDOW, rendersAlone } from "@/lib/popoutRoute";
import { useNativeShellConfirmed } from "@/lib/nativeShell";
import { AllPlatformsContext } from "@/lib/platform";
import { useUpdatingBanner } from "@/lib/deployNotice";
import { hardNavFor } from "@/lib/reloadCause";
import { perfFgNow, perfRouteChange } from "@/lib/perfLog";
import { afterPaint } from "@/hooks/useVisibleWait";

export const fullAppShell = lazyModule(() => import("@/components/shell/FullAppShell"));
if (typeof window !== "undefined" && !isPopoutRoute(window.location.pathname)) preloadQuietly(fullAppShell);

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() ?? "/";
  const prevPathRef = useRef<string>(pathname);
  useEffect(() => {
    const prev = prevPathRef.current;
    if (prev === pathname) return;
    prevPathRef.current = pathname;
    const fg0 = perfFgNow();
    return afterPaint(() => perfRouteChange(prev, pathname, perfFgNow() - fg0));
  }, [pathname]);
  const popout = rendersAlone(pathname, useNativeShellConfirmed());
  const liveBlocked = useLiveBlocked();
  const updating = useUpdatingBanner();
  const shell = useLazyModuleState(fullAppShell, !popout);
  const FullAppShell = shell.mod?.default;

  if (popout) {
    return (
      <main className="messages-pro-viewport min-w-0" style={{ ["--shell-top" as string]: `calc(${(liveBlocked ? 56 : 0) + (updating ? 56 : 0)}px + var(--shadow-h, 0px) + var(--impersonate-h, 0px))` }}>
        <LiveH2Banner className="mt-2" />
        <UpdatingBanner className="mt-2" />
        <DeployNotice />
        <LeaveDesktopMainWindow pathname={pathname} />
        <ClockHeartbeat />
        <AllPlatformsContext value>
          <ErrorBoundary scope="page" resetKey={pathname}>
            <DeniedPageGate>{children}</DeniedPageGate>
          </ErrorBoundary>
        </AllPlatformsContext>
      </main>
    );
  }

  if (!FullAppShell) {
    return (
      <>
        <ClockHeartbeat />
        {shell.failed ? <ShellFailed onRetry={shell.retry} /> : <BootSkeleton pathname={pathname} />}
      </>
    );
  }
  return <FullAppShell pathname={pathname}>{children}</FullAppShell>;
}

function ShellFailed({ onRetry }: { onRetry: () => void }) {
  return (
    <div role="status" aria-label="App didn't load" className="min-h-dvh flex flex-col items-center justify-center gap-3 p-4 text-sm text-fg-dim bg-bg">
      <p>App didn&apos;t load.</p>
      <button type="button" onClick={onRetry} className="h-8 px-3 rounded-md border border-border text-fg hover:bg-bg-elev-1">
        Retry
      </button>
    </div>
  );
}

function LeaveDesktopMainWindow({ pathname }: { pathname: string }) {
  useEffect(() => {
    if (window.fasttShell?.isDesktop !== true || window.opener || window.name === POPOUT_WINDOW) return;
    if (pathname !== "/messages-pro") openPopout(`${pathname}${window.location.search}`);
    hardNavFor("desktop_main", "/");
  }, [pathname]);
  return null;
}
