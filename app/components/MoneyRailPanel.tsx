"use client";

import { useMemo, useState } from "react";
import { ChevronDown, DollarSign, RefreshCw, Settings, Users } from "lucide-react";

import { InflowwPalette } from "@/components/chat/InflowwPalette";
import { useActiveAccounts } from "@/hooks/useAccounts";
import { useSplitInboxConfigs } from "@/hooks/useSplitInbox";
import { useOnScreenLease } from "@/hooks/useViewLease";
import { cn } from "@/lib/utils";
import { GROUP_SLOT_CAP, openGroupTabWithSlots, type GroupSlot } from "@/lib/groupChannel";
import { onMessagesProSurface, type RailSettings, type Surface } from "@/lib/moneyRailStorage";
import { fanInboxGroup } from "@/lib/splitInbox";
import { Row } from "./MoneyRailRow";
import { SettingsPanel } from "./MoneyRailSettings";
import { HEADER_H, ROW_H, railPanelBounds, useRailDock, useRailInset } from "./useRailDock";
import { distinctPayers, payerIdOf, useMoneyRailFeed } from "./useMoneyRailFeed";

export function MoneyRailPanel({
  surface,
  settings,
  onSettingsChange,
}: {
  surface: Surface;
  settings: RailSettings;
  onSettingsChange: (next: RailSettings) => void;
}) {
  const activeAccounts = useActiveAccounts();
  const [settingsOpen, setSettingsOpen] = useState(false);

  const { dock, mounted, viewportH, panelRef, swallowClick, onHeaderPointerDown, toggle } = useRailDock(surface);
  const open = dock.open;
  const {
    targetAccountIds, merged, unseen, replyStates, anyRefreshing, anyLoading,
  } = useMoneyRailFeed({ settings, activeAccounts, open });
  const track = useOnScreenLease("rail");

  const visRows = open ? settings.bigRows : settings.smallRows;
  const showSplit = mounted && visRows > 0;
  const splitAccountIds = useMemo(() => (showSplit ? merged.map((m) => m.accountId) : []), [showSplit, merged]);
  const splitConfigs = useSplitInboxConfigs(splitAccountIds);

  const groupSlots = useMemo<GroupSlot[]>(() => distinctPayers(merged, GROUP_SLOT_CAP), [merged]);

  const showAccountTag = targetAccountIds.length > 1;
  const accountLabel = useMemo(() => {
    const m = new Map<string, string>();
    for (const a of activeAccounts) m.set(a.id, a.nickname || a.id);
    return m;
  }, [activeAccounts]);

  const shown = mounted && targetAccountIds.length > 0;
  const placed = dock.x != null && dock.y != null;
  const onMessagesPro = onMessagesProSurface(surface);
  useRailInset(panelRef, shown && !placed && onMessagesPro);

  if (!shown) return null;

  const { edgeGap, maxPanelH, settingsMaxH } = railPanelBounds({
    dockY: placed ? dock.y : null,
    onMessagesPro,
    viewportH,
  });
  const wantH = visRows * ROW_H;

  const panelStyle: React.CSSProperties | undefined = placed
    ? dock.anchor === "bottom"
      ? { left: dock.x!, bottom: edgeGap, top: "auto", right: "auto", maxHeight: maxPanelH }
      : { left: dock.x!, top: edgeGap, bottom: "auto", right: "auto", maxHeight: maxPanelH }
    : maxPanelH != null
      ? { maxHeight: maxPanelH }
      : undefined;

  return (
    <InflowwPalette className="contents">
      <div
        ref={panelRef}
        style={panelStyle}
        className={cn(
          "fixed z-40 hidden w-[290px] flex-col overflow-hidden bg-[var(--inf-pane,var(--color-panel))] text-fg border border-[var(--inf-rule,var(--color-border))]",
          onMessagesPro ? "lg:flex" : "md:flex",
          !placed && onMessagesPro
            ? "bottom-0 left-0 w-100 rounded-none border-l-0 border-b-0 shadow-[0_-6px_20px_rgb(0_0_0/0.22)]"
            : "rounded-[12px] shadow-[0_12px_32px_rgb(0_0_0/0.36)]",
          !placed && !onMessagesPro && "bottom-3 right-[88px]",
        )}
      >
        <div
          onPointerDown={onHeaderPointerDown}
          title="Drag to move"
          style={{ height: HEADER_H }}
          className="shrink-0 flex items-center gap-1 pr-2 bg-[var(--inf-card,var(--color-bg-elev-1))] border-b border-[var(--inf-rule,var(--color-border))] cursor-grab active:cursor-grabbing touch-none select-none"
        >
          <button
            type="button"
            onClick={toggle}
            className="flex items-center gap-2 flex-1 min-w-0 h-full px-3 hover:bg-[var(--inf-chip-hover,var(--color-bg-elev-2))]/60 text-left transition-colors"
            title={open ? "Collapse" : "Expand"}
            aria-expanded={open}
          >
            <ChevronDown
              aria-hidden
              className={cn(
                "size-3.5 shrink-0 text-fg-dim transition-transform duration-150",
                !open && "-rotate-90",
              )}
            />
            <span
              aria-hidden
              className="size-5 shrink-0 rounded-[6px] bg-[var(--inf-online,var(--color-ok))]/15 grid place-items-center text-[var(--inf-online,var(--color-ok))] [html[data-theme=light]_&]:bg-[#e8f8f0] [html[data-theme=light]_&]:text-[#157a4c]"
            >
              <DollarSign className="size-3" strokeWidth={2.5} />
            </span>
            <span className="text-[13px] font-semibold tracking-[-0.01em] text-fg flex items-center gap-1.5 min-w-0">
              <span className="truncate">Buys &amp; tips</span>
              <span
                className={cn(
                  "shrink-0 px-1.5 min-w-[18px] h-[16px] rounded-full text-[10px] font-bold leading-none tabular-nums grid place-items-center",
                  unseen > 0
                    ? "bg-[var(--inf-online,var(--color-ok))] text-[#151515]"
                    : "bg-[var(--inf-chip,var(--color-bg-elev-2))] text-fg-dim border border-[var(--inf-card-border,var(--color-border))]",
                )}
                title={
                  unseen > 0
                    ? `${unseen} new sale${unseen === 1 ? "" : "s"} since you last looked`
                    : "No new sales since you last looked"
                }
              >
                {unseen}
              </span>
              {anyRefreshing && (
                <RefreshCw className="size-3 shrink-0 text-fg-dim animate-spin" aria-hidden />
              )}
            </span>
          </button>
          <button
            type="button"
            onClick={() => {
              if (swallowClick()) return;
              // a drag released over this button must not also open a group tab
              void openGroupTabWithSlots(groupSlots);
            }}
            disabled={groupSlots.length === 0}
            className="shrink-0 inline-flex items-center gap-1 h-[26px] px-2 rounded-[7px] text-[11px] font-medium tabular-nums text-fg-dim hover:text-fg hover:bg-[var(--inf-chip-hover,var(--color-bg-elev-2))] disabled:opacity-35 disabled:hover:bg-transparent transition-colors"
            title={`Open the last ${Math.min(groupSlots.length, GROUP_SLOT_CAP)} payers in the group tab (click again to refresh it)`}
          >
            <Users aria-hidden className="size-3.5" />
            <span>{groupSlots.length}</span>
          </button>
          <button
            type="button"
            onClick={() => {
              if (swallowClick()) return;
              setSettingsOpen((v) => !v);
            }}
            className={cn(
              "shrink-0 size-[26px] grid place-items-center rounded-[7px] transition-colors",
              settingsOpen
                ? "bg-accent/15 text-[var(--inf-accent-text,var(--color-accent))]"
                : "text-fg-dim hover:text-fg hover:bg-[var(--inf-chip-hover,var(--color-bg-elev-2))]",
            )}
            title="Rail settings"
            aria-expanded={settingsOpen}
          >
            <Settings aria-hidden className="size-3.5" />
          </button>
        </div>

        {settingsOpen && (
          <SettingsPanel
            settings={settings}
            accounts={activeAccounts}
            onChange={onSettingsChange}
            maxHeight={settingsMaxH}
          />
        )}
        {visRows > 0 && (
          <div
            style={{ maxHeight: wantH }}
            className="min-h-0 overflow-y-auto overscroll-contain"
          >
            {anyLoading && merged.length === 0 && (
              <div className="px-3 py-3 text-[12px] text-fg-dim">Loading…</div>
            )}
            {merged.length === 0 && !anyLoading && (
              <div className="px-3 py-3 text-[12px] text-fg-dim">
                No recent purchases or tips.
              </div>
            )}
            {merged.map((m, i) => {
              const fanId = payerIdOf(m);
              const key = `${m.accountId}:${m.n.id ?? i}`;
              return (
                <Row
                  key={key}
                  leaseRef={track(m.accountId, key)}
                  m={m}
                  accountLabel={showAccountTag ? (accountLabel.get(m.accountId) ?? null) : null}
                  inboxGroup={fanInboxGroup(fanId, splitConfigs.get(m.accountId))}
                  reply={fanId ? (replyStates.get(`${m.accountId}:${fanId}`) ?? null) : null}
                />
              );
            })}
          </div>
        )}
      </div>
    </InflowwPalette>
  );
}
