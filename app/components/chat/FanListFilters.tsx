"use client";


import { useCallback, useState, useTransition, type CSSProperties } from "react";
import { ChevronDown, ListFilter, Lock, Mail, RotateCw, Settings } from "lucide-react";
import type { BlurMode } from "@/hooks/useBlurMode";
import type { ChatFolder } from "@/hooks/useChatFolders";
import type { ChatSortMode } from "@/hooks/useChatSortMode";
import { useUnreadBadgeAge } from "@/hooks/useDataAge";
import { MP } from "@/lib/messagesPro";
import { extraTitle } from "@/lib/openinflowwwwExtras";
import { cn } from "@/lib/utils";
import type { InboxModel } from "@/lib/splitInbox";
import { ExtraMenuRow } from "./ExtraMenuRow";
import { InboxSegments } from "./InboxSegments";
import type { FanListChipSet } from "./fanListChipSet";
import { MENU, MENU_ITEM } from "./MenuParts";
import { useFanListMenu } from "./useFanListMenu";

const G = MP.fanList;
const O = MP.ours.FanListFilters;

const SETTINGS_ROW = cn(MENU_ITEM, "cursor-pointer select-none");

const MENU_SUB_LINE = cn(O.menuSubLine, "text-fg-dim");

const CHIP_SCROLLER = cn(O.chipScroller, "flex min-w-0 items-center overflow-x-auto no-scrollbar");

const ICON_BUTTON = cn(G.gear, O.gear, "grid place-items-center border-border");
const ICON_IDLE = "text-fg-dim hover:text-fg hover:bg-bg-elev-1";
const ICON_ACTIVE = "bg-accent text-white border-accent";

const PIN_LISTS = "Pin lists as chips";

export function MenuDivider() {
  return <div role="separator" className={cn(MP.menu.divider, "bg-border")} />;
}

const SORT_ORDERS: Record<ChatSortMode, { label: string; sub?: string; old?: string }> = {
  oldest: { label: "Oldest first" },
  recent: { label: "Newest first" },
  spend: { label: "Amount spent" },
  "spend-unread": {
    label: "Spend + unread on top", sub: "unread → owe reply → idle",
    old: "Unread → owe-reply → idle, spend desc within each tier",
  },
  hybrid: {
    label: "Spend + recency", sub: "spend × time-decay",
    old: "Spend × decay. Half-life: idle 1h, owe-reply 2h, unread 3h. Below $3 effective, unread wins.",
  },
};
const NEWEST_FIRST: ChatSortMode = "recent";
const EXTRA_SORT_ORDERS = (["spend", "spend-unread", "hybrid"] as const)
  .map((key) => ({ key, ...SORT_ORDERS[key] }));

type SortChoice = {
  sortMode: ChatSortMode;
  onSortModeChange: (next: ChatSortMode) => void;
  oldestAllowed?: boolean;
};

// `owe-reply` is client-side only: OF has no filter for "fan sent last, we haven't replied", so FanList fetches all and filters locally.
type BuiltinFilter = "all" | "unread" | "pinned" | "who_tipped" | "unread_tips" | "priority" | "owe-reply";

export type ActiveChip =
  | { kind: "builtin"; key: BuiltinFilter }
  | { kind: "folder"; listId: string };

type GearSettings = {
  markingAll: boolean;
  hasUnread: boolean;
  onMarkAllRead: () => void;
  keepDrawerOpen: boolean;
  onKeepDrawerOpenChange: (next: boolean) => void;
  blurMode: BlurMode;
  onBlurModeChange: (next: BlurMode) => void;
  compactMedia: boolean;
  onCompactMediaChange: (next: boolean) => void;
  onSelectChats: () => void;
  onPreloadSelectChats?: () => void;
};

export function FanListFilters({
  active, onActiveChange, unreadCount, unreadAge, unreadAgeSources, deadCreators, activeCount, oweReplyCount, elsewhereUnread = 0,
  pinnedFolders, hasLists, onOpenFolderPicker,
  showInboxSelector, groupCount, group, groupCustom = false, groupLocked = false, onGroupChange,
  inboxModels, onModelGroupChange, onOpenSplitInbox,
  fetching, onRefresh, sortMode, onSortModeChange, oldestAllowed = false, chips,
  showAiReplies = false, aiRepliesActive = false, onToggleAiReplies, ...gear
}: {
  active: ActiveChip;
  onActiveChange: (next: ActiveChip) => void;
  unreadCount: number;
  unreadAge?: ChipAge | null;
  unreadAgeSources?: readonly string[];
  deadCreators?: ReadonlySet<string>;
  activeCount: number;
  oweReplyCount: number;
  elsewhereUnread?: number;
  pinnedFolders: ChatFolder[];
  hasLists: boolean;
  onOpenFolderPicker: () => void;
  showInboxSelector: boolean;
  groupCount: number;
  group: number | null;
  groupCustom?: boolean;
  groupLocked?: boolean;
  onGroupChange: (group: number | null) => void;
  inboxModels: readonly InboxPickRow[] | null;
  onModelGroupChange: (accountId: string, group: number | null) => void;
  onOpenSplitInbox: (() => void) | null;
  fetching: boolean;
  onRefresh: () => void;
  chips: FanListChipSet;
  showAiReplies?: boolean;
  aiRepliesActive?: boolean;
  onToggleAiReplies?: () => void;
} & SortChoice & GearSettings) {
  const [chipPending, startChipTransition] = useTransition();
  const [pendingChip, setPendingChip] = useState<ActiveChip | null>(null);
  const pending = chipPending ? pendingChip : null;
  const shownActive: ActiveChip | null = aiRepliesActive ? null : active;
  const pickChip = useCallback((next: ActiveChip) => {
    setPendingChip(next);
    startChipTransition(() => onActiveChange(next));
  }, [onActiveChange]);
  return (
    <>
      <div role="group" aria-label="Inbox, settings and sort" className={cn(G.filters, "relative flex flex-wrap items-center")}>
        {showInboxSelector && (
          <InboxSelector
            groupCount={groupCount}
            group={group}
            custom={groupCustom}
            locked={groupLocked}
            onGroupChange={onGroupChange}
            models={inboxModels}
            onModelGroupChange={onModelGroupChange}
            onOpenSettings={onOpenSplitInbox}
          />
        )}
        <GearMenu {...gear} onPinLists={hasLists ? onOpenFolderPicker : undefined} />
        <SortControl sortMode={sortMode} onSortModeChange={onSortModeChange} oldestAllowed={oldestAllowed} />
        <div className="flex-1" />
        <div className={cn(G.sort, "flex items-center text-fg-dim")}>
          <button
            type="button"
            data-track="chat-refresh"
            onClick={onRefresh}
            disabled={fetching}
            className={cn(O.sortButton, "grid place-items-center hover:text-fg disabled:opacity-50")}
            title="Refresh inbox"
            aria-label="Refresh inbox"
          >
            <RotateCw className={cn(G.sortIcon, fetching && "animate-spin")} />
          </button>
        </div>
      </div>
      <div role="group" aria-label="Fan List filters" className={cn(G.chips, O.rowPull, "flex items-center")}>
        <div className={CHIP_SCROLLER}>
          <BuiltinChip filter="all" active={shownActive} pending={pending} onActiveChange={pickChip}>All</BuiltinChip>
          <BuiltinChip
            filter="owe-reply" active={shownActive} pending={pending} onActiveChange={pickChip} count={oweReplyCount} amber
            title={extraTitle("Owe reply", "Chats where the fan sent the last message and we haven't replied")}
          >Owe reply</BuiltinChip>
          {chips.priority && (
            <BuiltinChip filter="priority" active={shownActive} pending={pending} onActiveChange={pickChip} activeCount={activeCount}>Priority</BuiltinChip>
          )}
          {unreadAgeSources && deadCreators ? (
            <UnreadChipWithAge
              active={shownActive}
              pending={pending}
              onActiveChange={pickChip}
              count={unreadCount}
              sources={unreadAgeSources}
              deadCreators={deadCreators}
            />
          ) : (
            <BuiltinChip filter="unread" active={shownActive} pending={pending} onActiveChange={pickChip} count={unreadCount} age={unreadAge}>Unread</BuiltinChip>
          )}
          {chips.who_tipped && (
            <BuiltinChip filter="who_tipped" active={shownActive} pending={pending} onActiveChange={pickChip} activeCount={activeCount}>With Tips</BuiltinChip>
          )}
          {chips.pinned && (
            <BuiltinChip filter="pinned" active={shownActive} pending={pending} onActiveChange={pickChip} activeCount={activeCount}>Pinned</BuiltinChip>
          )}
          {chips.unread_tips && (
            <BuiltinChip filter="unread_tips" active={shownActive} pending={pending} onActiveChange={pickChip} activeCount={activeCount}>Unread with tips</BuiltinChip>
          )}
          {pinnedFolders.map((f) => {
            const id = String(f.id);
            const isActive = shownActive?.kind === "folder" && shownActive.listId === id;
            return (
              <FilterChip
                key={id}
                active={isActive}
                pending={!isActive && pending?.kind === "folder" && pending.listId === id}
                onClick={() => pickChip(isActive ? { kind: "builtin", key: "all" } : { kind: "folder", listId: id })}
                title={f.name || `List #${id}`}
                count={isActive ? activeCount : null}
              >
                <span className="sr-only">Folder</span>{" "}{f.name || `List #${id}`}
              </FilterChip>
            );
          })}
          {showAiReplies && (
            <FilterChip
              active={aiRepliesActive}
              onClick={() => onToggleAiReplies?.()}
              title="See threads most recently replied to by the AI bot"
            >AI replies</FilterChip>
          )}
        </div>
      </div>
      {elsewhereUnread > 0 && (
        <p data-testid="elsewhere-unread" className="px-3 pb-1 text-xs text-fg-dim">
          {elsewhereUnread >= 9 ? "9+" : elsewhereUnread} unread in other inboxes
        </p>
      )}
    </>
  );
}

export type InboxPickRow = InboxModel & { name: string };

function InboxSelector({
  groupCount, group, custom, locked, onGroupChange, models, onModelGroupChange, onOpenSettings,
}: {
  groupCount: number;
  group: number | null;
  custom: boolean;
  locked: boolean;
  onGroupChange: (group: number | null) => void;
  models: readonly InboxPickRow[] | null;
  onModelGroupChange: (accountId: string, group: number | null) => void;
  onOpenSettings: (() => void) | null;
}) {
  const { open, setOpen, ref, triggerProps, menuProps } = useFanListMenu<HTMLDivElement>();
  if (open && locked) setOpen(false);
  const label = custom ? "Custom" : group == null ? "All inboxes" : `Inbox ${group}`;
  return (
    <div ref={ref} className="relative flex-1">
      <button
        type="button"
        {...triggerProps}
        disabled={locked}
        title={locked ? "Your inbox, set by the owner (Split Inbox)" : "Choose which inbox to show (Split Inbox)"}
        className={cn(G.inbox, "w-full flex items-center text-left border-border text-fg hover:border-border-light")}
      >
        <Mail className={cn(G.inboxIcon, "shrink-0 text-fg-dim")} />
        <span className="truncate">{label}</span>
        <ChevronDown className="size-3.5 shrink-0 ml-auto text-fg-dim" />
      </button>
      {open && (
        <InboxMenu
          menuProps={menuProps}
          groupCount={groupCount}
          custom={custom}
          models={models}
          close={() => setOpen(false)}
          onGroupChange={onGroupChange}
          onModelGroupChange={onModelGroupChange}
          onOpenSettings={onOpenSettings}
        />
      )}
    </div>
  );
}

function InboxMenu({
  menuProps, groupCount, custom, models, close, onGroupChange, onModelGroupChange, onOpenSettings,
}: {
  menuProps: { id: string; style?: CSSProperties };
  groupCount: number;
  custom: boolean;
  models: readonly InboxPickRow[] | null;
  close: () => void;
  onGroupChange: (group: number | null) => void;
  onModelGroupChange: (accountId: string, group: number | null) => void;
  onOpenSettings: (() => void) | null;
}) {
  const [showCustom, setShowCustom] = useState(custom);
  const groups = groupCount > 1 ? Array.from({ length: groupCount }, (_, i) => i + 1) : [];
  const choose = (next: number | null) => { close(); onGroupChange(next); };
  return (
    <section {...menuProps} aria-label="Inboxes" className={cn(MENU, O.menuPlaceStart, "flex flex-col overflow-y-auto")}>
      <div data-testid="inbox-menu-scroll" className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
        <div role="group" aria-label="Inbox groups">
          <button type="button" onClick={() => choose(null)} className={MENU_ITEM}>
            All inboxes
          </button>
          {groups.map((g) => (
            <button key={g} type="button" onClick={() => choose(g)} className={MENU_ITEM}>
              Inbox {g}
            </button>
          ))}
          {models && (
            <button type="button" aria-expanded={showCustom} onClick={() => setShowCustom((v) => !v)} className={MENU_ITEM}>
              Custom
              <ChevronDown className={cn("size-3.5 shrink-0 ml-auto text-fg-dim", showCustom && "rotate-180")} />
            </button>
          )}
        </div>
        {models && showCustom && (
          <ul aria-label="Inbox per model" className="flex flex-col gap-1 px-2.5 py-1">
            {models.map((m) => (
              <li key={m.accountId} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                <span className="min-w-0 truncate">{m.name}</span>
                {m.failed ? (
                  <span className="flex shrink-0 items-center gap-2">
                    <span className="text-xs text-err">Couldn&apos;t load</span>
                    <InboxSegments label={m.name} value={m.pick} groups={0} withAll onPick={(g) => onModelGroupChange(m.accountId, g)} />
                  </span>
                ) : m.groupCount == null ? <span className="text-xs text-fg-dim">Loading…</span>
                  : m.groupCount <= 1 ? <span className="text-xs text-fg-dim">Not split</span>
                    : (
                      <span className="flex min-w-0 max-w-full items-center gap-1">
                        {m.locked && <Lock aria-label="Set by the owner" className="size-3.5 text-fg-dim" />}
                        <InboxSegments
                          label={m.name} value={m.pick} groups={m.groupCount} withAll disabled={m.locked}
                          onPick={(g) => onModelGroupChange(m.accountId, g)}
                        />
                      </span>
                    )}
              </li>
            ))}
          </ul>
        )}
      </div>
      {onOpenSettings && (
        <div className="shrink-0">
          <MenuDivider />
          <button type="button" onClick={() => { close(); onOpenSettings(); }} className={MENU_ITEM}>
            Split Inbox settings
          </button>
        </div>
      )}
    </section>
  );
}

function GearMenu({
  markingAll, hasUnread, onMarkAllRead,
  keepDrawerOpen, onKeepDrawerOpenChange, blurMode, onBlurModeChange,
  compactMedia, onCompactMediaChange, onSelectChats, onPreloadSelectChats, onPinLists,
}: GearSettings & { onPinLists?: () => void }) {
  const { open, setOpen, ref, triggerProps, menuProps } = useFanListMenu<HTMLDivElement>();
  return (
    <div ref={ref} className="md:relative">
      <button
        type="button"
        {...triggerProps}
        onPointerEnter={onPreloadSelectChats}
        onFocus={onPreloadSelectChats}
        onPointerDown={onPreloadSelectChats}
        className={cn(G.gear, O.gear, "grid place-items-center border-border text-fg-dim hover:text-fg hover:bg-bg-elev-1")}
        title="Inbox settings"
        aria-label="Inbox settings"
      >
        <Settings className={G.gearIcon} />
      </button>
      {open && (
        <section {...menuProps} aria-label="Inbox settings" className={cn(MENU, O.gearMenuPlace)}>
          <button
            type="button"
            onClick={() => { setOpen(false); onMarkAllRead(); }}
            disabled={markingAll || !hasUnread}
            className={cn(MENU_ITEM, "disabled:opacity-50")}
          >
            <span className="w-4 text-center">✓</span>
            <span>{markingAll ? "Marking…" : "Mark all as read"}</span>
          </button>
          <button
            type="button"
            onPointerEnter={onPreloadSelectChats}
            onFocus={onPreloadSelectChats}
            onPointerDown={onPreloadSelectChats}
            onClick={() => { setOpen(false); onSelectChats(); }}
            className={MENU_ITEM}
          >
            <span className="w-4 text-center">☑</span>
            <span>Select chats</span>
          </button>
          {onPinLists && (
            <button type="button" onClick={() => { setOpen(false); onPinLists(); }} className={MENU_ITEM}>
              <span className="w-4 text-center">✎</span>
              <span>{PIN_LISTS}</span>
            </button>
          )}
          <MenuDivider />
          <label className={SETTINGS_ROW}>
            <input
              type="checkbox"
              checked={keepDrawerOpen}
              onChange={(e) => onKeepDrawerOpenChange(e.target.checked)}
              className="shrink-0"
            />
            <span>Keep fan info panel open</span>
          </label>
          <MenuDivider />
          <label className={cn(SETTINGS_ROW, "hidden md:flex")}>
            <input
              type="checkbox"
              checked={blurMode === "hover"}
              onChange={(e) => onBlurModeChange(e.target.checked ? "hover" : "off")}
              className="shrink-0"
            />
            <span>Blur images till hover</span>
          </label>
          <label className={SETTINGS_ROW}>
            <input
              type="checkbox"
              checked={blurMode === "constant"}
              onChange={(e) => onBlurModeChange(e.target.checked ? "constant" : "off")}
              className="shrink-0"
            />
            <span>Blur images constant</span>
          </label>
          <MenuDivider />
          <label className={SETTINGS_ROW}>
            <input
              type="checkbox"
              checked={compactMedia}
              onChange={(e) => onCompactMediaChange(e.target.checked)}
              className="shrink-0"
            />
            <span>Compact media previews</span>
          </label>
        </section>
      )}
    </div>
  );
}

function SortControl({ sortMode, onSortModeChange, oldestAllowed }: SortChoice) {
  const { open, setOpen, ref, triggerProps, menuProps } = useFanListMenu<HTMLDivElement>();
  const label = `Sort: ${SORT_ORDERS[sortMode].label}`;
  const extra = sortMode !== NEWEST_FIRST && sortMode !== "oldest";
  const choose = (next: ChatSortMode) => { setOpen(false); onSortModeChange(next); };
  const mark = (key: ChatSortMode) => (
    <span aria-hidden className="w-4 shrink-0 text-center">{sortMode === key ? "✓" : ""}</span>
  );
  return (
    <div ref={ref} className={cn(O.sortWrap, "flex min-w-0 items-center")}>
      <span aria-hidden data-testid="sort-label" className={cn(O.sortLabel, "hidden sm:block min-w-0 truncate text-fg-dim")}>{SORT_ORDERS[sortMode].label}</span>
      <button
        type="button"
        {...triggerProps}
        aria-pressed={extra}
        className={cn(ICON_BUTTON, extra ? ICON_ACTIVE : ICON_IDLE)}
        title={label}
        aria-label={label}
      >
        <ListFilter className={G.gearIcon} />
      </button>
      {open && (
        <section {...menuProps} aria-label="Sort" className={cn(MENU, O.sortMenuPlace)}>
          <div className={cn(MP.menu.head, "uppercase text-fg-dim")}>Sort by</div>
          <button
            type="button"
            onClick={() => choose(NEWEST_FIRST)}
            aria-pressed={sortMode === NEWEST_FIRST}
            className={MENU_ITEM}
          >
            {mark(NEWEST_FIRST)}
            <span>{SORT_ORDERS[NEWEST_FIRST].label}</span>
          </button>
          {oldestAllowed && (
            <button
              type="button"
              onClick={() => choose("oldest")}
              aria-pressed={sortMode === "oldest"}
              className={MENU_ITEM}
            >
              {mark("oldest")}
              <span>{SORT_ORDERS.oldest.label}</span>
            </button>
          )}
          {EXTRA_SORT_ORDERS.map((opt) => (
            <ExtraMenuRow
              key={opt.key}
              name="Extra sort orders"
              detail={opt.old}
              pressed={sortMode === opt.key}
              onClick={() => choose(opt.key)}
            >
              {mark(opt.key)}
              <span className="flex flex-col">
                <span>{opt.label}</span>
                {opt.sub && " "}
                {opt.sub && <span className={MENU_SUB_LINE}>{opt.sub}</span>}
              </span>
            </ExtraMenuRow>
          ))}
        </section>
      )}
    </div>
  );
}

function UnreadChipWithAge({
  active, pending, onActiveChange, count, sources, deadCreators,
}: {
  active: ActiveChip | null;
  pending: ActiveChip | null;
  onActiveChange: (next: ActiveChip) => void;
  count: number;
  sources: readonly string[];
  deadCreators: ReadonlySet<string>;
}) {
  const age = useUnreadBadgeAge(sources, deadCreators);
  return <BuiltinChip filter="unread" active={active} pending={pending} onActiveChange={onActiveChange} count={count} age={age}>Unread</BuiltinChip>;
}

function BuiltinChip({
  filter, active, pending, onActiveChange, count, activeCount, title, amber, age, children,
}: {
  filter: BuiltinFilter;
  active: ActiveChip | null;
  pending: ActiveChip | null;
  onActiveChange: (next: ActiveChip) => void;
  count?: number;
  activeCount?: number;
  title?: string;
  amber?: boolean;
  age?: ChipAge | null;
  children: React.ReactNode;
}) {
  const isActive = active?.kind === "builtin" && active.key === filter;
  return (
    <FilterChip
      active={isActive}
      pending={!isActive && pending?.kind === "builtin" && pending.key === filter}
      onClick={() => onActiveChange({ kind: "builtin", key: filter })}
      count={count ?? (isActive ? activeCount : null)}
      title={title}
      amber={amber}
      age={age}
    >{children}</FilterChip>
  );
}

type ChipAge = { text: string; title: string };

function FilterChip({
  active, pending = false, onClick, children, title, count, amber, age,
}: {
  active: boolean;
  pending?: boolean;
  onClick: () => void;
  children: React.ReactNode;
  title?: string;
  count?: number | null;
  amber?: boolean;
  age?: ChipAge | null;
}) {
  const showCount = count != null && count > 0;
  return (
    <button
      type="button"
      data-track="filter-chip"
      onClick={onClick}
      title={age?.title ?? title}
      aria-pressed={active}
      aria-busy={pending || undefined}
      data-pending={pending || undefined}
      className={cn(
        G.chip, O.chip,
        "relative shrink-0 inline-flex items-center whitespace-nowrap transition-colors",
        active ? "bg-accent text-white" : "bg-[var(--inf-chip,var(--color-bg-elev-2))] text-fg hover:bg-[var(--inf-chip-hover,var(--color-border-light))]",
        pending && "ring-1 ring-inset ring-accent/60",
      )}
    >
      {children}
      {showCount && " "}
      {showCount && (
        <span className={cn(G.chipBadge, O.chipBadge, "absolute grid place-items-center", amber ? "bg-warn text-bg" : "bg-err text-white")}>
          {count}
        </span>
      )}
      {age && " "}
      {age && (
        <span className={cn(O.chipAge, active ? "text-white/80" : "text-fg-dim")}>
          {age.text}
        </span>
      )}
    </button>
  );
}
