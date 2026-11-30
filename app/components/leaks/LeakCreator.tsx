"use client";

import { useState } from "react";
import { PauseCircle, TriangleAlert } from "lucide-react";

import { AccountAvatarPicture, type AvatarAccount } from "@/components/ui/AccountAvatarPicture";
import { EmptyState, IfButton } from "@/components/ui/infloww";
import { cn } from "@/lib/utils";

import { DeleteWatch } from "./DeleteWatch";
import { IdentityForm, type IdentityStart } from "./IdentityForm";
import { laneAlert } from "./leakCoverage";
import { LeakCoverageSection } from "./LeakCoverageSection";
import { LeakCreatorViews } from "./LeakCreatorViews";
import { useRefreshCheck } from "./leakRead";
import { listCounts, loadedLeaks, moreOnServer, type LeakViewMode } from "./leakTable";
import { RefreshButton } from "./RefreshButton";
import { numberLine, numberLineShown } from "./leakHero";
import { showRemovalArea } from "./removalOffer";
import { LeakHero, NumberLineView } from "./LeakFirstScreen";
import {
  checkedAt, checkedLine, NOT_CHECKED, NOT_TRACKED, PAUSED, pausedLabel, seededCounts, viewerZone, type LeakRosterRow,
} from "./leakView";
import { OtherHandles } from "./OtherHandles";
import { RemovalArea } from "./RemovalArea";
import { GoneLeaks } from "./RemovalSlider";
import { showGone, goneTiles } from "./removalCompare";
import { TrackingSwitch } from "./TrackingSwitch";

const NOTICE = {
  paused: { Icon: PauseCircle, tile: "bg-warn/15 text-warn" },
  failed: { Icon: TriangleAlert, tile: "bg-err/15 text-err" },
} as const;

function LeakNotice({ tone, text }: { tone: keyof typeof NOTICE; text: string }) {
  const { Icon, tile } = NOTICE[tone];
  return (
    <div role="note" data-notice={tone} className="flex min-w-0 items-center gap-3 rounded-[12px] bg-bg-elev-1 px-5 py-3 max-md:px-4">
      <span className={cn("grid h-8 w-8 shrink-0 place-items-center rounded-[8px]", tile)}>
        <Icon className="h-4 w-4" aria-hidden />
      </span>
      <p className="min-w-0 break-words text-[14px] text-fg">{text}</p>
    </div>
  );
}

const EMPTY: IdentityStart = { username: "", verified: false, display_name: "" };

function latestChecked(watch: string | null | undefined, roster: string | null | undefined): string | null {
  const watchTime = Date.parse(watch ?? "");
  const rosterTime = Date.parse(roster ?? "");
  if (!Number.isFinite(watchTime)) return Number.isFinite(rosterTime) ? roster ?? null : null;
  return rosterTime > watchTime ? roster ?? null : watch ?? null;
}

export const SAVED = "Saved. Takes effect on the next check.";

export function LeakCreator({ creatorId, scopeAccountId, name, account, canWrite, previews, view, onView, row: rosterRow, onDeleted }: {
  creatorId: string;
  scopeAccountId: string | null;
  name: string;
  account: AvatarAccount;
  canWrite: boolean;
  previews: boolean;
  view: LeakViewMode;
  onView: (view: LeakViewMode) => void;
  row?: LeakRosterRow;
  onDeleted: () => void;
}) {
  const { watch, checking, expired, queued } = useRefreshCheck(creatorId, scopeAccountId);
  const [editing, setEditing] = useState<false | "identity" | "aliases">(false);

  if (watch.isPending) {
    return <LeakCreatorViews {...{ creatorId, scopeAccountId, name, previews, view, onView, watch }} counts={null} leakCount={null} />;
  }
  const w = watch.data?.pages[0];
  if (!w) return <EmptyState kind="error" className="mt-24" text={`Couldn't load ${name}.`} onRetry={() => void watch.refetch()} />;
  const lastChecked = latestChecked(w.last_checked_at, rosterRow?.last_checked_at);
  const row = rosterRow && { ...rosterRow, last_checked_at: lastChecked };
  const close = () => setEditing(false);
  const now = new Date();
  const tz = viewerZone();
  const listed = loadedLeaks(watch.data?.pages);
  const more = moreOnServer(watch.data?.pages);
  const counts = listCounts(seededCounts(row), listed, more, now, tz);
  const line = numberLine(counts, listed, more);
  const checked = row ? checkedLine(row, now, tz) : checkedAt(lastChecked, now, tz) ?? NOT_CHECKED;
  const alert = laneAlert(w.lanes, now);
  const paused = row ? pausedLabel(row, now, tz) : w.this_week?.state === "paused" ? PAUSED : null;
  if (editing && canWrite) {
    return (
      <section aria-label={name}>
        <h2 className="mb-4 text-[16px] font-medium text-fg">{w.tracked ? `Edit ${name}` : `Track ${name}`}</h2>
        <IdentityForm
          key={String(w.tracked)}
          creatorId={creatorId}
          scopeAccountId={scopeAccountId}
          start={(w.tracked ? w.identity : w.suggested) ?? EMPTY}
          trimmed={w.lanes?.find((l) => l.lane === "google_full")?.trimmed ?? []}
          focus={editing === "aliases" ? "aliases" : undefined}
          onDone={close}
          onCancel={close}
        />
      </section>
    );
  }
  const handle = w.tracked && w.identity?.username ? `@${w.identity.username}` : null;
  return (
    <section aria-label={name} className="flex min-w-0 flex-col gap-4">
      <header className="flex min-w-0 items-center gap-3">
        <span className="block h-10 w-10 shrink-0 overflow-hidden rounded-[6px]">
          <AccountAvatarPicture account={account} letters={1} initialClassName="text-base font-semibold" />
        </span>
        <div className="min-w-0">
          <h2 className="truncate text-[18px] font-medium text-fg">{name}</h2>
          {w.tracked && w.identity && (
            <p className="truncate text-[14px] text-fg-dim">{handle ? `${handle} · ${checked}` : checked}</p>
          )}
        </div>
      </header>
      {w.tracked && w.identity ? (
        <>
          {paused && <LeakNotice tone="paused" text={paused} />}
          {alert && <LeakNotice tone="failed" text={alert} />}
          {!w.synced && <p role="status" className="text-[14px] text-muted">{SAVED}</p>}
          {line && numberLineShown(counts, listed, !!lastChecked) && <NumberLineView line={line} />}
          <LeakHero creatorId={creatorId} scopeAccountId={scopeAccountId} name={name} previews={previews}
            removal={w.removal} offer={w.offer} leaks={listed} more={more} />
          {showRemovalArea(w.removal, w.offer) && <RemovalArea name={name} removal={w.removal} />}
          <LeakCreatorViews creatorId={creatorId} scopeAccountId={scopeAccountId} name={name} previews={previews}
            view={view} onView={onView} watch={watch} counts={counts} leakCount={line?.total ?? null} />
          {showGone(w.removal, !!watch.data?.pages.some((p) => p.stale)) && (
            <GoneLeaks leaks={goneTiles(listed ?? [])} accountId={creatorId} scopeAccountId={scopeAccountId} />
          )}
          <OtherHandles identity={w.identity} canWrite={canWrite} onAdd={() => setEditing("aliases")} />
          <details aria-label="Settings" className="min-w-0 rounded-[12px] bg-bg-elev-1 px-5 py-3 text-[14px]">
            <summary className="cursor-pointer font-medium text-fg">Settings</summary>
            {w.lanes && <LeakCoverageSection lanes={w.lanes} />}
            <div className="mt-4">
              <TrackingSwitch creatorId={creatorId} scopeAccountId={scopeAccountId} on={w.identity.on} paused={paused} canWrite={canWrite} />
            </div>
            {canWrite && w.synced && w.identity.on && !paused && (
              <RefreshButton key={creatorId} creatorId={creatorId} scopeAccountId={scopeAccountId}
                nextRefreshAt={w.next_refresh_at} pending={checking} onQueued={queued}
                expired={expired} onReadRetry={() => { void watch.refetch(); }} />
            )}
            {canWrite && (
              <div>
                <IfButton variant="link" className="mt-2" onClick={() => setEditing("identity")}>Edit identity</IfButton>
                <DeleteWatch creatorId={creatorId} scopeAccountId={scopeAccountId} name={name} onDeleted={onDeleted} />
              </div>
            )}
          </details>
        </>
      ) : (
        <div>
          <p className="text-[14px] text-muted">{NOT_TRACKED}</p>
          {canWrite && <IfButton variant="primary" className="mt-3" onClick={() => setEditing("identity")}>Track this Creator</IfButton>}
        </div>
      )}
    </section>
  );
}
