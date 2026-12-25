"use client";


import {
  useLayoutEffect, useMemo, useRef, useState, type FocusEvent, type MouseEvent, type ReactNode, type RefObject,
} from "react";
import { useDeferredClick } from "@/hooks/useDeferredClick";
import { filterByQuery, needleOf } from "@/lib/scriptSearch";
import {
  ArrowRight, AtSign, ChevronDown, ChevronRight, Coins, FileText, List, ListFilter, MoreHorizontal, Percent, Plus,
  PlusSquare, Search, Send, Share2, ShoppingBag, StickyNote, Workflow, type LucideIcon,
} from "lucide-react";

import { MediaStrip } from "@/components/settings/MediaStrip";
import { OfRichText } from "@/components/chat/OfRichText";
import { Menu, menuKeys, useOutsideClose, type MenuItem } from "@/components/ui/Menu";
import { EmptyState } from "@/components/ui/EmptyState";
import { IfNativeSelect } from "@/components/ui/ifControls";
import {
  chipsOf, visibleEntries, type EntryKind, type SidebarItem, type SortOrder,
} from "@/components/growth/scriptsPageState";
import { fmtConv, fmtRevenue, showsSales, type ScriptStat } from "@/components/growth/scriptStats";
import { usePricePlatform } from "@/hooks/usePricePlatform";
import { useRenderCap } from "@/hooks/useRenderCap";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { priceText, signedText } from "@/lib/platformCurrency";
import type { AccountPlatform } from "@/lib/platformTable";
import type { AccountMeta, SavedReply } from "@/lib/relay";
import { cn } from "@/lib/utils";

export const SELECT_CIRCLE =
  "appearance-none shrink-0 h-4 w-4 rounded-full border border-border cursor-pointer checked:border-accent checked:bg-[radial-gradient(white_0_3px,var(--color-accent)_3.5px)] disabled:cursor-not-allowed disabled:opacity-60";

export const knownCreatorName = (account?: Pick<AccountMeta, "nickname" | "name">) =>
  account?.nickname || account?.name || undefined;

export const creatorName = (account: Pick<AccountMeta, "id" | "nickname" | "name">) =>
  knownCreatorName(account) || account.id;

const MENU_PANEL =
  "absolute z-20 mt-1 rounded-lg bg-[#1f1f1f] p-1 shadow-lg [html[data-theme=light]_&]:bg-white";
const MENU_ITEM =
  "flex h-8 w-full items-center rounded px-3 text-left text-sm text-fg outline-none";
const MENU_HOVER =
  "hover:bg-[#2b2b2b] focus-visible:bg-[#2b2b2b] [html[data-theme=light]_&]:hover:bg-black/5 [html[data-theme=light]_&]:focus-visible:bg-black/5";

function MenuButton({
  role = "menuitem", label, onClick, checked, close, className,
}: {
  role?: "menuitem" | "menuitemradio";
  label: string;
  onClick: () => void;
  checked?: boolean;
  close: () => void;
  className?: string;
}) {
  const radio = role === "menuitemradio";
  return (
    <button
      type="button"
      role={role}
      aria-checked={radio ? !!checked : undefined}
      onClick={() => {
        close();
        onClick();
      }}
      className={cn(
        MENU_ITEM,
        radio && "gap-2",
        className,
        MENU_HOVER,
        checked && "text-accent",
      )}
    >
      {radio && (
        <span aria-hidden className={cn("h-3.5 w-3.5 shrink-0 rounded-full border",
          checked ? "border-accent bg-[radial-gradient(var(--color-accent)_0_3px,transparent_3.5px)]" : "border-border")} />
      )}
      {label}
    </button>
  );
}

export function MoreMenu({
  onAddScript, onAddSequence, onAddTag, onImportExcel, onImportCreators,
}: {
  onAddScript: () => void;
  onAddSequence: () => void;
  onAddTag: () => void;
  onImportExcel: () => void;
  onImportCreators: () => void;
}) {
  const { open, setOpen, ref } = useOutsideClose();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const close = () => {
    setOpen(false);
    triggerRef.current?.focus();
  };
  const item = (label: string, onClick: () => void, inset = false) => (
    <MenuButton key={label} label={label} onClick={onClick} close={close} className={inset ? "pl-6" : undefined} />
  );
  const group = (label: string, children: Array<[string, () => void]>) => (
    <div role="group" aria-label={label}>
      <div className="flex h-8 items-center px-3 text-sm text-fg-dim">{label}</div>
      {children.map(([c, fn]) => item(c, fn, true))}
    </div>
  );
  const divider = <div role="separator" className="my-1 border-t border-border" />;
  return (
    <div ref={ref} className="relative" onKeyDown={(e) => menuKeys(e, close)}>
      <button
        ref={triggerRef}
        type="button"
        aria-label="More"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="grid h-6 w-6 place-items-center rounded-full bg-accent text-white hover:bg-accent-hover"
      >
        <Plus size={14} strokeWidth={2.5} aria-hidden />
      </button>
      {open && (
        <div role="menu" aria-label="More" className={cn(MENU_PANEL, "right-0 w-52")}>
          {item("Add script", onAddScript)}
          {divider}
          {group("Add sequence", [["Create new", onAddSequence]])}
          {item("Add tag", onAddTag)}
          {divider}
          {group("Import", [["From Excel", onImportExcel], ["From other creators", onImportCreators]])}
        </div>
      )}
    </div>
  );
}

export function RowMenu({ name, items }: { name: string; items: MenuItem[] }) {
  const stop = (e: { stopPropagation: () => void }) => e.stopPropagation();
  return (
    <div className="contents" onClick={stop} onKeyDown={stop}>
      <Menu align="right" position="fixed" menuLabel={name}
        panelClassName="rounded-lg border-0 bg-[#1f1f1f] p-1 shadow-lg w-40 [html[data-theme=light]_&]:bg-white"
        itemClassName={cn(MENU_ITEM, "py-0", MENU_HOVER)}
        trigger={(p) => (
          <button type="button" aria-label={name} {...p} className="text-fg-dim hover:text-fg">
            <MoreHorizontal size={16} aria-hidden />
          </button>
        )}
        items={items} />
    </div>
  );
}

export function entryItems(
  onShare: () => void, onRename: () => void, onDelete: () => void, lock: string | null = null,
): MenuItem[] {
  return [
    { label: "Share", onClick: onShare },
    { label: "Rename", onClick: onRename, disabled: lock != null, title: lock ?? undefined },
    { label: "Delete", onClick: onDelete, danger: true, disabled: lock != null, title: lock ?? undefined },
  ];
}

export interface EntryMenu {
  onShare: (item: SidebarItem) => void;
  onRename: (item: SidebarItem) => void;
  onDelete: (item: SidebarItem) => void;
  lockOf: (item: SidebarItem) => string | null;
}

export function EntryList({
  kind, items, selected, onSelect, statsRow, menu, accountId,
}: {
  kind: EntryKind;
  accountId: string | null;
  items: readonly SidebarItem[];
  selected: string | null;
  onSelect: (id: string) => void;
  statsRow: boolean;
  menu?: EntryMenu;
}) {
  const platform = usePricePlatform(accountId);
  return (
    <ul aria-label={kind === "tag" ? "Tag list" : "Sequence list"} className="space-y-0.5">
      {items.map((i) => (
        <li key={i.id}>
          <div
            role="button"
            tabIndex={0}
            aria-current={selected === i.id ? "true" : undefined}
            onClick={() => onSelect(i.id)}
            onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && onSelect(i.id)}
            className={cn(
              "px-2 py-1.5 rounded-md cursor-pointer",
              selected === i.id ? "bg-accent/15 text-accent" : "hover:bg-bg-elev-1",
            )}
          >
            <div className="flex items-center gap-2">
              <span className="flex-1 min-w-0 truncate text-sm font-medium">{i.name}</span>
              {menu && !i.fixed && (
                <RowMenu name={`${i.name} menu`}
                  items={entryItems(() => menu.onShare(i), () => menu.onRename(i), () => menu.onDelete(i), menu.lockOf(i))} />
              )}
            </div>
            {statsRow && (
              <div className="flex flex-wrap items-center gap-x-1.5 text-xs text-fg-dim">
                <span className="inline-flex items-center gap-1">
                  <FileText size={11} aria-hidden className="shrink-0" />
                  {i.count} {i.count === 1 ? "script" : "scripts"}
                </span>
                {i.stats && (
                  <>
                    <span aria-hidden>·</span>
                    <span aria-label={`Script conversion ${fmtConv(i.stats.convPct)}`} className="inline-flex items-center gap-0.5">
                      <Percent size={11} aria-hidden />{fmtConv(i.stats.convPct)}
                    </span>
                    <span aria-hidden>·</span>
                    <span aria-label={`Script revenue ${signedText(platform, fmtRevenue(i.stats.revenueCents, { dollar: true }))}`} className="inline-flex items-center gap-0.5">
                      <Coins size={11} aria-hidden />{signedText(platform, fmtRevenue(i.stats.revenueCents, { dollar: true }))}
                    </span>
                  </>
                )}
              </div>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}

const ORDERS: Array<[SortOrder, string]> = [["asc", "Ascending"], ["desc", "Descending"]];

const focusChoice = (panel: HTMLDivElement | null) =>
  (panel?.querySelector<HTMLElement>("[aria-checked='true']:not([disabled])")
    ?? panel?.querySelector<HTMLElement>("[role^='menuitem']:not([disabled])"))?.focus();

export function SortPopover<B extends string>({
  value, options, onChange, align,
}: {
  value: { by: B; order: SortOrder };
  options: ReadonlyArray<{ by: B; label: string }>;
  onChange: (value: { by: B; order: SortOrder }) => void;
  align: "left" | "right";
}) {
  const { open, setOpen, ref } = useOutsideClose();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const close = () => {
    setOpen(false);
    triggerRef.current?.focus();
  };
  const label = options.find((o) => o.by === value.by)?.label ?? "";
  const radio = (text: string, checked: boolean, onClick: () => void) => (
    <MenuButton key={text} role="menuitemradio" label={text} checked={checked} onClick={onClick} close={close} />
  );
  const onBlur = (e: FocusEvent<HTMLDivElement>) => {
    if (open && e.relatedTarget instanceof Node && !e.currentTarget.contains(e.relatedTarget)) setOpen(false);
  };
  const divider = <div role="separator" className="my-1 border-t border-border" />;
  return (
    <div ref={ref} className="relative shrink-0" onKeyDown={(e) => open && menuKeys(e, close)} onBlur={onBlur}>
      <button
        ref={triggerRef}
        type="button"
        aria-label={`Sort: ${label}`}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="h-8 inline-flex items-center gap-1 text-sm text-fg hover:text-accent"
      >
        {label}
        <ListFilter size={16} aria-hidden />
      </button>
      {open && (
        <div ref={focusChoice} role="menu" aria-label="Sort"
          className={cn(MENU_PANEL, "right-0 w-44", align === "left" && "md:left-0 md:right-auto")}>
          {options.map((o) => radio(o.label, o.by === value.by,
            () => onChange({ by: o.by, order: value.order })))}
          {divider}
          {ORDERS.map(([order, text]) => radio(text, value.order === order, () => onChange({ by: value.by, order })))}
        </div>
      )}
    </div>
  );
}

export function Sidebar({
  kind, items, selected, onSelect, menu, pickerMenu, sort, accountId,
}: {
  kind: EntryKind;
  accountId: string | null;
  items: SidebarItem[];
  selected: string | null;
  onSelect: (id: string) => void;
  menu: EntryMenu;
  pickerMenu?: EntryMenu;
  sort: ReactNode;
}) {
  const [q, setQ] = useState<string | null>(null);
  const needle = needleOf(q ?? "");
  const shown = useMemo(
    () => {
      if (!needle) return items;
      const matching = new Set(filterByQuery(items, needle, (i) => ({ names: [needleOf(i.name)] })));
      return items.filter((i) => i.fixed || matching.has(i));
    },
    [items, needle],
  );
  const { cap, more, sentinel } = useRenderCap(shown.length, `${kind}|${needle}`);
  const visible = visibleEntries(shown, cap, selected);
  const picked = items.find((i) => i.id === selected);
  const noun = kind === "tag" ? "tag" : "sequence";
  return (
    <aside
      aria-label={kind === "tag" ? "Tags" : "Sequences"}
      className="w-full md:w-[248px] shrink-0 px-3 md:px-4 py-2 border-b md:border-b-0 md:border-r border-border md:flex md:flex-col md:min-h-0"
    >
      <div className="mb-0 md:mb-2 flex items-center gap-2">
        <div className="md:hidden flex-1 min-w-0 flex items-center gap-2">
          <IfNativeSelect
            aria-label={`Pick ${noun}`}
            value={selected ?? ""}
            onChange={(e) => onSelect(e.target.value)}
            className="flex-1 min-w-0 text-base"
          >
            {selected == null && <option value="" disabled>{kind === "tag" ? "Pick a tag" : "Pick a sequence"}</option>}
            {items.map((i) => (
              <option key={i.id} value={i.id}>{i.name} · {i.count}</option>
            ))}
          </IfNativeSelect>
          {pickerMenu && picked && !picked.fixed && (
            <RowMenu name={`${picked.name} actions`} items={entryItems(() => pickerMenu.onShare(picked),
              () => pickerMenu.onRename(picked), () => pickerMenu.onDelete(picked), pickerMenu.lockOf(picked))} />
          )}
        </div>
        {sort}
        {q == null ? (
          <button type="button" aria-label={`Search ${noun}s`} onClick={() => setQ("")}
            className="hidden md:block ml-auto text-fg-dim hover:text-fg">
            <Search size={16} aria-hidden />
          </button>
        ) : (
          <input
            type="search"
            autoFocus
            aria-label={`Search ${noun}s`}
            placeholder="Search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onBlur={() => !q && setQ(null)}
            onKeyDown={(e) => e.key === "Escape" && setQ(null)}
            className="hidden md:block flex-1 min-w-0 rounded-md border border-border bg-transparent px-2 py-1 text-sm"
          />
        )}
      </div>
      {shown.length === 0 && <div className="hidden md:block"><EmptyState size="sm" text="No data" /></div>}
      <div className="hidden md:block md:flex-1 md:min-h-0 overflow-y-auto">
        <EntryList kind={kind} items={visible.rows} selected={selected} onSelect={onSelect} statsRow menu={menu} accountId={accountId} />
        {visible.left > 0 && (
          <div ref={sentinel}>
            <ShowMore left={visible.left} onClick={more} />
          </div>
        )}
      </div>
    </aside>
  );
}

export function ShowMore({ left, onClick }: { left: number; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} className="w-full py-2 text-xs text-fg-dim hover:text-fg">
      Show more ({left})
    </button>
  );
}

export function SequenceEmpty({ onCreate }: { onCreate: () => void }) {
  const card = (label: string, Icon: LucideIcon, onClick: () => void) => (
    <button
      type="button"
      onClick={onClick}
      className="w-full sm:w-[276px] h-40 sm:h-[234px] flex flex-col items-center justify-center gap-3 rounded-lg bg-bg text-sm text-fg hover:bg-bg-elev-2"
    >
      <Icon size={48} strokeWidth={1.5} aria-hidden className="text-fg-dim" />
      {label}
      <ArrowRight size={20} aria-hidden data-arrow className="text-accent" />
    </button>
  );
  return (
    <div className="flex-1 pt-12 sm:pt-[98px] pb-12 px-4 text-center bg-bg-elev-1">
      <h2 className="text-2xl sm:text-[32px] font-medium">Try out our new sequence feature</h2>
      <p className="mt-6 px-4 text-sm font-medium leading-[150%] text-fg-dim">
        Use sequences to arrange scripts into storylines and conversations to engage fans.
      </p>
      <div className="mt-12 flex flex-wrap justify-center gap-6 sm:gap-[60px]">
        {card("Create new sequence", PlusSquare, onCreate)}
      </div>
    </div>
  );
}

function ScriptChips({
  r, onOpen,
}: {
  r: SavedReply;
  onOpen: (kind: EntryKind, name: string) => void;
}) {
  const { sequence, tags, rest } = chipsOf(r);
  const [all, setAll] = useState(false);
  if (!sequence && tags.length === 0) return <span className="text-fg-dim">—</span>;
  const chip = (kind: EntryKind, name: string) => {
    const Icon = kind === "tag" ? List : Workflow;
    return (
      <button
        key={`${kind}:${name}`}
        type="button"
        title={kind === "tag" ? `Tag: ${name}` : `Sequence: ${name}`}
        onClick={() => onOpen(kind, name)}
        className="max-w-full inline-flex items-center gap-1 rounded bg-bg-elev-1 px-1.5 py-0.5 text-xs hover:text-accent"
      >
        <Icon size={12} aria-hidden className="shrink-0" />
        <span className="truncate">{name}</span>
        {kind === "sequence" && <ChevronRight size={12} aria-hidden className="shrink-0" />}
      </button>
    );
  };
  return (
    <div className="flex flex-wrap gap-1">
      {sequence && chip("sequence", sequence)}
      {(all ? [...tags, ...rest] : tags).map((t) => chip("tag", t))}
      {!all && rest.length > 0 && (
        <button
          type="button"
          onClick={() => setAll(true)}
          title={rest.join(", ")}
          className="rounded bg-bg-elev-1 px-1.5 py-0.5 text-xs text-fg-dim hover:text-fg"
        >
          +{rest.length}
        </button>
      )}
    </div>
  );
}

export function StatsBox({ stats }: { stats: ScriptStat }) {
  return (
    <div role="group" aria-label="Stats"
      className="inline-flex items-center gap-3 rounded border border-border px-2.5 py-1 text-xs text-fg-dim">
      <span aria-label={`Script sends ${stats.sends}`} title="Chat sends of this script" className="inline-flex flex-col items-center gap-0.5 leading-tight">
        <Send size={13} aria-hidden className="text-warn" />
        <span>{stats.sends}</span>
      </span>
      {showsSales(stats) && (
        <>
          <span aria-label={`Buys ${stats.buys}`} className="inline-flex flex-col items-center gap-0.5 leading-tight">
            <ShoppingBag size={13} aria-hidden className="text-warn" />
            <span>{stats.buys}</span>
          </span>
          <span aria-label={`Script revenue ${fmtRevenue(stats.revenueCents, { dollar: false })}`} className="inline-flex flex-col items-center gap-0.5 leading-tight">
            <Coins size={13} aria-hidden className="text-warn" />
            <span>{fmtRevenue(stats.revenueCents, { dollar: false })}</span>
          </span>
        </>
      )}
    </div>
  );
}

export function StepBadge({ label }: { label: string }) {
  return (
    <span
      aria-label={`Step ${label}`}
      className="min-w-8 h-8 px-1 rounded-full bg-accent text-white text-xs font-semibold inline-flex items-center justify-center"
    >
      {label}
    </span>
  );
}

export function StepConnector() {
  return <span aria-hidden data-connector className="absolute top-full ml-4 h-[calc(0.75rem+1px)] w-px bg-accent/50" />;
}

export function ScriptCard({
  lead, leadWidth = "sm:w-[118px]", raw, media, price, platform, notes, connector, clampText, showMedia, mediaSummary, chips, stats, onToggleClamp,
}: {
  lead: ReactNode;
  leadWidth?: string;
  raw: string;
  media: ReactNode;
  price: number;
  platform: AccountPlatform;
  notes?: string | null;
  connector?: ReactNode;
  clampText: boolean;
  showMedia: boolean;
  mediaSummary?: ReactNode;
  chips?: ReactNode;
  stats?: ReactNode;
  onToggleClamp?: () => void;
}) {
  const textRef = useRef<HTMLDivElement>(null);
  const overflows = useOverflowsLines(textRef, 2, raw, Boolean(onToggleClamp));
  return (
    <div className="flex-1 min-w-0 flex flex-wrap sm:flex-nowrap items-start">
      <div className={cn("shrink-0 self-stretch px-4 py-2 sm:border-r border-border", leadWidth)}>
        {connector}
        {lead}
      </div>
      <div className="flex-1 min-w-[200px] px-4 py-2">
        <div ref={textRef}>
          <OfRichText as="p" raw={raw} className={cn("text-sm whitespace-pre-wrap break-words", clampText && "line-clamp-2")} />
        </div>
        <div className="mt-1 flex items-end gap-3">
          <div className="flex-1 min-w-0 flex flex-wrap items-center gap-3 text-xs">
            {showMedia ? media : mediaSummary}
            {price > 0 && <span aria-label="Price" className="text-warn">{priceText(platform, Math.round(price * 100))}</span>}
          </div>
          {stats && <div className="shrink-0">{stats}</div>}
        </div>
        {notes && (
          <div aria-label="Internal notes" title={notes} className="mt-1 flex items-center gap-1 text-xs text-fg-dim">
            <StickyNote size={12} aria-hidden className="shrink-0" />
            <span className="truncate">{notes}</span>
          </div>
        )}
        {chips}
        {overflows && onToggleClamp && (
          <div className="flex justify-center">
            <button
              type="button"
              aria-label={clampText ? "Expand script" : "Collapse script"}
              aria-expanded={!clampText}
              onClick={onToggleClamp}
              className="text-fg-dim hover:text-fg transition-opacity md:opacity-0 md:group-hover:opacity-100 md:group-focus-within:opacity-100"
            >
              <ChevronDown size={12} aria-hidden className={cn("transition-transform", !clampText && "rotate-180")} />
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

const onControl = (e: MouseEvent<HTMLElement>) =>
  e.target instanceof Element && e.target.closest("button, a, input, select, textarea, label, [role='menu']") != null;

export function ScriptRow({
  r, stats, stepLabel, last, accountId, expanded, checked, onToggle, onEdit, onShare, onDelete, remove, onOpenChip, busy,
  lock,
}: {
  r: SavedReply;
  stats: ScriptStat;
  stepLabel?: string;
  last?: boolean;
  accountId: string | null;
  expanded: boolean;
  checked: boolean;
  onToggle: () => void;
  onEdit: () => void;
  onShare: () => void;
  onDelete: () => void;
  remove?: { label: string; onClick: () => void };
  onOpenChip?: (kind: EntryKind, name: string) => void;
  busy: boolean;
  lock: string | null;
}) {
  const media = r.media ?? [];
  const tagged = r.tagged_users?.length ?? 0;
  const platform = usePricePlatform(accountId);
  const [open, setOpen] = useState(expanded);
  const { defer: deferClick, cancel: cancelClick } = useDeferredClick();
  const inSequence = stepLabel != null;
  const write = { disabled: busy || lock != null, title: lock ?? undefined };
  return (
    <li
      onClick={(e) => {
        if (e.detail > 1 || onControl(e) || window.getSelection()?.toString()) return;
        deferClick(onToggle);
      }}
      onDoubleClick={(e) => {
        cancelClick();
        if (!write.disabled && !onControl(e)) onEdit();
      }}
      className={cn(
        "group flex items-stretch min-h-10",
        inSequence
          ? "relative mx-4 my-3 rounded-lg border border-border"
          : "border-b border-border",
        checked && "bg-accent/5",
        write.disabled && "opacity-60",
      )}
    >
      <div className="shrink-0 flex items-center pl-4">
        <input
          type="checkbox"
          aria-label={`Select ${r.title || "script"}`}
          checked={checked}
          onChange={onToggle}
          className={SELECT_CIRCLE}
        />
      </div>
      <div className="flex-1 min-w-0 flex flex-col sm:flex-row sm:items-start py-2">
        <ScriptCard
          leadWidth={inSequence ? "sm:w-[72px]" : "sm:w-[118px]"}
          lead={
            <div className="space-y-1.5">
              {inSequence && <StepBadge label={stepLabel} />}
              <div className="text-sm font-medium break-words line-clamp-3">{r.title}</div>
            </div>
          }
          raw={r.text}
          media={media.length > 0 && (
            <MediaStrip media={media} accountId={accountId} mirror="stored" />
          )}
          price={r.price}
          platform={platform}
          notes={r.notes}
          connector={inSequence && !last && <StepConnector />}
          clampText={!open}
          showMedia
          stats={<StatsBox stats={stats} />}
          onToggleClamp={() => setOpen((o) => !o)}
          chips={(tagged > 0 || r.conditional) && (
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-dim">
              {tagged > 0 && (
                <span aria-label={`Tagged Creators: ${tagged}`} title={EXTRA_LABEL} className="inline-flex items-center gap-1">
                  <AtSign size={12} aria-hidden />{tagged} tagged
                </span>
              )}
              {r.conditional && (
                <span aria-label="Condition" title={EXTRA_LABEL} className="min-w-0 break-words">If: {r.conditional}</span>
              )}
            </div>
          )}
        />
        {onOpenChip && (
          <div aria-label="Tags" className="sm:w-[172px] shrink-0 px-4 py-2 text-sm">
            <ScriptChips r={r} onOpen={onOpenChip} />
          </div>
        )}
      </div>
      <div className="max-w-[108px] shrink-0 flex items-center gap-6 pl-4 pr-2 py-2 border-l border-border text-fg-dim">
        <button type="button" aria-label="Share script" onClick={onShare} className="text-accent hover:opacity-80">
          <Share2 size={16} aria-hidden />
        </button>
        <RowMenu name="Script actions" items={[
          { label: "Edit", onClick: onEdit, ...write },
          ...(remove ? [{ label: remove.label, onClick: remove.onClick, ...write }] : []),
          { label: "Delete script", onClick: onDelete, danger: true, ...write },
        ]} />
      </div>
    </li>
  );
}

function useOverflowsLines(wrap: RefObject<HTMLElement | null>, lines: number, text: string, enabled = true): boolean {
  const [over, setOver] = useState(false);
  useLayoutEffect(() => {
    if (!enabled) return;
    const el = wrap.current?.firstElementChild as HTMLElement | null;
    if (!el) return;
    const measure = () => {
      const lh = parseFloat(getComputedStyle(el).lineHeight);
      setOver(lh > 0 && el.scrollHeight > lines * lh + 1);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [wrap, lines, text, enabled]);
  return enabled ? over : false;
}
