"use client";


import { useCallback, useLayoutEffect, useRef, useState, type HTMLAttributes, type RefObject } from "react";
import { ArrowUpDown, EyeOff, Plus, UserX } from "lucide-react";

import { CreatorPlatformBadge } from "@/components/shell/PlatformSwitcher";
import { MissingCells } from "@/components/ui/MissingCells";
import { AccountAvatarPicture } from "@/components/ui/AccountAvatarPicture";
import { useScope } from "@/contexts/ScopeContext";
import { useCreatorWarmUp } from "@/hooks/useCreatorWarmUp";
import { useLiveMark } from "@/hooks/useDataAge";
import { useReorder } from "@/hooks/useReorder";
import { useOnScreenLease } from "@/hooks/useViewLease";
import { MP } from "@/lib/messagesPro";
import { CREATOR_TAB_DENSITY } from "@/lib/messagesProOurs";
import type { AccountMeta } from "@/lib/relay";
import { cn } from "@/lib/utils";
import type { LiveMark } from "./dataAge";
import { MENU, MENU_ITEM } from "./MenuParts";
import { OpenInNewWindowMenu } from "./OpenInNewWindowMenu";
import { amberTitle, type AmberCircle } from "./amberCircle";
import { circleTitle, type RedCircle } from "./redCircle";
import { OweMiniBadge, UnreadMiniBadge } from "./UnreadMiniBadge";
import { useCreatorTabs, useShownCreatorTabs, type CreatorSort, type CreatorTabsStore } from "./useCreatorTabs";
import { useFanListMenu } from "./useFanListMenu";
import { NO_CHATTER_TITLE, NO_MARK, NOBODY_TITLE, type WatchMark } from "./watchMark";
import { stripLayout, TAB_MAX_PX, useStripWidth, type Density } from "./stripLayout";

const G = MP.creatorTabs;
const O = MP.ours.CreatorTabs;
const DROP_MARK = { before: O.dropMarkBefore, after: O.dropMarkAfter } as const;
const MORE_FADE = "[mask-image:linear-gradient(to_right,#000_calc(100%_-_3rem),transparent)]";

function useMoreToRight(count: number) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [more, setMore] = useState(false);
  const measure = useCallback(() => {
    const el = ref.current;
    if (el) setMore(el.scrollLeft < el.scrollWidth - el.clientWidth - 1);
  }, []);
  useLayoutEffect(() => {
    measure();
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [measure, count]);
  return { ref, more, measure };
}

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

export function CreatorTabs({ twoRows }: { twoRows: boolean }) {
  const store = useCreatorTabs();
  const { ready, close, reopen, reorder, sort, setSort } = store;
  const { open, circles, ambers, marks, missing } = useShownCreatorTabs(store);
  const track = useOnScreenLease("strip");
  const { scope, setScope } = useScope();
  const { warm, hoverThen, clearHover } = useCreatorWarmUp();
  const activeId = scope.kind === "model" ? scope.accountId : null;
  const strip = useMoreToRight(open.length);
  const { density, rows, columns } = stripLayout(useStripWidth(strip.ref), open.length, twoRows);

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
      <div data-testid="mp-tab-tools" className={cn("self-center flex items-center", twoRows && O.tabToolsStacked)}>
        <AddCreator open={open} closed={store.closed} addRef={addRef} onPick={reopenTab} />
        <SortTabs sort={sort} onSort={setSort} />
      </div>
      <div ref={strip.ref} role="tablist" aria-label="Creator tabs" data-density={density} data-rows={rows}
        data-more={strip.more || undefined}
        onScroll={strip.measure}
        onWheel={(e) => { if (e.deltaY && !e.deltaX) e.currentTarget.scrollLeft += e.deltaY; }}
        style={{
          flexBasis: open.length * TAB_MAX_PX,
          gridTemplateColumns: `repeat(${columns}, minmax(${CREATOR_TAB_DENSITY[density].track}, ${TAB_MAX_PX}px))`,
        }}
        className={cn(G.strip, "relative grid items-end grow-0 shrink min-w-0 overflow-x-auto no-scrollbar",
          rows === 2 && O.twoRowStrip, strip.more && MORE_FADE)}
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
              marks={marks[a.id] ?? NO_MARK}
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
    </>
  );
}

function CreatorTab({
  account, circle, amber, marks, active, density, twoRows, dragging, dropMark, dragProps, onMove, tabRef, leaseRef, onPick, onClose, onHover, onHoverEnd,
}: {
  account: AccountMeta;
  circle: RedCircle;
  amber: AmberCircle;
  marks: WatchMark;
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
  const watched = [marks.nobody && NOBODY_TITLE, marks.noChatter && NO_CHATTER_TITLE].filter(Boolean);
  const title = [name, circleTitle(circle), amberTitle(amber), ...watched, mark?.title].filter(Boolean).join(" — ");
  const layout = CREATOR_TAB_DENSITY[density];
  const unknown = [
    circle.kind === "grey" && circleTitle(circle),
    amber.kind === "grey" && amberTitle(amber),
  ].filter(Boolean).join(" ");
  return (
    <OpenInNewWindowMenu href={creatorWindowHref(account.id)}>
      <div
        {...dragProps}
        ref={leaseRef}
        className={cn(
          G.tab,
          "group relative flex min-w-0 items-center",
          twoRows && O.rowTab,
          layout.tab,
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
          className={cn("flex flex-1 min-w-0 h-full items-center", layout.pick)}
        >
          <span className="relative flex flex-none">
            <span aria-hidden className={cn(G.avatar, "overflow-hidden flex-none")}>
              <AccountAvatarPicture account={account} letters={2} initialClassName="" deferMs={2500} />
            </span>
            {mark && <MarkDot mark={mark} />}
          </span>
          <span className={cn("flex min-w-0 flex-col items-start", layout.label)}>
            <span className={cn("flex min-w-0 max-w-full items-center gap-1", layout.label)}>
              <span className={cn(G.name, "min-w-0 truncate", layout.name)}>{name}</span>
              <span className={layout.platform}><CreatorPlatformBadge account={account} always /></span>
            </span>
            {(circle.kind === "count" || amber.kind === "count" || watched.length > 0) && (
              <>{" "}<span className={cn("flex flex-none items-center gap-0.5", layout.label)}>
                {circle.kind === "count" && <UnreadMiniBadge count={circle.text} className={layout.unread} />}
                {amber.kind === "count" && <OweMiniBadge count={amber.text} className={layout.owe} />}
                {marks.nobody && <EyeOff data-watch="nobody" aria-hidden className="size-3 flex-none text-warn" />}
                {marks.noChatter && <UserX data-watch="no-chatter" aria-hidden className="size-3 flex-none text-err" />}
              </span></>
            )}
            {watched.length > 0 && <>{" "}<span className="sr-only">{watched.join(". ")}</span></>}
            {unknown && <>{" "}<span className="sr-only">{unknown}</span></>}
          </span>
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
            layout.close,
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
