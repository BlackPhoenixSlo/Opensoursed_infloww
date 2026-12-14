"use client";


import { type ReactNode, useEffect, useRef, useState } from "react";

import { Download, X } from "lucide-react";

import { AiKeyNotice } from "@/components/AiKeyNotice";
import { useExitGhost } from "@/hooks/useExitGhost";
import { type useDescribePlan } from "@/hooks/useVaultCache";
import { harvestSweepLabel, type VaultSweep } from "@/hooks/useVaultSweep";
import { BRAND_NAME } from "@/lib/brand";
import { EXTRA_LABEL, EXTRAS_OVERFLOW_LABEL } from "@/lib/openinflowwwwExtras";
import { cn } from "@/lib/utils";
import { useAccountPlatform } from "@/hooks/useCan";
import { copyPlatformName } from "@/lib/platform";

import { cappedCount, DESCRIBE_LIMIT_DEFAULT, DESCRIBE_LIMIT_KEY, parseDescribeLimit } from "./vaultManageActions";

function readLimitText(): string {
  try {
    return window.localStorage.getItem(DESCRIBE_LIMIT_KEY) ?? String(DESCRIBE_LIMIT_DEFAULT);
  } catch {
    return String(DESCRIBE_LIMIT_DEFAULT);
  }
}

/** The modals the drawer's tools open. */
export type ExtrasModal = "dupes" | "packPicker" | "aiFolders" | "flagsReview" | "folders" | "freeContent";

function ExtrasDrawer({ onClose, children }: { onClose: () => void; children: ReactNode }) {
  const sheetRef = useRef<HTMLElement>(null);
  useExitGhost(true, sheetRef);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <aside
      ref={sheetRef}
      role="dialog"
      aria-label={EXTRAS_OVERFLOW_LABEL}
      className="sheet-right fixed inset-y-0 right-0 z-40 w-[420px] max-w-full flex flex-col border-l border-border bg-panel shadow-2xl"
    >
      <header className="h-12 shrink-0 px-4 flex items-center justify-between border-b border-border">
        <h2 title={EXTRA_LABEL} className="text-[16px] font-semibold text-fg">{EXTRAS_OVERFLOW_LABEL}</h2>
        <button type="button" aria-label="Close" onClick={onClose} className="grid h-6 w-6 place-items-center rounded text-muted hover:text-fg">
          <X size={16} aria-hidden />
        </button>
      </header>
      <div className="flex-1 min-h-0 overflow-y-auto p-4 space-y-3">{children}</div>
    </aside>
  );
}

export const foldersButtonTitle = (allowed: boolean, platform: string) => allowed
  ? `Open and edit ${BRAND_NAME}'s own folders (AI, Feet pack, yours), on ${platform} or not. Edits stay in ${BRAND_NAME}.`
  : `Your access is limited to assigned ${platform} folders.`;

export default function VaultExtrasTools({
  accountId,
  onClose,
  isCollecting,
  collectPaused = false,
  totalSeen,
  cachedCount,
  onCollect,
  onCollectAnswer,
  onDescribeAll,
  aiDescribeControl,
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
  originalFoldersOnly = false,
  settings,
  download,
}: {
  accountId: string;
  onClose: () => void;
  isCollecting: boolean;
  collectPaused?: boolean;
  totalSeen: number | null;
  cachedCount: number;
  onCollect: () => void;
  onCollectAnswer?: (answer: "continue" | "stop") => void;
  aiDescribeControl?: ReactNode;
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
  originalFoldersOnly?: boolean;
  /** The Creator's vault switches (`VaultSettingsSwitches`), last in the drawer. */
  settings?: ReactNode;
  /** "Download full vault" (All media) / "Download full folder" (a rail folder open); `reason` non-empty: off, said
   *  as its title (`downloadGate`, the folder still loading). `onStart` starts the page's one download. */
  download: { label: string; reason: string; onStart: () => void };
}) {
  const platform = copyPlatformName(useAccountPlatform(accountId));
  const nothingLeft = plan?.undescribed === 0;
  // The describe sweep's cap: one value per browser; empty / 0 = all.
  const [limitText, setLimitText] = useState(readLimitText);
  const limit = parseDescribeLimit(limitText);
  const onLimit = (v: string) => {
    setLimitText(v);
    try {
      window.localStorage.setItem(DESCRIBE_LIMIT_KEY, v);
    } catch {
    }
  };
  const capNote = (n: number) =>
    limit > 0 && n > limit ? ` — describes the ${limit} highest-priority items (Max), not all ${n}` : "";
  return (
    <ExtrasDrawer onClose={onClose}>
      <div className="flex flex-wrap items-center gap-2">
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
        {aiDescribeControl ?? (<>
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
              className="w-16 px-1.5 py-1 rounded border border-border bg-transparent text-sm text-fg"
            />
          </label>
          <button
            type="button"
            onClick={() => onDescribeAll("new", limit)}
            disabled={describeSweep.busy || cachedCount === 0 || capped || nothingLeft}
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
                : nothingLeft
                  ? "Nothing left to describe"
                  : `Describe all${plan?.undescribed ? ` (${cappedCount(plan.undescribed, limit)})` : ""}`}
          </button>
          {/* Owner 23 Nov: on a phone the button's title never shows; the budget sentence (spent, cap, reset, how to
              raise it) is written out under it */}
          {capped && !describeSweep.busy && !!capReason && (
            <p role="status" className="w-full text-xs text-warn">{capReason}</p>
          )}
          {!!plan?.restage && !describeSweep.busy && !capped && (
            <button
              type="button"
              onClick={() => onDescribeAll("restage", limit)}
              disabled={cachedCount === 0}
              className="px-3 py-1.5 rounded-lg text-sm border border-warn/50 bg-warn/10 text-warn hover:bg-warn/20 disabled:opacity-50"
              title={`Re-describe items that were described with the OTHER prompt version or an older describe model. Resumable — already-current rows are skipped.${capNote(plan.restage)}`}
            >
              Re-scan old ({cappedCount(plan.restage, limit)})
            </button>
          )}
        </>)}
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
          <button type="button" onClick={() => onOpen("freeContent")} disabled={!foldersAllowed}
            className="px-3 py-1.5 rounded-lg text-sm border border-accent bg-accent/10 text-accent hover:bg-accent/20 disabled:opacity-50"
            title="Choose which items Full AI may send for free. Starts empty; only your agency can add items.">
            Approved free content
          </button>
          {!originalFoldersOnly && (
            <>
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
            </>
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
      {settings}
    </ExtrasDrawer>
  );
}
