"use client";

import { TableSkeleton } from "@/components/ui/Skeleton";
import { EmptyState, IfSegmented } from "@/components/ui/infloww";

import { leakKeys } from "./leakKeys";
import { LeakCard, LeakPages } from "./LeakList";
import { NO_PREVIEWS, previewTiles } from "./leakPreview";
import { PreviewGrid } from "./LeakPreviewTiles";
import { useLeakPages, type useRefreshCheck } from "./leakRead";
import { viewerZone, type Leak, type LeakCounts, type LeakPage } from "./leakView";

export type LeakViewMode = "list" | "google";

const VIEWS: { value: LeakViewMode; label: string }[] = [{ value: "list", label: "List" }, { value: "google", label: "Google" }];

export function LeakCreatorViews({ creatorId, scopeAccountId, name, previews, view, onView, watch, counts }: {
  creatorId: string;
  scopeAccountId: string | null;
  name: string;
  previews: boolean;
  view: LeakViewMode;
  onView: (view: LeakViewMode) => void;
  watch: ReturnType<typeof useRefreshCheck>["watch"];
  counts: LeakCounts | null;
}) {
  const google = useLeakPages<LeakPage>(leakKeys.google(creatorId, scopeAccountId), `/admin/leaks/watches/${creatorId}?preview=1`, scopeAccountId,
    previews && view === "google");
  const now = new Date();
  const tz = viewerZone();
  const grid = (leaks: Leak[], more: boolean) => {
    const tiles = previewTiles(leaks, previews, creatorId, now, tz);
    if (tiles.length) return <PreviewGrid label={`${name} Google previews`} tiles={tiles} scopeAccountId={scopeAccountId} />;
    return more ? null : <p className="text-[14px] text-muted">{NO_PREVIEWS}</p>;
  };
  return (
    <div className="mt-4">
      <IfSegmented aria-label="Leak view" options={VIEWS} value={view} onChange={onView} className="mb-3" />
      {view === "google" && !previews ? <LeakPages query={watch} render={grid} />
        : view === "google" ? (
          google.isPending ? <TableSkeleton rows={2} />
            : google.data ? <LeakPages query={google} render={grid} />
            : <EmptyState kind="error" className="mt-12" text="Couldn't load the Google previews." onRetry={() => void google.refetch()} />
        ) : (
        <LeakCard label={`${name} Leaks`} query={watch} counts={counts} />
      )}
    </div>
  );
}
