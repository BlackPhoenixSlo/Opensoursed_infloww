"use client";

import { useEffect, useId, useRef, type RefObject } from "react";
import { Image as ImageIcon } from "lucide-react";

import { TableSkeleton } from "@/components/ui/Skeleton";
import { EmptyState, IfCard } from "@/components/ui/infloww";
import { useSfw } from "@/hooks/useBlurMode";
import { cn } from "@/lib/utils";

import { GoogleBody } from "./LeakGoogleView";
import { tabCount } from "./leakGoogle";
import { leakKeys } from "./leakKeys";
import { LeakCard, LeakPages } from "./LeakList";
import { useGoogleState } from "./LeakPreviewTiles";
import { previewTiles } from "./leakPreview";
import { useLeakPages, type useRefreshCheck } from "./leakRead";
import { foundCount, loadedLeaks } from "./leakTable";
import { viewerZone, type LeakPage, type ListCounts } from "./leakView";

export type LeakViewMode = "list" | "google";

function ViewTabs({ id, view, onView, leaks, google, refocusRef }: {
  id: string; view: LeakViewMode; onView: (v: LeakViewMode) => void; leaks: string | null; google: string | null; refocusRef: RefObject<boolean>;
}) {
  const refs = useRef<Record<LeakViewMode, HTMLButtonElement | null>>({ list: null, google: null });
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
    { value: "list", label: "Leaks", count: leaks }, { value: "google", label: "Google Images", count: google },
  ];
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    go(view === "list" ? "google" : "list");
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
            {t.label}
            {t.count !== null && <span className="text-[12px] font-normal tabular-nums text-muted">{t.count}</span>}
          </button>
        );
      })}
    </div>
  );
}

export function useGoogleSearch(creatorId: string, scopeAccountId: string | null, name: string, previews: boolean) {
  const google = useLeakPages<LeakPage>(leakKeys.google(creatorId, scopeAccountId), `/admin/leaks/watches/${creatorId}?preview=1`, scopeAccountId, previews);
  const [sfwOn] = useSfw();
  const [state, dispatch] = useGoogleState(name.toLowerCase(), sfwOn);
  return { google, sfwOn, state, dispatch };
}

export type GoogleSearch = ReturnType<typeof useGoogleSearch>;

export function LeakCreatorViews({ creatorId, scopeAccountId, name, previews, view, onView, watch, counts, search }: {
  creatorId: string;
  scopeAccountId: string | null;
  name: string;
  previews: boolean;
  view: LeakViewMode;
  onView: (view: LeakViewMode) => void;
  watch: ReturnType<typeof useRefreshCheck>["watch"];
  counts: ListCounts | null;
  search: GoogleSearch;
}) {
  const { google, sfwOn, state, dispatch } = search;
  const refocusRef = useRef(false);
  const id = useId();
  if (!previews) return <LeakCard label={`${name} Leaks`} query={watch} counts={counts} />;
  const now = new Date();
  const tz = viewerZone();
  const loaded = loadedLeaks(google.data?.pages);
  const listed = loadedLeaks(watch.data?.pages);
  const leakCount = counts || listed ? foundCount(counts, listed?.length ?? 0, watch.hasNextPage) : null;
  const googleCount = loaded ? tabCount(previewTiles(loaded, creatorId, now, tz).length, google.hasNextPage) : null;
  const head = <ViewTabs id={id} view={view} onView={onView} leaks={leakCount} google={googleCount} refocusRef={refocusRef} />;
  const panel = { id: `${id}-panel`, role: "tabpanel", "aria-labelledby": `${id}-${view}` };
  if (view === "list") return <LeakCard label={`${name} Leaks`} head={head} panel={panel} query={watch} counts={counts} />;
  return (
    <IfCard aria-label={`${name} Google Images`} className="max-md:px-4">
      {head}
      <div {...panel}>
        {google.isPending ? <div className="mt-3"><TableSkeleton rows={2} /></div>
          : google.data ? (
            <LeakPages query={google} render={(leaks, more) => (
              <GoogleBody name={name} tiles={previewTiles(leaks, creatorId, now, tz)} more={more} state={state} dispatch={dispatch}
                sfwOn={sfwOn} scopeAccountId={scopeAccountId} />
            )} />
          ) : <EmptyState kind="error" className="mt-12" text="Couldn't load the Google previews." onRetry={() => void google.refetch()} />}
      </div>
    </IfCard>
  );
}
