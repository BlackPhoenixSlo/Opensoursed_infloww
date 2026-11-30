"use client";

import { useEffect, useId, useRef, type RefObject, type ReactNode } from "react";
import { Folder, Image as ImageIcon } from "lucide-react";

import { TableSkeleton } from "@/components/ui/Skeleton";
import { IfCard } from "@/components/ui/infloww";
import { cn } from "@/lib/utils";

import { GoogleView } from "./LeakGoogleView";
import { imageTiles, tabCount } from "./leakGoogle";
import { LeakCard, LeakPages } from "./LeakList";
import { useGoogleState } from "./LeakPreviewTiles";
import { previewTiles } from "./leakPreview";
import { useGoogleLeaks, type useRefreshCheck } from "./leakRead";
import { seedQuery } from "./leakSerp";
import { LeakMegaList } from "./LeakMega";
import { leakTabs, loadedLeaks, megaLeaks, moreOnServer, type LeakViewMode } from "./leakTable";
import { viewerZone, type ListCounts } from "./leakView";

function ViewTabs({ id, view, onView, tabs, counts, refocusRef }: {
  id: string; view: LeakViewMode; onView: (v: LeakViewMode) => void; tabs: LeakViewMode[]; counts: Record<LeakViewMode, string | null>;
  refocusRef: RefObject<boolean>;
}) {
  const refs = useRef<Record<LeakViewMode, HTMLButtonElement | null>>({ list: null, google: null, mega: null });
  useEffect(() => {
    if (!refocusRef.current) return;
    refocusRef.current = false;
    refs.current[view]?.focus();
  }, [view, refocusRef]);
  const go = (next: LeakViewMode) => {
    if (next === view) return;
    refocusRef.current = true;
    onView(next);
  };
  const labels: Record<LeakViewMode, { label: string; icon?: ReactNode }> = {
    list: { label: "Leaks" },
    google: { label: "Google", icon: <ImageIcon className="h-4 w-4" aria-hidden /> },
    mega: { label: "Mega", icon: <Folder className="h-4 w-4" aria-hidden /> },
  };
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    const step = e.key === "ArrowRight" ? 1 : -1;
    go(tabs[(tabs.indexOf(view) + step + tabs.length) % tabs.length]);
  };
  return (
    <div role="tablist" aria-label="Leak view" onKeyDown={onKey} className="-mt-2 flex gap-6">
      {tabs.map((tab) => {
        const { label, icon } = labels[tab];
        const count = counts[tab];
        const on = view === tab;
        return (
          <button key={tab} ref={(el) => { refs.current[tab] = el; }} type="button" role="tab" aria-selected={on} tabIndex={on ? 0 : -1}
            id={`${id}-${tab}`} aria-controls={`${id}-panel`}
            onClick={() => go(tab)}
            className={cn("inline-flex h-11 items-center gap-2 border-b-2 text-[16px] font-medium",
              on ? "border-accent text-fg" : "border-transparent text-fg-dim hover:text-fg")}>
            {icon}
            {label}
            {count !== null && <span className="text-[12px] font-normal tabular-nums text-muted">{count}</span>}
          </button>
        );
      })}
    </div>
  );
}

export function LeakCreatorViews({ creatorId, scopeAccountId, name, previews, view: asked, onView, watch, counts, leakCount }: {
  creatorId: string;
  scopeAccountId: string | null;
  name: string;
  previews: boolean;
  view: LeakViewMode;
  onView: (view: LeakViewMode) => void;
  watch: ReturnType<typeof useRefreshCheck>["watch"];
  counts: ListCounts | null;
  leakCount: string | null;
}) {
  const pending = watch.isPending;
  const listed = loadedLeaks(watch.data?.pages);
  const mega = megaLeaks(listed ?? []);
  const more = moreOnServer(watch.data?.pages);
  const { tabs, view } = leakTabs({ previews, megaCount: mega.length, more, asked });
  const skeleton = pending && view !== "mega";
  const google = useGoogleLeaks(creatorId, scopeAccountId, previews && !skeleton);
  const [state, dispatch] = useGoogleState(seedQuery(watch.data?.pages[0]?.identity ?? null, name));
  const refocusRef = useRef(false);
  const id = useId();
  const now = new Date();
  const tz = viewerZone();
  if (skeleton) return <TableSkeleton rows={3} />;
  if (tabs.length === 1) return <LeakCard label={`${name} Leaks`} query={watch} counts={counts} />;
  const loaded = loadedLeaks(google.data?.pages);
  const tiles = loaded ? previewTiles(loaded, creatorId, now, tz) : [];
  const googleCount = loaded ? tabCount(imageTiles(tiles).length, moreOnServer(google.data?.pages)) : null;
  const head = <ViewTabs id={id} view={view} onView={onView} tabs={tabs} refocusRef={refocusRef}
    counts={{ list: leakCount, google: googleCount, mega: listed ? tabCount(mega.length, more) : null }} />;
  const panel = { id: `${id}-panel`, role: "tabpanel", "aria-labelledby": `${id}-${view}` };
  if (view === "list") return <LeakCard label={`${name} Leaks`} head={head} panel={panel} query={watch} counts={counts} />;
  if (view === "mega") return (
    <IfCard aria-label={`${name} Mega`} className="max-md:px-4">
      {head}
      <div {...panel}>
        {pending ? <div className="mt-3"><TableSkeleton rows={2} /></div>
          : <LeakPages query={watch} render={() => <LeakMegaList name={name} leaks={mega} now={now} tz={tz} />} />}
      </div>
    </IfCard>
  );
  return (
    <IfCard aria-label={`${name} Google`} className="max-md:px-4">
      {head}
      <div {...panel}>
        <GoogleView {...{ name, creatorId, now, tz, state, dispatch, scopeAccountId, google, watch }} />
      </div>
    </IfCard>
  );
}
