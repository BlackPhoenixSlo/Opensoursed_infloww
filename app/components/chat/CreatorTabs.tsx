"use client";


import { useLayoutEffect, useRef, type HTMLAttributes, type RefObject } from "react";
import { ArrowUpDown, Plus } from "lucide-react";

import { CreatorPlatformBadge } from "@/components/shell/PlatformSwitcher";
import { MissingCells } from "@/components/ui/MissingCells";
import { AccountAvatarPicture } from "@/components/ui/AccountAvatarPicture";
import { useScope } from "@/contexts/ScopeContext";
import { useCreatorWarmUp } from "@/hooks/useCreatorWarmUp";
import { useLiveMark } from "@/hooks/useDataAge";
import { useReorder } from "@/hooks/useReorder";
import { useOnScreenLease } from "@/hooks/useViewLease";
import { MP } from "@/lib/messagesPro";
import type { AccountMeta } from "@/lib/relay";
import { cn } from "@/lib/utils";
import type { LiveMark } from "./dataAge";
import { MENU, MENU_ITEM } from "./MenuParts";
import { OpenInNewWindowMenu } from "./OpenInNewWindowMenu";
import { amberTitle, type AmberCircle } from "./amberCircle";
import { circleTitle, type RedCircle } from "./redCircle";
import { GreyMiniBadge, OweMiniBadge, UnreadMiniBadge } from "./UnreadMiniBadge";
import { useCreatorTabs, useShownCreatorTabs, type CreatorSort, type CreatorTabsStore } from "./useCreatorTabs";
import { useFanListMenu } from "./useFanListMenu";
import { stripLayout, TAB_MAX_PX, useStripWidth, type Density } from "./stripLayout";

const G = MP.creatorTabs;
const O = MP.ours.CreatorTabs;
const DROP_MARK = { before: O.dropMarkBefore, after: O.dropMarkAfter } as const;

function creatorWindowHref(accountId: string): string {
  return `/messages-pro?account=${encodeURIComponent(accountId)}`;
}

function MarkDot({ mark }: { mark: LiveMark }) {
  return (
    <span
      data-live-mark={mark.kind}
      className={cn(O.liveMark, "ring-[var(--inf-tab,var(--color-panel))]", mark.kind === "dead" ? "bg-err" : "bg-warn")}
    />
  );
}

function MarkWords({ mark }: { mark: LiveMark | null }) {
  return mark && <>{" "}<span className="sr-only">{mark.srText}</span></>;
}

type FocusTarget = { tab: string } | "add" | null;

export function CreatorTabs() {
  const store = useCreatorTabs();
  const { ready, close, reopen, reorder, sort, setSort, twoRows } = store;
  const { open, circles, ambers, missing } = useShownCreatorTabs(store);
  const track = useOnScreenLease("strip");
  const { scope, setScope } = useScope();
  const { warm, hoverThen, clearHover } = useCreatorWarmUp();
  const activeId = scope.kind === "model" ? scope.accountId : null;
  const stripRef = useRef<HTMLDivElement | null>(null);
  const { density, rows, columns } = stripLayout(useStripWidth(stripRef), open.length, twoRows);

  const tabRefs = useRef(new Map<string, HTMLButtonElement>());
  const addRef = useRef<HTMLButtonElement | null>(null);
  const focusNext = useRef<FocusTarget>(null);
  useLayoutEffect(() => {
    const target = focusNext.current;
    if (!target) return;
    focusNext.current = null;
    (target === "add" ? addRef.current : tabRefs.current.get(target.tab))?.focus();
  });

  const pick = (accountId: string) => {
    clearHover();
    setScope({ kind: "model", accountId });
    warm(accountId);
  };

  const closeTab = (accountId: string) => {
    const left = open.filter((a) => a.id !== accountId);
    close(accountId);
    if (left.length === 0) {
      focusNext.current = "add";
      return;
    }
    const stillActive = left.find((a) => a.id === activeId);
    const next = stillActive ?? left[0];
    if (accountId === activeId) pick(next.id);
    focusNext.current = { tab: next.id };
  };

  const drag = useReorder(open, (next) => reorder(next.map((a) => a.id)), (a) => a.id);

  const reopenTab = (accountId: string) => {
    reopen(accountId);
    pick(accountId);
    focusNext.current = { tab: accountId };
  };

  return (
    <>
      {missing?.length > 0 && <MissingCells cells={missing} />}
      <div ref={stripRef} role="tablist" aria-label="Creator tabs" data-density={density} data-rows={rows}
        style={{
          flexBasis: open.length * TAB_MAX_PX,
          gridTemplateColumns: `repeat(${columns}, minmax(${density === "tight" ? "max-content" : 0}, ${TAB_MAX_PX}px))`,
        }}
        className={cn(G.strip, "grid items-end grow-0 shrink min-w-0 overflow-x-auto no-scrollbar", rows === 2 && O.twoRowStrip)}
      >
        {open.map((a, idx) => {
          const from = drag.draggingIndex;
          const dropMark = from === null || from === idx || drag.dragOverIndex !== idx
            ? null
            : idx < from ? "before" : "after";
          return (
            <CreatorTab
              key={a.id}
              account={a}
              circle={circles[a.id]}
              amber={ambers[a.id]}
              active={a.id === activeId}
              density={density}
              twoRows={rows === 2}
              dragging={from === idx}
              dropMark={dropMark}
              dragProps={{
                draggable: true,
                onDragStart: (e) => drag.onDragStart(e, idx),
                onDragOver: (e) => drag.onDragOver(e, idx),
                onDrop: (e) => drag.onDrop(e, idx),
                onDragEnd: drag.onDragEnd,
              }}
              onMove={(dir) => drag.onKeyboardMove(idx, dir)}
              tabRef={(el) => {
                if (el) tabRefs.current.set(a.id, el);
                else tabRefs.current.delete(a.id);
              }}
              leaseRef={track(a.id)}
              onPick={() => pick(a.id)}
              onClose={() => closeTab(a.id)}
              onHover={() => hoverThen(() => warm(a.id))}
              onHoverEnd={clearHover}
            />
          );
        })}
      </div>
      {ready && open.length === 0 && (
        <span className={cn(G.empty, "whitespace-nowrap text-fg-dim")}>
          {store.closed.length > 0
            ? "All creator tabs closed — use + to add one"
            : "No creators on this relay"}
        </span>
      )}
      <AddCreator open={open} closed={store.closed} addRef={addRef} onPick={reopenTab} />
      <SortTabs sort={sort} onSort={setSort} />
    </>
  );
}

function CreatorTab({
  account, circle, amber, active, density, twoRows, dragging, dropMark, dragProps, onMove, tabRef, leaseRef, onPick, onClose, onHover, onHoverEnd,
}: {
  account: AccountMeta;
  circle: RedCircle;
  amber: AmberCircle;
  active: boolean;
  density: Density;
  twoRows: boolean;
  dragging: boolean;
  dropMark: keyof typeof DROP_MARK | null;
  dragProps: Pick<HTMLAttributes<HTMLDivElement>,
    "draggable" | "onDragStart" | "onDragOver" | "onDrop" | "onDragEnd">;
  onMove: (dir: -1 | 1) => void;
  tabRef: (el: HTMLButtonElement | null) => void;
  leaseRef: (el: Element | null) => void;
  onPick: () => void;
  onClose: () => void;
  onHover: () => void;
  onHoverEnd: () => void;
}) {
  const name = account.nickname || account.id;
  const mark = useLiveMark(account);
  const title = [name, circleTitle(circle), amberTitle(amber), mark?.title].filter(Boolean).join(" — ");
  const tight = density === "tight";
  const short = density === "short";
  const hasBadges = circle.kind === "count" || amber.kind === "count";
  const badges = (
    <>
      {circle.kind === "count" && <UnreadMiniBadge count={circle.text} className={tight ? "sr-only" : undefined} />}
      {circle.kind === "grey" && <GreyMiniBadge />}
      {amber.kind !== "none" && (
        <OweMiniBadge count={amber.kind === "count" ? amber.text : null} className={tight ? O.tightOwe : undefined} />
      )}
    </>
  );
  return (
    <OpenInNewWindowMenu href={creatorWindowHref(account.id)}>
      <div
        {...dragProps}
        ref={leaseRef}
        className={cn(
          G.tab,
          "group relative flex min-w-0 items-center",
          twoRows && O.rowTab,
          tight && O.compactTab,
          short && O.shortTab,
          active
            ? "bg-accent/15 border-accent/55 text-fg"
            : "border-transparent text-fg hover:bg-[var(--inf-tab,var(--color-panel))]",
          (active || dropMark) && "inset-shadow-accent",
          dropMark ? DROP_MARK[dropMark] : active && G.tabActive,
          dragging && "opacity-40",
        )}
      >
        <button
          ref={tabRef}
          type="button"
          role="tab"
          aria-selected={active}
          onClick={onPick}
          onKeyDown={(e) => {
            if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
            e.preventDefault();
            onMove(e.key === "ArrowLeft" ? -1 : 1);
          }}
          onMouseEnter={onHover}
          onMouseLeave={onHoverEnd}
          onFocus={onHover}
          onBlur={onHoverEnd}
          title={title}
          className={cn(O.tabPick, "flex flex-1 min-w-0 h-full items-center", tight && cn(O.compactPick, "relative"), short && O.shortPick)}
        >
          <span aria-hidden className="relative flex flex-none">
            <span className={cn(G.avatar, "overflow-hidden flex-none")}>
              <AccountAvatarPicture account={account} letters={2} initialClassName="" />
            </span>
            {mark && <MarkDot mark={mark} />}
            {short && <span className={O.tightPlatform}><CreatorPlatformBadge account={account} always /></span>}
          </span>
          {tight ? (
            <>
              <span className="sr-only">{name}</span>
              {" "}<span className={O.tightPlatform}><CreatorPlatformBadge account={account} always /></span>
              {badges}
            </>
          ) : (
            <span className="flex min-w-0 flex-col items-start">
              <span className="flex min-w-0 max-w-full items-center gap-1">
                <span className={cn(G.name, short && O.shortName, "min-w-0 truncate")}>{name}</span>
                {!short && <CreatorPlatformBadge account={account} always />}
              </span>
              {hasBadges ? <>{" "}<span className="flex flex-none items-center gap-0.5">{badges}</span></> : badges}
            </span>
          )}
          <MarkWords mark={mark} />
        </button>
        {/* Sibling of the tab, not inside it: a button cannot nest in a button and would join the tab's accessible name. */}
        <button
          type="button"
          onClick={onClose}
          aria-label={`Close ${name}`}
          title="Close this tab (reopen from +)"
          className={cn(
            G.close,
            "flex-none grid place-items-center bg-fg-dim/30 text-fg hover:bg-fg-dim/60",
            density !== "full" && cn(O.compactClose, "absolute z-10 hidden bg-bg-elev-1 group-hover:grid group-focus-within:grid"),
          )}
        >
          <span aria-hidden>✕</span>
        </button>
        {!active && <span aria-hidden className={cn(G.sep, "absolute bg-[var(--inf-rule,var(--color-border))]")} />}
      </div>
    </OpenInNewWindowMenu>
  );
}

function AddCreator({
  open, closed, addRef, onPick,
}: {
  open: AccountMeta[];
  closed: CreatorTabsStore["closed"];
  addRef: RefObject<HTMLButtonElement | null>;
  onPick: (accountId: string) => void;
}) {
  const { open: menuOpen, setOpen, ref, triggerProps, menuProps } = useFanListMenu<HTMLDivElement>();
  const rows = [
    ...open.map((account) => ({ account, meta: "open" })),
    ...closed.map((account) => ({ account, meta: "add" })),
  ];
  return (
    <div ref={ref} className="relative self-center flex-none">
      <button
        ref={addRef}
        type="button"
        {...triggerProps}
        aria-label="Add a Creator"
        title="Add a Creator"
        className={cn(MP.windowHeader.addCreator, "grid place-items-center text-fg-dim hover:text-fg hover:bg-bg-elev-1")}
      >
        <Plus aria-hidden className={MP.windowHeader.addCreatorIcon} />
      </button>
      {menuOpen && (
        <section
          {...menuProps}
          aria-label="Creator picker"
          className={cn(MENU, O.pickerPlace)}
        >
          <div className={cn(MP.menu.head, "uppercase text-fg-dim")}>Creators on this relay ({rows.length})</div>
          {rows.map(({ account, meta }) => (
            <PickerRow key={account.id} account={account} meta={meta} onPick={() => { setOpen(false); onPick(account.id); }} />
          ))}
        </section>
      )}
    </div>
  );
}

function PickerRow({ account, meta, onPick }: { account: AccountMeta; meta: string; onPick: () => void }) {
  const mark = useLiveMark(account);
  return (
    <button type="button" onClick={onPick} title={mark?.title} className={MENU_ITEM}>
      <span aria-hidden className="relative flex flex-none">
        <span className={cn(MP.menu.avatar, "overflow-hidden flex-none")}>
          <AccountAvatarPicture account={account} letters={2} initialClassName="" />
        </span>
        {mark && <MarkDot mark={mark} />}
      </span>
      <span className="min-w-0 truncate">{account.nickname || account.id}</span>
      <CreatorPlatformBadge account={account} always />
      {" "}
      <span className={cn(MP.menu.meta, "ml-auto flex-none text-fg-dim")}>{meta}</span>
      <MarkWords mark={mark} />
    </button>
  );
}

const SORT_LABEL: Record<CreatorSort, string> = {
  custom: "Custom order",
  unread: "Most unread first",
  az: "A – Z",
  za: "Z – A",
};

function SortTabs({ sort, onSort }: { sort: CreatorSort; onSort: (sort: CreatorSort) => void }) {
  const { open, setOpen, ref, triggerProps, menuProps } = useFanListMenu<HTMLDivElement>();
  return (
    <div ref={ref} className="relative self-center flex-none">
      <button
        type="button"
        {...triggerProps}
        aria-label="Sort creator tabs"
        title={`Sort creator tabs: ${SORT_LABEL[sort]}`}
        className={cn(MP.windowHeader.addCreator, "grid place-items-center text-fg-dim hover:text-fg hover:bg-bg-elev-1")}
      >
        <ArrowUpDown aria-hidden className={MP.windowHeader.addCreatorIcon} />
      </button>
      {open && (
        <section {...menuProps} aria-label="Sort creator tabs" className={cn(MENU, O.pickerPlace)}>
          {(Object.keys(SORT_LABEL) as CreatorSort[]).map((key) => (
            <button
              key={key}
              type="button"
              aria-pressed={sort === key}
              onClick={() => { setOpen(false); onSort(key); }}
              className={MENU_ITEM}
            >
              <span aria-hidden className="w-4 text-center">{sort === key ? "✓" : ""}</span>
              <span>{SORT_LABEL[key]}</span>
            </button>
          ))}
        </section>
      )}
    </div>
  );
}
