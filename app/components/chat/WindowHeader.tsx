"use client";


import { usePathname } from "next/navigation";
import { memo, useState, type ReactNode } from "react";

import { SwitchTrack } from "@/components/ui/SwitchTrack";
import { useSfw } from "@/hooks/useBlurMode";
import { useRailSettings } from "@/hooks/useRailSettings";
import { MP } from "@/lib/messagesPro";
import { railVisibleOn, surfaceOf, withRailOn } from "@/lib/moneyRailStorage";
import { cn } from "@/lib/utils";
import { CreatorTabs } from "./CreatorTabs";
import { useTwoRows } from "./useCreatorTabs";
import type { RowsPref } from "./stripLayout";
import { HeaderTranslate } from "./HeaderTranslate";
import { MsgNotifSwitch } from "./MsgNotifSwitch";
import { chatTogglesInSettings } from "@/lib/chatToggles";
import { AllModelsTab } from "./MessagesProExtras";

const G = MP.windowHeader;
const O = MP.ours.WindowHeader;

export function RailSwitch({ inline = false }: { inline?: boolean }) {
  const surface = surfaceOf(usePathname());
  const { settings, commit } = useRailSettings();
  const railOn = settings === null || railVisibleOn(settings, surface);
  return (
    <button
      type="button"
      role="switch"
      aria-checked={railOn}
      aria-label="Box notifications"
      data-testid="mp-notif-switch"
      disabled={settings === null}
      onClick={() => { if (settings) commit(withRailOn(settings, surface, !railOn)); }}
      title={railOn
        ? "BoxNotif on: Buys & tips notifications panel shown, click to hide it on this page"
        : "BoxNotif off: Buys & tips notifications panel hidden, click to show it on this page"}
      className={cn(
        G.sfw,
        "flex items-center text-fg-dim hover:text-fg disabled:opacity-50 disabled:cursor-not-allowed",
        inline ? cn(O.switchInline, "justify-between") : "flex-col",
      )}
    >
      <span className={G.sfwLabel}>{inline ? "Box" : "BoxNotif"}</span>
      <SwitchTrack on={railOn} />
    </button>
  );
}

const ROWS_TITLE: Record<RowsPref, string> = {
  auto: "Auto: creator tabs split into two rows only when one row would cut the names too short",
  two: "Creator tabs use two rows when names do not fit in one",
  one: "Creator tabs stay in one row",
};

function RowsSwitch({ pref, twoRows, setTwoRows }: { pref: RowsPref; twoRows: boolean; setTwoRows: (on: boolean) => void }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={twoRows}
      aria-label="Two rows of creator tabs"
      data-testid="mp-rows-switch"
      onClick={() => setTwoRows(!twoRows)}
      title={ROWS_TITLE[pref]}
      className={cn(G.sfw, "flex flex-col items-center text-fg-dim hover:text-fg")}
    >
      <span className={G.sfwLabel}>Rows</span>
      <SwitchTrack on={twoRows} />
    </button>
  );
}

function SfwSwitch() {
  const [sfw, toggleSfw] = useSfw();
  return (
    <button
      type="button"
      role="switch"
      aria-checked={sfw}
      data-testid="mp-sfw-switch"
      onClick={toggleSfw}
      className={cn(G.sfw, "flex flex-col items-center text-fg-dim hover:text-fg")}
      title={sfw ? "SFW on: media blurred" : "SFW off"}
    >
      <span className={G.sfwLabel}>SFW</span>
      <SwitchTrack on={sfw} />
    </button>
  );
}

function HeaderControls({ actions, translate, rows }: {
  actions: ReactNode;
  translate: ReactNode;
  rows: { pref: RowsPref; twoRows: boolean; stacked: boolean; setTwoRows: (on: boolean) => void } | null;
}) {
  const stacked = rows?.stacked === true;
  const inSettings = chatTogglesInSettings();
  return (
    <div data-testid="mp-header-controls" data-stacked={stacked}
      className={cn(O.controls, G.right, "ml-auto self-center flex shrink-0 items-center")}>
      <div data-testid="mp-header-actions" className={cn("flex items-center", stacked ? cn(O.controlsStacked, "flex-col") : G.right)}>
        {actions}
      </div>
      {translate}
      <div data-testid="mp-header-toggles"
        className={stacked
          ? (inSettings ? cn(O.controlsStacked, "flex flex-col items-center") : cn(O.toggleGrid, "grid grid-cols-2 justify-items-center"))
          : cn(G.right, "flex items-center")}>
        {rows && <RowsSwitch pref={rows.pref} twoRows={rows.twoRows} setTwoRows={rows.setTwoRows} />}
        {inSettings ? <SfwSwitch /> : stacked ? (
          <>
            <RailSwitch />
            <SfwSwitch />
            <MsgNotifSwitch />
          </>
        ) : (
          <>
            <SfwSwitch />
            <div role="group" aria-label="Notifications switches" className="flex flex-col items-stretch gap-1">
              <RailSwitch inline />
              <MsgNotifSwitch inline />
            </div>
          </>
        )}
      </div>
    </div>
  );
}

export const WindowHeader = memo(function WindowHeader({ actions, tabs = true, left, leftAlign = "end", accountId }: {
  actions?: ReactNode;
  tabs?: boolean;
  left?: ReactNode;
  leftAlign?: "end" | "center";
  accountId: string | null;
}) {
  const { pref, setTwoRows } = useTwoRows();
  const [stripRows, setStripRows] = useState(1);
  const twoRows = pref === "auto" ? stripRows === 2 : pref === "two";
  const rows = { pref, twoRows, stacked: stripRows === 2, setTwoRows };
  const translate = <HeaderTranslate accountId={accountId} />;
  return (
    <div role="region" aria-label="Window header" data-strip-rows={tabs ? stripRows : 1} className={cn(G.bar, tabs && "h-auto", "group/hdr flex items-end bg-[var(--inf-window,var(--color-bg))] border-[var(--inf-rule,var(--color-border))]")}>
      {tabs && <AllModelsTab />}
      {tabs && <CreatorTabs pref={pref} onRows={setStripRows} />}
      {!tabs && left && (
        <div
          data-testid="mp-header-left"
          className={cn("flex flex-1 min-w-0", leftAlign === "center" ? "self-center items-center" : "items-end")}
        >
          {left}
        </div>
      )}
      <HeaderControls actions={actions} translate={translate} rows={tabs ? rows : null} />
    </div>
  );
});
