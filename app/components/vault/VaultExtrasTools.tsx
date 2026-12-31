"use client";

import { type FocusEvent, type ReactNode, useState } from "react";

import { Download } from "lucide-react";

import { AiKeyNotice } from "@/components/AiKeyNotice";
import { type useDescribePlan } from "@/hooks/useVaultCache";
import { harvestSweepLabel, type VaultSweep } from "@/hooks/useVaultSweep";
import { BRAND_NAME } from "@/lib/brand";
import { cn } from "@/lib/utils";
import { useAccountPlatform } from "@/hooks/useCan";
import { copyPlatformName } from "@/lib/platform";
import { createStoredValue } from "@/lib/storageSync";

import { cappedCount, DESCRIBE_LIMIT_DEFAULT, DESCRIBE_LIMIT_KEY, parseDescribeLimit } from "./vaultManageActions";

// The describe sweep's cap: one value per browser; empty / 0 = all.
const limitStore = createStoredValue(
  DESCRIBE_LIMIT_KEY, "vault-describe-limit", String(DESCRIBE_LIMIT_DEFAULT), (raw) => raw ?? String(DESCRIBE_LIMIT_DEFAULT), (v) => v,
);

export type ExtrasModal = "dupes" | "packPicker" | "aiFolders" | "flagsReview" | "folders";

export const foldersButtonTitle = (allowed: boolean, platform: string) => allowed
  ? `Open and edit ${BRAND_NAME}'s own folders (AI, Feet pack, yours), on ${platform} or not. Edits stay in ${BRAND_NAME}.`
  : `Your access is limited to assigned ${platform} folders.`;

export default function VaultExtrasTools({
  accountId,
  isCollecting,
  collectPaused = false,
  totalSeen,
  cachedCount,
  onCollect,
  onCollectAnswer,
  onDescribeAll,
  describeSweep,
  describeText,
  describeStopped,
  harvestSweep,
  plan,
  capped,
  capReason,
  needsReview,
  setNeedsReview,
  flagsReviewOpen,
  onOpen,
  foldersAllowed = true,
  removeAllowed,
  settings,
  download,
}: {
  accountId: string;
  isCollecting: boolean;
  collectPaused?: boolean;
  totalSeen: number | null;
  cachedCount: number;
  onCollect: () => void;
  onCollectAnswer?: (answer: "continue" | "stop") => void;
  onDescribeAll: (mode: "new" | "restage" | "force", limit: number) => void;
  describeSweep: VaultSweep;
  describeText: { label: string; title: string };
  describeStopped: { text: string; detail: string; tone: "warn" | "info" } | null;
  harvestSweep: VaultSweep;
  plan: ReturnType<typeof useDescribePlan>["data"];
  capped: boolean;
  capReason: string;
  needsReview: number;
  setNeedsReview: (n: number) => void;
  flagsReviewOpen: boolean;
  onOpen: (m: ExtrasModal) => void;
  /** false for a restricted chatter: our own folders are not theirs to see (`allowed_folder_ids_for_chatter`). */
  foldersAllowed?: boolean;
  removeAllowed: boolean;
  settings?: ReactNode;
  /** "Download full vault" (All media) / "Download full folder" (a rail folder open); `reason` non-empty: off, said
   *  as its title (`downloadGate`, the folder still loading). `onStart` starts the page's one download. */
  download: { label: string; reason: string; onStart: () => void };
}) {
  const platform = copyPlatformName(useAccountPlatform(accountId));
  const [moreOpen, setMoreOpen] = useState(false);
  const [storedLimit, storeLimit] = limitStore.use();
  const [unsavedAll, setUnsavedAll] = useState<string | null>(null);
  const limitText = unsavedAll ?? storedLimit;
  const limit = parseDescribeLimit(limitText);
  const onLimit = (v: string) => {
    if (parseDescribeLimit(v) === 0) return setUnsavedAll(v);
    setUnsavedAll(null);
    storeLimit(v);
  };
  // A window switch blurs the still-active field: not finished, and storing "all" would uncap the other window's paid run.
  const onLimitLeft = (e: FocusEvent<HTMLInputElement>) => {
    if (unsavedAll === null || document.activeElement === e.currentTarget) return;
    storeLimit(unsavedAll);
    setUnsavedAll(null);
  };
  const capNote = (n: number) =>
    limit > 0 && n > limit ? ` — describes the ${limit} highest-priority items (Max), not all ${n}` : "";
  return (
    <div data-testid="vault-tools" className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 md:justify-end">
        <span className="text-xs text-fg-dim">
          {isCollecting && collectPaused ? (
            <>
              <span className="text-warn">●</span> collect paused{totalSeen != null && ` ${totalSeen}`}
            </>
          ) : isCollecting ? (
            <>
              <span className="text-warn">●</span> collecting…{totalSeen != null && ` ${totalSeen}`}
            </>
          ) : cachedCount > 0 ? (
            <>
              <span className="text-ok">●</span> {cachedCount} cached
            </>
          ) : (
            "not collected"
          )}
        </span>
        <button
          type="button"
          data-testid="vault-extras-download"
          onClick={download.onStart}
          disabled={!!download.reason}
          title={download.reason || `${download.label} (full quality, into a folder you pick)`}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm border border-accent bg-accent/10 text-accent hover:bg-accent/20 disabled:opacity-50 disabled:cursor-not-allowed"
        >
          <Download size={14} aria-hidden />
          {download.label}
        </button>
        <button
          type="button"
          onClick={onCollect}
          disabled={isCollecting}
          className="px-3 py-1.5 rounded-lg text-sm border border-accent bg-accent/10 text-accent hover:bg-accent/20 disabled:opacity-50"
        >
          {isCollecting ? (collectPaused ? "Paused" : "Collecting…") : cachedCount > 0 ? "Re-collect" : "Collect all"}
        </button>
        <label
          className="inline-flex items-center gap-1 text-xs text-fg-dim"
          title="Max items one Describe all / Re-scan describes, most-sent first (top folders, newest, oldest). Empty or 0 = all."
        >
          Max
          <input
            type="number"
            min={0}
            step={100}
            inputMode="numeric"
            aria-label="Max items to describe"
            placeholder="all"
            value={limitText}
            onChange={(e) => onLimit(e.target.value)}
            onBlur={onLimitLeft}
            className="w-16 px-1.5 py-1 rounded border border-border bg-transparent text-sm text-fg"
          />
        </label>
        <button
          type="button"
          onClick={() => onDescribeAll("new", limit)}
          disabled={describeSweep.busy || cachedCount === 0 || capped}
          className={cn(
            "px-3 py-1.5 rounded-lg text-sm border disabled:opacity-50",
            capped && !describeSweep.busy
              ? "border-warn/50 bg-warn/10 text-warn"
              : "border-ok/50 bg-ok/10 text-ok hover:bg-ok/20",
          )}
          title={
            describeSweep.busy
              ? describeText.title
              : capped
                ? capReason
                : `Describe every un-described item (background)${capNote(plan?.undescribed ?? 0)}`
          }
        >
          {describeSweep.busy
            ? `Describing ${describeText.label}`
            : capped
              ? "Daily AI cap reached"
              : `Describe all${plan?.undescribed ? ` (${cappedCount(plan.undescribed, limit)})` : ""}`}
        </button>
        {!!plan?.restage && !describeSweep.busy && !capped && (
          <button
            type="button"
            onClick={() => onDescribeAll("restage", limit)}
            disabled={cachedCount === 0}
            className="px-3 py-1.5 rounded-lg text-sm border border-warn/50 bg-warn/10 text-warn hover:bg-warn/20 disabled:opacity-50"
            title={`Re-describe items that were described with the OTHER prompt version. Resumable — already-current rows are skipped.${capNote(plan.restage)}`}
          >
            Re-scan old ({cappedCount(plan.restage, limit)})
          </button>
        )}
        <button
          type="button"
          onClick={() => harvestSweep.start()}
          disabled={harvestSweep.busy || cachedCount === 0}
          className="px-3 py-1.5 rounded-lg text-sm border border-info/50 bg-info/10 text-info hover:bg-info/20 disabled:opacity-50"
          title="Run OF's own search across the selling taxonomy + this vault's own Jev/describe words, and fold the hits into local search"
        >
          {harvestSweep.busy
            ? `Harvesting ${harvestSweepLabel(harvestSweep.progress)}`
            : "Harvest OF"}
        </button>
        {removeAllowed && (
          <button
            type="button"
            onClick={() => onOpen("dupes")}
            disabled={cachedCount === 0}
            className="px-3 py-1.5 rounded-lg text-sm border border-err/50 bg-err/10 text-err hover:bg-err/20 disabled:opacity-50"
            title="Find re-uploaded copies and remove them from the OF vault (review + confirm first)"
          >
            Duplicates
          </button>
        )}
        <button
          type="button"
          onClick={() => onOpen("packPicker")}
          disabled={cachedCount === 0}
          className="px-3 py-1.5 rounded-lg text-sm border border-ok/50 bg-ok/10 text-ok hover:bg-ok/20 disabled:opacity-50"
          title="Triage every feet candidate into rungs, then publish the rungs to the OF vault"
        >
          Feet pack
        </button>
        <button
          type="button"
          onClick={() => onOpen("aiFolders")}
          disabled={cachedCount === 0}
          className="px-3 py-1.5 rounded-lg text-sm border border-accent/50 bg-accent/10 text-accent hover:bg-accent/20 disabled:opacity-50"
          title="Group the vault into shoots and send lanes — preview first, nothing is created until you confirm"
        >
          Build AI folders
        </button>
        {/* Our own folders (AI, Feet pack, hand-made), opened and edited like the vault. Needs no cache to open:
            a new folder can be made first. Off for a restricted chatter, who sees none of them. */}
        <button
          type="button"
          data-testid="vault-extras-folders"
          onClick={() => onOpen("folders")}
          disabled={!foldersAllowed}
          className="px-3 py-1.5 rounded-lg text-sm border border-accent bg-accent/10 text-accent hover:bg-accent/20 disabled:opacity-50"
          title={foldersButtonTitle(foldersAllowed, platform)}
        >
          {BRAND_NAME} folders
        </button>
        {settings && (
          <button
            type="button"
            aria-label="More settings"
            aria-expanded={moreOpen}
            title="Vault settings"
            onClick={() => setMoreOpen((o) => !o)}
            className="px-3 py-1.5 rounded-lg text-sm border border-border bg-bg-elev-1 text-fg-dim hover:text-fg"
          >
            More
          </button>
        )}
      </div>

      {/* The Collect asks about every 2000 items; unanswered for 30 min it stops on its own (vault_ai_api). */}
      {isCollecting && collectPaused && onCollectAnswer && (
        <div
          data-testid="vault-collect-paused"
          className="rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 flex flex-wrap items-center justify-between gap-2"
        >
          <p className="text-xs text-warn">
            {totalSeen != null ? `Collected ${totalSeen}` : "Collect paused"} · continue collecting?
          </p>
          <div className="flex gap-2 shrink-0">
            <button
              type="button"
              onClick={() => onCollectAnswer("continue")}
              className="px-2.5 py-1 rounded-md text-[11px] font-medium border border-accent/60 text-accent hover:bg-accent/20"
            >
              Continue
            </button>
            <button
              type="button"
              onClick={() => onCollectAnswer("stop")}
              className="px-2.5 py-1 rounded-md text-[11px] font-medium border border-border text-fg-dim hover:text-fg"
            >
              Stop
            </button>
          </div>
        </div>
      )}

      <AiKeyNotice accountId={accountId} kinds={["describe_media"]} />
      {plan?.jev && !plan.jev.ready && (
        <p data-testid="vault-jev-notice" className="rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-[11px] text-warn">
          Photos are skipped (not described or flagged) until Jev v8 can run on this server: {plan.jev.reason}
        </p>
      )}
      {!describeSweep.busy && describeStopped && (
        <div
          role="status"
          className={cn(
            "rounded-lg border px-3 py-2 text-xs",
            describeStopped.tone === "warn" ? "border-warn/40 bg-warn/10 text-warn" : "border-border bg-bg-elev-1 text-fg-dim",
          )}
        >
          {describeStopped.text}
          <span className="block opacity-70 mt-0.5 break-words whitespace-pre-line">{describeStopped.detail}</span>
        </div>
      )}

      {needsReview > 0 && !flagsReviewOpen && (
        <div className="rounded-lg border border-ok/50 bg-ok/10 px-3 py-2 flex items-center justify-between gap-3">
          <p className="text-[11px] text-ok">
            Described and flagged. <b>{needsReview}</b>{" "}
            {needsReview === 1 ? "item looks" : "items look"} worth your eye — the
            model disagrees with itself on them, or cannot say what is covering the body.
          </p>
          <div className="flex gap-2 shrink-0">
            <button
              type="button"
              onClick={() => onOpen("flagsReview")}
              className="px-2.5 py-1 rounded-md text-[11px] font-medium border border-ok/60 text-ok hover:bg-ok/20"
            >
              Check them
            </button>
            <button
              type="button"
              onClick={() => setNeedsReview(0)}
              className="px-2 py-1 rounded-md text-[11px] text-fg-dim hover:text-fg"
            >
              Later
            </button>
          </div>
        </div>
      )}
      {moreOpen && settings}
    </div>
  );
}
