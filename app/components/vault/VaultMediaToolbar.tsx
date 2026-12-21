"use client";

import { CheckSquare, LayoutGrid, List, RotateCw } from "lucide-react";

import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { cn } from "@/lib/utils";

export type MediaType = "all" | "photo" | "video" | "gif" | "audio";
export type MediaSort = "newest" | "oldest";
export type VaultViewMode = "grid" | "table";
export type TypeCounts = Partial<Record<Exclude<MediaType, "all">, number>> | null;

const TYPE_TABS: { key: MediaType; label: string }[] = [
  { key: "all", label: "All" },
  { key: "photo", label: "Photo" },
  { key: "video", label: "Video" },
  { key: "gif", label: "GIF" },
  { key: "audio", label: "Audio" },
];

export default function VaultMediaToolbar({
  title = "All media",
  search,
  onSearch,
  sort,
  onSort,
  type,
  onType,
  typeCounts,
  loadedCount,
  onRefresh,
  refreshing = false,
  refreshNote = null,
  onSelectAll,
  selectMode,
  onToggleSelect,
  selectAllOff = false,
  view = "grid",
  onView,
  disabled = false,
}: {
  title?: string;
  search: string;
  onSearch: (s: string) => void;
  sort: MediaSort;
  onSort: (s: MediaSort) => void;
  type: MediaType;
  onType: (t: MediaType) => void;
  typeCounts: TypeCounts;
  loadedCount: number;
  onRefresh: () => void;
  refreshing?: boolean;
  refreshNote?: string | null;
  onSelectAll: () => void;
  selectMode: boolean;
  onToggleSelect: () => void;
  selectAllOff?: boolean;
  view?: VaultViewMode;
  onView?: (v: VaultViewMode) => void;
  disabled?: boolean;
}) {
  const iconBox =
    "w-7 h-7 grid place-items-center rounded-md text-fg-dim hover:text-fg hover:bg-bg-elev-1 disabled:opacity-50 disabled:cursor-not-allowed";
  return (
    <>
      <div className="px-3 py-2 border-b border-border flex flex-wrap items-center gap-2 justify-between">
        <div className="min-w-0 truncate text-sm font-semibold uppercase tracking-wide">{title}</div>
        <div className="flex items-center gap-2 w-full md:w-auto">
          <input
            type="search"
            value={search}
            onChange={(e) => onSearch(e.target.value)}
            maxLength={100}
            disabled={disabled}
            placeholder="Search media…"
            aria-label="Search media"
            title={`${EXTRA_LABEL}\nAlso matches the AI descriptions and tags of the local mirror`}
            className="px-3 py-1.5 rounded-lg text-base md:text-sm bg-bg-elev-1 border border-border focus:border-accent outline-none w-48 max-md:w-auto max-md:flex-1 max-md:min-w-0 disabled:cursor-not-allowed"
          />
          <select
            aria-label="Sort"
            value={sort}
            disabled={disabled}
            onChange={(e) => onSort(e.target.value as MediaSort)}
            className="px-2 py-1.5 rounded-lg text-sm bg-bg-elev-1 border border-border outline-none disabled:opacity-50"
          >
            <option value="newest">Newest</option>
            <option value="oldest">Oldest</option>
          </select>
        </div>
      </div>

      <div className="px-3 py-2 border-b border-border flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5 min-w-0">
          {TYPE_TABS.map((t) => {
            const off = disabled || (t.key !== "all" && typeCounts?.[t.key] === 0);
            const on = type === t.key;
            return (
              <button
                key={t.key}
                type="button"
                aria-pressed={on}
                disabled={off}
                onClick={() => onType(t.key)}
                className={cn(
                  "px-3 py-1 rounded-full text-xs border transition-colors disabled:opacity-40 disabled:cursor-not-allowed",
                  on
                    ? "bg-accent text-white border-accent"
                    : "bg-bg-elev-1 text-fg-dim border-border hover:text-fg hover:border-fg-dim",
                )}
              >
                {t.label}
              </button>
            );
          })}
        </div>
        <div className="ml-auto shrink-0 flex items-center gap-1">
          {refreshNote && <span role="status" className="mr-1 text-[11px] text-warn">{refreshNote}</span>}
          <button type="button" aria-label="Refresh" title="Refresh" onClick={onRefresh} disabled={disabled || refreshing}
            aria-busy={refreshing} className={iconBox}>
            <RotateCw size={15} aria-hidden className={cn(refreshing && "animate-spin")} />
          </button>
          {loadedCount <= 40 && (
            <button
              type="button"
              aria-label="Select all"
              title="Select all"
              onClick={onSelectAll}
              disabled={disabled || selectAllOff || loadedCount === 0}
              className={iconBox}
            >
              <CheckSquare size={15} aria-hidden />
            </button>
          )}
          <div className="flex">
            <button
              type="button"
              aria-label="Grid view"
              title="Grid view"
              aria-pressed={view === "grid"}
              disabled={disabled}
              onClick={() => onView?.("grid")}
              className={cn(
                "px-1.5 py-0.5 border border-border rounded-l disabled:opacity-50 disabled:cursor-not-allowed",
                view === "grid" ? "bg-bg-elev-2 text-fg" : "text-fg-dim hover:text-fg hover:bg-bg-elev-1",
              )}
            >
              <LayoutGrid size={15} aria-hidden />
            </button>
            <button
              type="button"
              aria-label="Table view"
              title="Table view"
              aria-pressed={view === "table"}
              disabled={disabled}
              onClick={() => onView?.("table")}
              className={cn(
                "px-1.5 py-0.5 border border-l-0 border-border rounded-r disabled:opacity-50 disabled:cursor-not-allowed",
                view === "table" ? "bg-bg-elev-2 text-fg" : "text-fg-dim hover:text-fg hover:bg-bg-elev-1",
              )}
            >
              <List size={15} aria-hidden />
            </button>
          </div>
          <button
            type="button"
            onClick={onToggleSelect}
            disabled={disabled}
            title={EXTRA_LABEL}
            className={cn(
              "ml-1 px-3 py-1 rounded-lg text-xs border transition-colors disabled:opacity-50 disabled:cursor-not-allowed",
              selectMode ? "bg-accent text-white border-accent" : "bg-bg-elev-1 text-fg-dim border-border hover:text-fg",
            )}
          >
            {selectMode ? "Selecting" : "Select"}
          </button>
        </div>
      </div>
    </>
  );
}
