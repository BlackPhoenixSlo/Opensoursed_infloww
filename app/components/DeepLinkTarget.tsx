"use client";

import { useEffect } from "react";
import { usePathname } from "next/navigation";

import { lazyModule } from "@/lib/lazyModule";

const walkMod = lazyModule(() => import("./deepLinkWalk"));

export function DeepLinkTarget() {
  const pathname = usePathname();

  useEffect(() => {
    let run = 0;
    const start = () => {
      const hash = window.location.hash;
      if (!hash.startsWith("#go=")) return;
      const mine = ++run;
      const alive = () => mine === run;
      if (walkMod.current) {
        walkMod.current.startDeepLinkWalk(hash, alive);
        return;
      }
      void walkMod.preload()
        .catch(() => (alive() ? walkMod.preload() : null))
        .then(
          (m) => { if (m && alive()) m.startDeepLinkWalk(window.location.hash, alive); },
          (e: unknown) => { if (alive() && navigator.onLine !== false) throw e; },
        );
    };
    // pushState to the same route fires no hashchange, so a click on a #go= link restarts the walk.
    const onClick = (e: MouseEvent) => {
      const a = (e.target as Element | null)?.closest?.("a[href*='#go=']") as HTMLAnchorElement | null;
      if (a && new URL(a.href).pathname === window.location.pathname) window.setTimeout(start, 0);
    };
    start();
    window.addEventListener("hashchange", start);
    document.addEventListener("click", onClick);
    return () => {
      run++;
      window.removeEventListener("hashchange", start);
      document.removeEventListener("click", onClick);
    };
  }, [pathname]);

  return null;
}
