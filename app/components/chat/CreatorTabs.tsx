"use client";


import { memo, useCallback, useLayoutEffect, useMemo, useRef, useState, useTransition, type DragEvent, type RefObject } from "react";
import { ArrowUpDown, EyeOff, UserX } from "lucide-react";

import { CreatorPlatformBadge } from "@/components/shell/PlatformBadge";
import { MissingCells } from "@/components/ui/MissingCells";
import { AccountAvatarPicture } from "@/components/ui/AccountAvatarPicture";
import { useScope } from "@/contexts/ScopeContext";
import { useCreatorWarmUp } from "@/hooks/useCreatorWarmUp";
import { useGoneIds, useLiveMark } from "@/hooks/useDataAge";
import { useReorder } from "@/hooks/useReorder";
import { useStableHandler } from "@/hooks/useStableHandler";
import { modelSwitchStart } from "@/hooks/useVisibleWait";
import { useOnScreenLease } from "@/hooks/useViewLease";
import { MP } from "@/lib/messagesPro";
import { CREATOR_TAB_DENSITY } from "@/lib/messagesProOurs";
import { perfFgNow } from "@/lib/perfLog";
import type { AccountMeta } from "@/lib/relay";
import { cn } from "@/lib/utils";
import type { LiveMark } from "./dataAge";
import { MENU, MENU_ITEM } from "./MenuParts";
import { OpenInNewWindowMenu } from "./OpenInNewWindowMenu";
import { amberTitle, type AmberCircle } from "./amberCircle";
import { CreatorList, MarkDot } from "./CreatorList";
import { circleTitle, type RedCircle } from "./redCircle";
import { TabCloseIcon } from "./TabCloseIcon";
import { OweMiniBadge, UnreadMiniBadge } from "./UnreadMiniBadge";
import { useCreatorTabs, useShownCreatorTabs, type CreatorSort, type CreatorTabsStore } from "./useCreatorTabs";
import { chatTogglesInSettings } from "@/lib/chatToggles";
import { CREATOR_SORT_LABEL } from "./creatorSort";
import { useFanListMenu } from "./useFanListMenu";
import { NO_CHATTER_TITLE, NO_MARK, NOBODY_TITLE, type WatchMark } from "./watchMark";
import { stripLayout, TAB_MAX_PX, TAB_MIN_PX, useStripWidth, type Density, type RowsPref } from "./stripLayout";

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

function MarkWords({ mark }: { mark: LiveMark | null }) {
  return mark && <>{" "}<span className="sr-only">{mark.srText}</span></>;
}

type FocusTarget = { tab: string } | "add" | null;

export function CreatorTabs({ pref, onRows }: { pref: RowsPref; onRows?: (rows: number) => void }) {
  const store = useCreatorTabs();
  const { ready, close, reopen, reorder, sort, setSort } = store;
  const shownTabs = useShownCreatorTabs(store);
  const { circles, ambers, marks, missing } = shownTabs;
  const gone = useGoneIds(useMemo(() => [...shownTabs.open, ...store.closed], [shownTabs.open, store.closed]));
  const open = useMemo(() => shownTabs.open.filter((a) => !gone.has(a.id)), [shownTabs.open, gone]);
  const closedLive = useMemo(() => store.closed.filter((a) => !gone.has(a.id)), [store.closed, gone]);
  const track = useOnScreenLease("strip");
  const { scope, setScope } = useScope();
  const { warm, hoverThen, clearHover } = useCreatorWarmUp();
  const activeId = scope.kind === "model" ? scope.accountId : null;
  const [switching, startSwitch] = useTransition();
  const [pendingId, setPendingId] = useState<string | null>(null);
  const targetId = switching && pendingId !== null ? pendingId : activeId;
  const pendingSwitch = useRef<{ accountId: string; fg: number } | null>(null);
  useLayoutEffect(() => {
    const p = pendingSwitch.current;
    if (!p) return;
    if (p.accountId === activeId) {
      pendingSwitch.current = null;
      modelSwitchStart(p.accountId, p.fg);
    } else if (!switching) {
      pendingSwitch.current = null;
    }
  }, [activeId, switching]);
  const strip = useMoreToRight(open.length);
  const [wasTwo, setWasTwo] = useState(false);
  const { density, rows, columns } = stripLayout(useStripWidth(strip.ref), open.length, pref, wasTwo);
  useLayoutEffect(() => { setWasTwo(rows === 2); onRows?.(rows); }, [rows, onRows]);

  const tabRefs = useRef(new Map<string, HTMLButtonElement>());
  const addRef = useRef<HTMLButtonElement | null>(null);
  const focusNext = useRef<FocusTarget>(null);
  useLayoutEffect(() => {
    const target = focusNext.current;
    if (!target) return;
    focusNext.current = null;
    (target === "add" ? addRef.current : tabRefs.current.get(target.tab))?.focus();
  });
  const activeShown = open.some((a) => a.id === activeId);
  useLayoutEffect(() => {
    const el = strip.ref.current;
    const tab = activeId ? tabRefs.current.get(activeId) : undefined;
    if (!el || !tab) return;
    const s = el.getBoundingClientRect();
    const t = tab.getBoundingClientRect();
    if (t.left < s.left) el.scrollLeft -= s.left - t.left;
    else if (t.right > s.right) el.scrollLeft += t.right - s.right;
  }, [activeId, activeShown, rows, strip.ref]);

  const pick = (accountId: string) => {
    clearHover();
    setPendingId(accountId);
    startSwitch(() => setScope({ kind: "model", accountId }));
    warm(accountId);
  };

  const closeTab = (accountId: string) => {
    const left = open.filter((a) => a.id !== accountId);
    close(accountId);
    if (left.length === 0) {
      focusNext.current = "add";
      return;
    }
    const cancel = accountId === targetId && targetId !== activeId;
    const keep = left.find((a) => a.id === (cancel ? activeId : targetId));
    const next = keep ?? left[0];
    if (cancel) {
      setPendingId(null);
      startSwitch(() => setScope(scope));
    } else if (accountId === activeId && !keep) {
      pick(next.id);
    }
    focusNext.current = { tab: next.id };
  };

  const drag = useReorder(open, (next) => reorder(next.map((a) => a.id)), (a) => a.id);

  const onDragStart = useStableHandler((e: DragEvent, idx: number) => drag.onDragStart(e, idx));
  const onDragOver = useStableHandler((e: DragEvent, idx: number) => drag.onDragOver(e, idx));
  const onDrop = useStableHandler((e: DragEvent, idx: number) => drag.onDrop(e, idx));
  const onDragEnd = useStableHandler((e: DragEvent) => drag.onDragEnd(e));
  const onMove = useStableHandler((idx: number, dir: -1 | 1) => drag.onKeyboardMove(idx, dir));
  const onTabRef = useStableHandler((accountId: string, el: HTMLButtonElement | null) => {
    if (el) tabRefs.current.set(accountId, el);
    else tabRefs.current.delete(accountId);
  });
  const onPick = useStableHandler((accountId: string) => {
    if (accountId !== targetId) pendingSwitch.current = { accountId, fg: perfFgNow() };
    pick(accountId);
  });
  const onClose = useStableHandler((accountId: string) => closeTab(accountId));
  const onHover = useStableHandler((accountId: string) => hoverThen(() => warm(accountId)));

  const reopenTab = (accountId: string) => {
    reopen(accountId);
    pick(accountId);
    focusNext.current = { tab: accountId };
  };

  const listRows = useMemo(() => [
    ...open.map((account) => ({ account, opened: true, circle: circles[account.id], amber: ambers[account.id] })),
    ...closedLive.map((account) => ({ account, opened: false, circle: circles[account.id], amber: ambers[account.id] })),
  ], [open, closedLive, circles, ambers]);

  return (
    <>
      {missing?.length > 0 && <MissingCells cells={missing} />}
      {!chatTogglesInSettings() && (
        <div data-testid="mp-tab-tools" className={cn("self-center flex items-center", rows === 2 && O.tabToolsStacked)}>
          <SortTabs sort={sort} onSort={setSort} />
        </div>
      )}
      <div ref={strip.ref} role="tablist" aria-label="Creator tabs" data-density={density} data-rows={rows}
        data-more={strip.more || undefined}
        onScroll={strip.measure}
        onWheel={(e) => { if (e.deltaY && !e.deltaX) e.currentTarget.scrollLeft += e.deltaY; }}
        style={{
          flexBasis: open.length * TAB_MAX_PX,
          gridTemplateColumns: `repeat(${columns}, minmax(${TAB_MIN_PX}px, ${TAB_MAX_PX}px))`,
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
              pending={a.id === targetId && a.id !== activeId}
              density={density}
              twoRows={rows === 2}
              dragging={from === idx}
              dropMark={dropMark}
              index={idx}
              onDragStart={onDragStart}
              onDragOver={onDragOver}
              onDrop={onDrop}
              onDragEnd={onDragEnd}
              onMove={onMove}
              onTabRef={onTabRef}
              leaseRef={track(a.id)}
              onPick={onPick}
              onClose={onClose}
              onHover={onHover}
              onHoverEnd={clearHover}
            />
          );
        })}
      </div>
      <CreatorList
        rows={listRows}
        addRef={addRef}
        onPick={reopenTab}
      />
      {ready && open.length === 0 && (
        <span className={cn(G.empty, "whitespace-nowrap text-fg-dim")}>
          {store.closed.length > 0 || gone.size > 0
            ? "All creator tabs closed — use + to add one"
            : "No creators on this relay"}
        </span>
      )}
    </>
  );
}

type CreatorTabProps = {
  account: AccountMeta;
  circle: RedCircle;
  amber: AmberCircle;
  marks: WatchMark;
  active: boolean;
  pending: boolean;
  density: Density;
  twoRows: boolean;
  dragging: boolean;
  dropMark: keyof typeof DROP_MARK | null;
  index: number;
  onDragStart: (e: DragEvent, index: number) => void;
  onDragOver: (e: DragEvent, index: number) => void;
  onDrop: (e: DragEvent, index: number) => void;
  onDragEnd: (e: DragEvent) => void;
  onMove: (index: number, dir: -1 | 1) => void;
  onTabRef: (accountId: string, el: HTMLButtonElement | null) => void;
  leaseRef: (el: Element | null) => void;
  onPick: (accountId: string) => void;
  onClose: (accountId: string) => void;
  onHover: (accountId: string) => void;
  onHoverEnd: () => void;
};

const BY_VALUE = new Set<keyof CreatorTabProps>(["circle", "amber", "marks"]);

function flatSame(a: object, b: object): boolean {
  if (a === b) return true;
  const ka = Object.keys(a) as (keyof typeof a)[];
  return ka.length === Object.keys(b).length && ka.every((k) => Object.is(a[k], b[k]));
}

function sameTabProps(prev: CreatorTabProps, next: CreatorTabProps): boolean {
  return (Object.keys(next) as (keyof CreatorTabProps)[]).every((k) =>
    BY_VALUE.has(k) ? flatSame(prev[k] as object, next[k] as object) : Object.is(prev[k], next[k]));
}

const CreatorTab = memo(function CreatorTab({
  account, circle, amber, marks, active, pending, density, twoRows, dragging, dropMark, index,
  onDragStart, onDragOver, onDrop, onDragEnd, onMove, onTabRef, leaseRef, onPick, onClose, onHover, onHoverEnd,
}: CreatorTabProps) {
  const id = account.id;
  const tabRef = useCallback((el: HTMLButtonElement | null) => onTabRef(id, el), [onTabRef, id]);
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
        draggable
        onDragStart={(e) => onDragStart(e, index)}
        onDragOver={(e) => onDragOver(e, index)}
        onDrop={(e) => onDrop(e, index)}
        onDragEnd={onDragEnd}
        ref={leaseRef}
        data-pending={pending || undefined}
        className={cn(
          G.tab,
          "group relative flex min-w-0 items-center",
          twoRows && O.rowTab,
          layout.tab,
          active
            ? "bg-[var(--inf-tab-on,var(--color-panel))] border-transparent text-fg"
            : "border-transparent text-fg hover:bg-[var(--inf-tab,var(--color-panel))]",
          pending && "bg-accent/5",
          dropMark && "inset-shadow-accent",
          dropMark && DROP_MARK[dropMark],
          dragging && "opacity-40",
        )}
      >
        <button
          ref={tabRef}
          type="button"
          role="tab"
          data-track="creator-tab"
          aria-selected={active}
          aria-busy={pending || undefined}
          onClick={() => onPick(id)}
          onKeyDown={(e) => {
            if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
            e.preventDefault();
            onMove(index, e.key === "ArrowLeft" ? -1 : 1);
          }}
          onMouseEnter={() => onHover(id)}
          onMouseLeave={onHoverEnd}
          onFocus={() => onHover(id)}
          onBlur={onHoverEnd}
          title={title}
          className={cn("flex flex-1 min-w-0 h-full items-center", layout.pick)}
        >
          <span className="relative flex flex-none">
            <span aria-hidden className={cn(G.avatar, "overflow-hidden flex-none")}>
              <AccountAvatarPicture account={account} letters={2} initialClassName="" deferMs={2500} sizePx={26} />
            </span>
            {mark && <MarkDot mark={mark} />}
          </span>
          <span className="flex min-w-0 flex-col items-start">
            <span className="flex min-w-0 max-w-full items-center gap-1">
              <span className={cn(G.name, "min-w-0", layout.name)}>{name}</span>
              <span className={layout.platform}><CreatorPlatformBadge account={account} always /></span>
            </span>
            {(circle.kind === "count" || amber.kind === "count" || watched.length > 0) && (
              <>{" "}<span className="flex flex-none items-center gap-0.5">
                {circle.kind === "count" && <UnreadMiniBadge count={circle.text} className={layout.pill} />}
                {amber.kind === "count" && <OweMiniBadge count={amber.text} className={layout.pill} />}
                {watched.length > 0 && (
                  <span className={layout.watch}>
                    {marks.nobody && <EyeOff data-watch="nobody" aria-hidden className="size-3 flex-none text-warn" />}
                    {marks.noChatter && <UserX data-watch="no-chatter" aria-hidden className="size-3 flex-none text-err" />}
                  </span>
                )}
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
          onClick={() => onClose(id)}
          aria-label={`Close ${name}`}
          title="Close this tab (reopen from +)"
          className={cn(
            G.close,
            "flex-none grid place-items-center hover:brightness-125",
            layout.close,
          )}
        >
          <TabCloseIcon />
        </button>
      </div>
    </OpenInNewWindowMenu>
  );
}, sameTabProps);

function SortTabs({ sort, onSort }: { sort: CreatorSort; onSort: (sort: CreatorSort) => void }) {
  const { open, setOpen, ref, triggerProps, menuProps } = useFanListMenu<HTMLDivElement>();
  return (
    <div ref={ref} className="relative self-center flex-none">
      <button
        type="button"
        {...triggerProps}
        aria-label="Sort creator tabs"
        title={`Sort creator tabs: ${CREATOR_SORT_LABEL[sort]}`}
        className={cn(MP.windowHeader.addCreator, "grid place-items-center text-fg-dim hover:text-fg hover:bg-bg-elev-1")}
      >
        <ArrowUpDown aria-hidden className={MP.windowHeader.addCreatorIcon} />
      </button>
      {open && (
        <section {...menuProps} aria-label="Sort creator tabs" className={cn(MENU, O.pickerPlace)}>
          {(Object.keys(CREATOR_SORT_LABEL) as CreatorSort[]).map((key) => (
            <button
              key={key}
              type="button"
              aria-pressed={sort === key}
              onClick={() => { setOpen(false); onSort(key); }}
              className={MENU_ITEM}
            >
              <span aria-hidden className="w-4 text-center">{sort === key ? "✓" : ""}</span>
              <span>{CREATOR_SORT_LABEL[key]}</span>
            </button>
          ))}
        </section>
      )}
    </div>
  );
}
