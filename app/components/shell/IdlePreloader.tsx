"use client";

import { useEffect, useRef } from "react";
import { usePathname, useRouter } from "next/navigation";
import { useIsRestoring, useQueryClient } from "@tanstack/react-query";

import { useGrantedPages } from "@/components/shell/useGrantedPages";
import { useIsChatterOnly } from "@/components/shell/useIsChatterOnly";
import { useIsDesktop } from "@/hooks/useIsDesktop";
import { idlePreloader, prefetchRouteFull } from "@/lib/idlePreload";
import { usePlatform } from "@/lib/platform";
import { buildIdlePreloadPlan } from "./idlePreloadPlan";

export function IdlePreloader() {
  const pathname = usePathname() ?? "/";
  const router = useRouter();
  const qc = useQueryClient();
  const restoring = useIsRestoring();
  const restoringRef = useRef(restoring);
  restoringRef.current = restoring;
  const routerRef = useRef(router);
  routerRef.current = router;

  const chatterOnly = useIsChatterOnly();
  const desktop = useIsDesktop();
  const grantedPages = useGrantedPages();
  const platform = usePlatform();

  useEffect(() => {
    const releaseProbe = idlePreloader.setNetworkBusy(
      () => restoringRef.current || qc.isFetching() > 0,
    );
    const unsub = qc.getQueryCache().subscribe((e) => {
      const mayEndFetch = e.type === "removed" || (e.type === "updated" && e.query.state.fetchStatus !== "fetching");
      if (mayEndFetch && idlePreloader.hasPending() && !restoringRef.current && qc.isFetching() === 0) {
        idlePreloader.poke();
      }
    });
    return () => {
      unsub();
      releaseProbe();
    };
  }, [qc]);

  useEffect(() => {
    if (!restoring && qc.isFetching() === 0) {
      idlePreloader.poke();
    }
  }, [restoring, qc]);

  useEffect(() => {
    const tasks = buildIdlePreloadPlan({
      pathname,
      chatterOnly,
      desktop,
      grantedPages,
      platform,
      prefetch: (href) => prefetchRouteFull(routerRef.current, href),
    });
    return idlePreloader.enqueue(tasks);
  }, [pathname, chatterOnly, desktop, grantedPages, platform]);

  return null;
}
