"use client";

import { useEffect, useReducer, useState } from "react";
import { usePathname } from "next/navigation";
import { ChevronDown, ChevronLeft, ChevronRight } from "lucide-react";

import { useMediaQuery } from "@/hooks/useMediaQuery";
import { useDragPress } from "@/components/useDragPress";
import { cn } from "@/lib/utils";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { isPopoutRoute } from "@/lib/popoutRoute";
import { HELP_PATH, prepassMod, useAssistant } from "./AssistantProvider";
import { type DoRun } from "./doRunReducer";
import {
  DESK_CLEARANCE, DESK_OFFSET, TAB_WIDTH, initialLauncherState, launcherClearance, launcherDockReducer, launcherSpot, parseLauncherDock,
  type Clearance,
} from "./launcherDockReducer";

export type { Turn } from "./assistantReducer";

export const LAUNCHER_KEY = "chatterly:assistant_launcher_v2";

const assistantPanel = lazyModule(() => import("./AssistantPanel"));
const preloadAssistant = () => {
  preloadQuietly(assistantPanel);
  preloadQuietly(prepassMod);
};

function useClearance(c: Clearance | null) {
  const bottom = c?.bottom;
  const right = c?.right;
  useEffect(() => {
    if (bottom == null || right == null) return;
    const root = document.documentElement.style;
    root.setProperty("--assistant-clear-bottom", `${bottom}px`);
    root.setProperty("--assistant-clear-right", `${right}px`);
    return () => {
      root.removeProperty("--assistant-clear-bottom");
      root.removeProperty("--assistant-clear-right");
    };
  }, [bottom, right]);
}

export function AssistantWidget() {
  const a = useAssistant();
  const pathname = usePathname();
  const onMessagesPro = isPopoutRoute(pathname ?? "/");
  const phone = useMediaQuery("(max-width: 767.98px)");
  const [expanded, setExpanded] = useState<DoRun | null>(null);
  const unread = a.unread || a.support.unread > 0;
  const shown = a.hydrated && pathname !== HELP_PATH && !onMessagesPro;
  const panelMod = useLazyModule(assistantPanel, shown && a.open);
  useClearance(shown && !phone ? DESK_CLEARANCE : null);

  if (!shown) return null;

  if (phone) {
    return (
      <>
        {a.open && panelMod && (
          <panelMod.AssistantPhoneOpen
            doRun={a.doRun}
            expanded={expanded}
            onExpand={setExpanded}
            onStop={a.doCallbacks.stop}
            onClose={a.toggle}
          />
        )}
        <PhoneLauncher hidden={a.open} unread={unread} onOpen={a.toggle} />
      </>
    );
  }

  return (
    <>
      {a.open && panelMod && <panelMod.AssistantPanel variant="dock" onClose={a.toggle} />}
      <button
        type="button"
        data-assistant-ui
        onPointerEnter={preloadAssistant}
        onFocus={preloadAssistant}
        onPointerDown={preloadAssistant}
        onClick={a.toggle}
        style={{ bottom: DESK_OFFSET, right: DESK_OFFSET }}
        className={cn(
          "fixed z-40 grid place-items-center",
          "h-12 w-12 rounded-full bg-black text-white",
          "shadow-[0_4px_16px_rgba(0,0,0,0.35)] transition-transform hover:scale-105",
        )}
        title={a.open ? "Close help" : "Ask for help with this product"}
        aria-expanded={a.open}
        aria-label="Help assistant"
      >
        {a.open ? <ChevronDown className="h-6 w-6" aria-hidden /> : <LauncherIcon />}
        {unread && !a.open && (
          <span
            className="absolute right-0 top-0 h-3 w-3 rounded-full bg-[#e5372f]"
            aria-label="New reply"
          />
        )}
      </button>
    </>
  );
}

function PhoneLauncher({ hidden, unread, onOpen }: { hidden: boolean; unread: boolean; onOpen: () => void }) {
  const [s, dispatch] = useReducer(launcherDockReducer, initialLauncherState);

  useEffect(() => {
    let raw: string | null = null;
    try { raw = window.localStorage.getItem(LAUNCHER_KEY); } catch { }
    dispatch({ type: "load", dock: parseLauncherDock(raw), vw: window.innerWidth, vh: window.innerHeight });
    const onResize = () => dispatch({ type: "resize", vw: window.innerWidth, vh: window.innerHeight });
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  useEffect(() => {
    if (s.saves === 0) return;
    try { window.localStorage.setItem(LAUNCHER_KEY, JSON.stringify(s.dock)); } catch {}
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [s.saves]);

  const { onPointerDown, swallowClick } = useDragPress({
    begin: (e) => {
      const r = e.currentTarget.getBoundingClientRect();
      return { x: r.left, y: r.top };
    },
    move: (o, dx, dy) => dispatch({ type: "dragMove", x: o.x + dx, y: o.y + dy }),
    drop: () => dispatch({ type: "drop" }),
  });

  useClearance(s.loaded && !hidden ? launcherClearance(s) : null);

  if (!s.loaded || hidden) return null;
  const { left, top } = launcherSpot(s);
  const dot = unread && (
    <span className="absolute right-0 top-0 h-3 w-3 rounded-full bg-[#e5372f]" aria-label="New reply" />
  );

  if (s.dock.tucked) {
    const onLeft = s.dock.edge === "left";
    return (
      <button
        key="tab"
        type="button"
        onClick={() => { if (!swallowClick()) dispatch({ type: "untuck" }); }}
        style={{ top, width: TAB_WIDTH }}
        className={cn(
          "fixed z-40 grid h-12 place-items-center bg-black text-white",
          "shadow-[0_4px_16px_rgba(0,0,0,0.35)]",
          onLeft ? "left-0 rounded-r-xl" : "right-0 rounded-l-xl",
        )}
        title="Show help"
        aria-label="Show help assistant"
      >
        {onLeft ? <ChevronRight className="h-5 w-5" aria-hidden /> : <ChevronLeft className="h-5 w-5" aria-hidden />}
        {dot}
      </button>
    );
  }

  return (
    <button
      key="icon"
      type="button"
      onPointerDown={(e) => { preloadAssistant(); onPointerDown(e); }}
      // swallowClick: the release that tucked the icon must not land here and pull it straight back out.
      onClick={() => { if (!swallowClick()) onOpen(); }}
      style={{ left, top }}
      className={cn(
        "fixed z-40 grid h-12 w-12 touch-none select-none place-items-center rounded-full bg-black text-white",
        "shadow-[0_4px_16px_rgba(0,0,0,0.35)]",
        !s.drag && "transition-[left,top] duration-200 ease-out",
      )}
      title="Ask for help with this product (drag to move, push past the edge to tuck away)"
      aria-label="Help assistant"
      data-edge={s.drag ? "dragging" : s.dock.edge}
    >
      <LauncherIcon />
      {dot}
    </button>
  );
}

function LauncherIcon() {
  return (
    <svg viewBox="0 0 28 30" className="h-6 w-6" aria-hidden>
      <path d="M5 1h18a5 5 0 0 1 5 5v23l-6.5-4H5a5 5 0 0 1-5-5V6a5 5 0 0 1 5-5z" fill="currentColor" />
      <path d="M7.5 14.5c3.6 3.2 9.4 3.2 13 0" fill="none" stroke="black" strokeWidth="2" strokeLinecap="round" />
    </svg>
  );
}
