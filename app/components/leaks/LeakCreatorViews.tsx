"use client";

import { useEffect, useId, useRef, type RefObject } from "react";
import { Folder, Image as ImageIcon } from "lucide-react";

import { TableSkeleton } from "@/components/ui/Skeleton";
import { EmptyState, IfCard } from "@/components/ui/infloww";
import { useSfw } from "@/hooks/useBlurMode";
import { cn } from "@/lib/utils";

import { GoogleBody } from "./LeakGoogleView";
import { tabCount } from "./leakGoogle";
import { LeakCard, LeakPages } from "./LeakList";
import { useGoogleState } from "./LeakPreviewTiles";
import { previewTiles } from "./leakPreview";
import { useGoogleLeaks, type useRefreshCheck } from "./leakRead";
import { seedQuery } from "./leakSerp";
import { LeakMegaList } from "./LeakMega";
import { loadedLeaks, megaLeaks, moreOnServer, type LeakViewMode } from "./leakTable";
import { viewerZone, type ListCounts } from "./leakView";

export type { LeakViewMode };

function ViewTabs({ id, view, onView, leaks, google, mega, refocusRef }: {
  id: string; view: LeakViewMode; onView: (v: LeakViewMode) => void; leaks: string | null; google: string | null; mega: string | null;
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
  const tabs: { value: LeakViewMode; label: string; count: string | null }[] = [
    { value: "list", label: "Leaks", count: leaks }, { value: "google", label: "Google", count: google },
    ...(mega ? [{ value: "mega" as const, label: "Mega", count: mega }] : []),
  ];
  const modes = tabs.map((t) => t.value);
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    const step = e.key === "ArrowRight" ? 1 : -1;
    go(modes[(modes.indexOf(view) + step + modes.length) % modes.length]);
  };
  return (
    <div role="tablist" aria-label="Leak view" onKeyDown={onKey} className="-mt-2 flex gap-6">
      {tabs.map((t) => {
        const on = view === t.value;
        return (
          <button key={t.value} ref={(el) => { refs.current[t.value] = el; }} type="button" role="tab" aria-selected={on} tabIndex={on ? 0 : -1}
            id={`${id}-${t.value}`} aria-controls={`${id}-panel`}
            onClick={() => go(t.value)}
            className={cn("inline-flex h-11 items-center gap-2 border-b-2 text-[16px] font-medium",
              on ? "border-accent text-fg" : "border-transparent text-fg-dim hover:text-fg")}>
            {t.value === "google" && <ImageIcon className="h-4 w-4" aria-hidden />}
            {t.value === "mega" && <Folder className="h-4 w-4" aria-hidden />}
            {t.label}
            {t.count !== null && <span className="text-[12px] font-normal tabular-nums text-muted">{t.count}</span>}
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
  const google = useGoogleLeaks(creatorId, scopeAccountId, previews);
  const [sfwOn] = useSfw();
  const [state, dispatch] = useGoogleState(seedQuery(watch.data?.pages[0]?.identity ?? null, name), sfwOn);
  const refocusRef = useRef(false);
  const id = useId();
  if (!previews) return <LeakCard label={`${name} Leaks`} query={watch} counts={counts} />;
  const now = new Date();
  const tz = viewerZone();
  const loaded = loadedLeaks(google.data?.pages);
  const listed = loadedLeaks(watch.data?.pages);
  const tiles = loaded ? previewTiles(loaded, creatorId, now, tz) : [];
  const googleCount = loaded ? tabCount(tiles.length, google.hasNextPage) : null;
  const mega = listed ? megaLeaks(listed) : null;
  const megaCount = mega?.length ? tabCount(mega.length, moreOnServer(watch.data?.pages)) : null;
  const view = asked === "mega" && !megaCount ? "google" : asked;
  const head = <ViewTabs id={id} view={view} onView={onView} leaks={leakCount} google={googleCount} mega={megaCount} refocusRef={refocusRef} />;
  const panel = { id: `${id}-panel`, role: "tabpanel", "aria-labelledby": `${id}-${view}` };
  if (view === "list") return <LeakCard label={`${name} Leaks`} head={head} panel={panel} query={watch} counts={counts} />;
  if (view === "mega") return (
    <IfCard aria-label={`${name} Mega`} className="max-md:px-4">
      {head}
      <div {...panel}>
        {watch.isPending ? <div className="mt-3"><TableSkeleton rows={2} /></div>
          : <LeakPages query={watch} render={(all) => <LeakMegaList name={name} leaks={megaLeaks(all)} now={now} tz={tz} />} />}
      </div>
    </IfCard>
  );
  return (
    <IfCard aria-label={`${name} Google`} className="max-md:px-4">
      {head}
      <div {...panel}>
        {google.isPending ? <div className="mt-3"><TableSkeleton rows={2} /></div>
          : google.data ? (
            <LeakPages query={state.tab === "images" ? google : watch} render={() => (
              <GoogleBody name={name} creatorId={creatorId} tiles={tiles} leaks={listed ?? []} more={moreOnServer(google.data?.pages)}
                now={now} tz={tz} state={state} dispatch={dispatch} scopeAccountId={scopeAccountId} />
            )} />
          ) : <EmptyState kind="error" className="mt-12" text="Couldn't load the Google previews." onRetry={() => void google.refetch()} />}
      </div>
    </IfCard>
  );
}
