"use client";

import {
  Fragment, memo, useEffect, useEffectEvent, useMemo, useReducer, useRef, useState, type Dispatch, type MouseEvent, type ReactNode,
} from "react";
import { Image as ImageIcon, Info, LayoutGrid, List, Search, Video, Workflow, type LucideIcon } from "lucide-react";

import { MediaStrip } from "@/components/settings/MediaStrip";
import { EntryList, ScriptCard, ShowMore, StepBadge, StepConnector } from "@/components/growth/ScriptsParts";
import { EmptyState } from "@/components/ui/EmptyState";
import { IfButton, IfNativeSelect } from "@/components/ui/ifControls";
import { IfModal } from "@/components/ui/ifModal";
import { usePricePlatform } from "@/hooks/usePricePlatform";
import { useRenderCap } from "@/hooks/useRenderCap";
import { useStableHandler } from "@/hooks/useStableHandler";
import { useAppliedSettings, useScriptsSequencesOnly } from "@/lib/appliedSettings";
import { SCRIPT_SOURCE } from "@/lib/chatSlots";
import { isImeComposing } from "@/lib/ime";
import type { FanSentScript, SavedReplySequenceMeta, VaultMedia } from "@/lib/relay";
import { cn } from "@/lib/utils";
import {
  cardName, INITIAL, NO_FAN_SENT, OVERLAY_INIT, overlayReducer, paneView, scriptsPopoverReducer, sentBadge, sequencesOnly, sourceVisible,
  type Action, type FanSentView, type SentBadge, type PaneRow, type PopoverEntries, type PopoverItem, type PopoverState, type PopoverTab, type SlashTab,
} from "./scriptsPopoverState";
import { ScriptHoverPreview, ScriptMediaLightbox } from "./ScriptsPopoverPreview";
import type { PickedTemplate } from "./TemplatePicker";

export const SCRIPT_CARD_STEP = 24;
const TABS = [["tag", "Tag", List], ["sequence", "Sequence", Workflow]] as const;
const SEQ_TABS = TABS.filter(([key]) => key === "sequence");
const SLASH_TABS: ReadonlyArray<readonly [SlashTab, string]> = [["all", "All"], ["script", "Script"], ["sequence", "Sequence"]];
const SEARCH = "Search script names and text";
const SCRIPTS_PAGE = "/growth/scripts";
const HOVER_CLOSE_MS = 120;
const keepFocus = (e: MouseEvent) => e.preventDefault();

function TabStrip<K extends string>({ label, tabs, selected, onSelect, keepFocus: hold = false }: {
  label: string;
  tabs: ReadonlyArray<readonly [K, string, LucideIcon?]>;
  selected: K;
  onSelect: (key: K) => void;
  keepFocus?: boolean;
}) {
  return (
    <div role="tablist" aria-label={label} className="h-14 flex items-stretch gap-6">
      {tabs.map(([key, name, Icon]) => (
        <button
          key={key}
          type="button"
          role="tab"
          data-track="script-tab"
          aria-selected={selected === key}
          onMouseDown={hold ? keepFocus : undefined}
          onClick={() => onSelect(key)}
          className={cn("flex items-center gap-2 text-sm font-bold border-b-2", selected === key
            ? "text-[var(--inf-accent-text,var(--color-accent))] border-accent" : "text-fg border-transparent")}
        >
          {Icon && <Icon size={20} aria-hidden />}
          {name}
        </button>
      ))}
    </div>
  );
}

function MediaSummary({ media }: { media: PickedTemplate["media"] }) {
  const photos = media.filter((m) => m.type === "photo").length;
  const videos = media.filter((m) => m.type === "video").length;
  const count = (n: number, noun: string, Icon: typeof ImageIcon) => n > 0 && (
    <span aria-label={`${n} ${noun}${n === 1 ? "" : "s"}`} className="inline-flex items-center gap-1 text-fg-dim">
      <Icon size={12} aria-hidden />{n}
    </span>
  );
  return <>{count(photos, "photo", ImageIcon)}{count(videos, "video", Video)}</>;
}

function CardChips({ t, sent, bought }: { t: PickedTemplate; sent: SentBadge | null; bought: number }) {
  const boughtText = bought > 0 && !(sent?.tone === "ok" && bought === t.media.length) ? `Bought ${bought}/${t.media.length}` : null;
  if (!sent && !boughtText && !t.isWelcome && !t.gifId && t.previews.length === 0 && t.taggedUsers.length === 0) return null;
  return (
    <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-dim">
      {sent && (
        <span data-fan-sent={sent.tone} title={sent.title}
          className={cn("px-1.5 py-0.5 rounded", sent.tone === "ok" ? "bg-ok/15 text-ok" : "bg-bg-elev-1 text-fg-dim")}>
          {sent.text}
        </span>
      )}
      {boughtText && (
        <span data-fan-bought title={`This fan already bought ${bought} of the ${t.media.length} media in this script`}
          className="px-1.5 py-0.5 rounded bg-ok/15 text-ok">
          {boughtText}
        </span>
      )}
      {t.isWelcome && (
        <span className="px-1.5 py-0.5 rounded bg-accent/15 text-[var(--inf-accent-text,var(--color-accent))]">👋 welcome</span>
      )}
      {t.gifId && <span title="Includes a GIF">🎬 gif</span>}
      {t.previews.length > 0 && <span title="Free previews on apply">👁 {t.previews.length} free</span>}
      {t.taggedUsers.length > 0 && (
        <span title="@-tags applied on pick" className="text-[var(--inf-accent-text,var(--color-accent))]">
          @{t.taggedUsers.length} tagged
        </span>
      )}
    </div>
  );
}

const ScriptCardRow = memo(function ScriptCardRow({
  row, prevSequence, nextSequence, accountId, expanded, fanSent, bought, now, onItemClick, onItemDoubleClick, onHoverStart, onHoverEnd, onOpenMedia,
}: {
  row: PaneRow;
  prevSequence: string | null | undefined;
  nextSequence: string | null | undefined;
  accountId: string | null;
  expanded: boolean;
  fanSent: FanSentScript | undefined;
  bought: number;
  now: number;
  onItemClick?: (t: PickedTemplate) => void;
  onItemDoubleClick?: (t: PickedTemplate, timeStamp?: number) => void;
  onHoverStart?: (row: PaneRow, el: HTMLElement) => void;
  onHoverEnd?: (relatedTarget: EventTarget | null) => void;
  onOpenMedia?: (media: readonly VaultMedia[], index: number) => void;
}) {
  const { pick: t, reply: r, label, sequence } = row;
  const platform = usePricePlatform(accountId);
  const name = label == null ? undefined : cardName(t);
  const body = (
    <ScriptCard
      lead={label == null
        ? <span className="text-sm font-medium break-words line-clamp-3">{t.title}</span>
        : <StepBadge label={label} />}
      connector={label != null && nextSequence === sequence && <StepConnector />}
      raw={t.displayText}
      media={t.media.length > 0 && (
        onOpenMedia ? (
          <div
            onClick={(e) => {
              const tile = (e.target as Element | null)?.closest("[data-media-id]");
              if (!tile) return;
              e.stopPropagation();
              const id = Number(tile.getAttribute("data-media-id"));
              const idx = t.media.findIndex((m) => m.id === id);
              if (idx >= 0) onOpenMedia(t.media, idx);
            }}
            onDoubleClick={(e) => {
              if ((e.target as Element | null)?.closest("[data-media-id]")) e.stopPropagation();
            }}
            className="[&_[data-media-id]]:cursor-zoom-in"
          >
            <MediaStrip media={t.media} accountId={accountId} mirror="stored" />
          </div>
        ) : (
          <MediaStrip media={t.media} accountId={accountId} mirror="stored" />
        )
      )}
      price={t.price}
      platform={platform}
      notes={r?.notes}
      clampText
      showMedia={expanded}
      mediaSummary={<MediaSummary media={t.media} />}
      chips={<CardChips t={t} sent={fanSent ? sentBadge(fanSent, now, platform) : null} bought={bought} />}
    />
  );
  return (
    <Fragment>
      {sequence != null && sequence !== prevSequence && (
        <li className="px-4 pt-3 flex items-center gap-2 text-sm font-bold">
          <Workflow size={16} aria-hidden className="shrink-0" />
          <h3 className="min-w-0 truncate">{sequence}</h3>
        </li>
      )}
      <li className={label == null ? "border-b border-border/40" : "relative mx-4 my-3 rounded-lg border border-border"}>
        {onItemClick ? (
          <button
            type="button"
            title={name}
            aria-label={name}
            onClick={() => onItemClick(t)}
            onDoubleClick={(e) => onItemDoubleClick?.(t, e.timeStamp)}
            onMouseEnter={onHoverStart ? (e) => onHoverStart(row, e.currentTarget) : undefined}
            onMouseLeave={onHoverEnd ? (e) => onHoverEnd(e.relatedTarget) : undefined}
            onFocus={onHoverStart ? (e) => onHoverStart(row, e.currentTarget) : undefined}
            onBlur={onHoverEnd ? (e) => onHoverEnd(e.relatedTarget) : undefined}
            data-track="script-card"
            className={cn("w-full flex text-left hover:bg-bg-elev-1 transition-colors", label != null && "rounded-lg")}
          >
            {body}
          </button>
        ) : (
          <div title={name} className="flex">{body}</div>
        )}
      </li>
    </Fragment>
  );
});

const Cards = memo(function Cards({
  rows, accountId, expanded, sent = NO_FAN_SENT, now = 0, onItemClick, onItemDoubleClick, onHoverStart, onHoverEnd, onOpenMedia,
}: {
  rows: readonly PaneRow[];
  accountId: string | null;
  expanded: boolean;
  sent?: FanSentView;
  now?: number;
  onItemClick?: (t: PickedTemplate) => void;
  onItemDoubleClick?: (t: PickedTemplate, timeStamp?: number) => void;
  onHoverStart?: (row: PaneRow, el: HTMLElement) => void;
  onHoverEnd?: (relatedTarget: EventTarget | null) => void;
  onOpenMedia?: (media: readonly VaultMedia[], index: number) => void;
}) {
  return (
    <ul aria-label="Script cards">
      {rows.map((row, i) => (
        <ScriptCardRow
          key={row.reply ? `${row.sequence ?? ""}:${row.reply.id}` : `${row.pick.source}:${i}`}
          row={row}
          prevSequence={rows[i - 1]?.sequence}
          nextSequence={i < rows.length - 1 ? rows[i + 1].sequence : undefined}
          accountId={accountId}
          expanded={expanded}
          fanSent={row.reply ? sent.byId.get(row.reply.id) : undefined}
          bought={row.pick.media.filter((m) => sent.boughtMedia.has(String(m.id))).length}
          now={now}
          onItemClick={onItemClick}
          onItemDoubleClick={onItemDoubleClick}
          onHoverStart={onHoverStart}
          onHoverEnd={onHoverEnd}
          onOpenMedia={onOpenMedia}
        />
      ))}
    </ul>
  );
});

function Pane({ rows, cap, hasMore, more, sentinel, loading, error, children }: {
  rows: readonly PaneRow[];
  cap: number;
  hasMore: boolean;
  more: () => void;
  sentinel: (el: HTMLDivElement | null) => void;
  loading: boolean;
  error: Error | null;
  children: (shown: readonly PaneRow[]) => ReactNode;
}) {
  const shown = useMemo(() => (rows.length > cap ? rows.slice(0, cap) : rows), [rows, cap]);
  return (
    <div className="flex-1 min-h-0 overflow-y-auto [contain:layout_paint_style]">
      {error && <div className="px-4 py-2 text-xs text-err">{error.message || "failed"}</div>}
      {rows.length === 0 && (loading
        ? <div className="px-4 py-4 text-xs text-fg-dim text-center">Loading…</div>
        : <EmptyState size="sm" text="No data" />)}
      {rows.length > 0 && children(shown)}
      {hasMore && <div ref={sentinel}><ShowMore left={rows.length - cap} onClick={more} /></div>}
    </div>
  );
}

function EntryPicker({ phone, tab, entries, entry, expanded, onSelect, beside, accountId }: {
  accountId: string | null;
  phone: boolean;
  tab: PopoverTab;
  entries: PopoverEntries;
  entry: string | null;
  expanded: boolean;
  onSelect: (id: string) => void;
  beside?: ReactNode;
}) {
  if (!phone) {
    return (
      <div className="shrink-0 w-[248px] overflow-y-auto p-2 border-r border-border">
        <EntryList kind={tab} items={entries[tab]} selected={entry} onSelect={onSelect} statsRow={expanded} accountId={accountId} />
      </div>
    );
  }
  return (
    <div className="shrink-0 px-4 py-2 flex items-center gap-3 border-b border-border">
      <IfNativeSelect
        aria-label={tab === "tag" ? "Pick tag" : "Pick sequence"}
        value={entry ?? ""}
        onChange={(e) => onSelect(e.target.value)}
        className="flex-1 min-w-0 text-base"
      >
        {entry == null && <option value="" disabled>Pick a sequence</option>}
        {entries[tab].map((i) => (
          <option key={i.id} value={i.id}>{expanded ? `${i.name} · ${i.count}` : i.name}</option>
        ))}
      </IfNativeSelect>
      {beside}
    </div>
  );
}

export function ScriptsPopover({
  state, dispatch, entries, entry, rows, phone, accountId, pinnedScriptId, slash, canSend, loading, error, sent,
  onItemClick, onItemDoubleClick, onPick, onPaneChange, onManage,
}: {
  state: PopoverState;
  dispatch: Dispatch<Action>;
  entries: PopoverEntries;
  entry: string | null;
  rows: readonly PaneRow[];
  phone: boolean;
  accountId: string | null;
  pinnedScriptId: string | null;
  slash: string | null;
  canSend: boolean;
  loading: boolean;
  error: Error | null;
  sent: FanSentView;
  onItemClick: (t: PickedTemplate) => void;
  onItemDoubleClick: (t: PickedTemplate, timeStamp?: number) => void;
  onPick: (t: PickedTemplate) => void;
  onPaneChange: () => void;
  onManage: () => void;
}) {
  const slashMode = slash !== null;
  const seqOnly = useScriptsSequencesOnly(accountId);
  const { cap, hasMore, more, sentinel } = useRenderCap(
    rows.length, slashMode ? `/${state.slashTab}|${slash}` : `${state.tab}|${entry}|${state.q}`,
    SCRIPT_CARD_STEP,
  );
  const paneChanged = useEffectEvent(onPaneChange);
  useEffect(() => paneChanged(), [rows]);
  const [searching, setSearching] = useState(false);
  const [now] = useState(() => Date.now());
  const [overlay, overlayDispatch] = useReducer(overlayReducer, OVERLAY_INIT);
  const previewRef = useRef<HTMLDivElement>(null);
  const hideTimerRef = useRef<ReturnType<typeof setTimeout>>(undefined);
  const clearHideTimer = () => clearTimeout(hideTimerRef.current);
  const scheduleHide = useStableHandler((relatedTarget: EventTarget | null) => {
    if (relatedTarget instanceof Node && previewRef.current?.contains(relatedTarget)) return;
    clearHideTimer();
    hideTimerRef.current = setTimeout(() => overlayDispatch({ type: "hideHover" }), HOVER_CLOSE_MS);
  });
  const onHoverStart = useStableHandler((row: PaneRow, el: HTMLElement) => {
    if (phone) return;
    clearHideTimer();
    const r = el.getBoundingClientRect();
    overlayDispatch({ type: "hover", row, anchor: { top: r.top, left: r.left, right: r.right, bottom: r.bottom } });
  });
  const onOpenMedia = useStableHandler((media: readonly VaultMedia[], index: number) => {
    clearHideTimer();
    overlayDispatch({ type: "openLightbox", media, index });
  });
  const handleItemClick = useStableHandler((t: PickedTemplate) => {
    clearHideTimer();
    overlayDispatch({ type: "hideHover" });
    onItemClick(t);
  });
  const handleItemDoubleClick = useStableHandler((t: PickedTemplate, timeStamp?: number) => {
    clearHideTimer();
    overlayDispatch({ type: "hideHover" });
    onItemDoubleClick(t, timeStamp);
  });
  useEffect(() => {
    clearHideTimer();
    overlayDispatch({ type: "hideHover" });
  }, [rows, phone]);
  useEffect(() => () => clearHideTimer(), []);
  const showSearch = slashMode || phone || state.tab === "tag" || searching || state.q !== "";
  const rootRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (slashMode) return;
    const t = setTimeout(() => ((phone ? null : searchRef.current) ?? rootRef.current)?.focus({ preventScroll: true }), 30);
    return () => clearTimeout(t);
  }, [phone, slashMode]);
  const header = !slashMode && state.tab === "sequence" && SCRIPT_SOURCE && pinnedScriptId && entry === pinnedScriptId
    ? `${pinnedScriptId} · ${SCRIPT_SOURCE.label}` : null;

  const expandedSwitch = (
    <button
      type="button"
      role="switch"
      aria-checked={state.expanded}
      onMouseDown={keepFocus}
      onClick={() => dispatch({ type: "expanded" })}
      className="shrink-0 flex items-center gap-2 text-xs text-fg-dim"
    >
      Expanded view
      <span aria-hidden className={cn("relative inline-block w-7 h-4 rounded-full transition-colors", state.expanded ? "bg-accent" : "bg-border")}>
        <span className={cn("absolute top-0.5 w-3 h-3 rounded-full bg-white transition-all", state.expanded ? "left-3.5" : "left-0.5")} />
      </span>
    </button>
  );

  return (
    <div
      ref={rootRef}
      tabIndex={-1}
      className="flex-1 min-h-0 flex flex-col outline-none"
    >
      <div className="shrink-0 min-h-14 px-4 flex flex-wrap md:flex-nowrap items-center gap-x-4 border-b border-border">
        {slashMode
          ? <TabStrip label="Search in" tabs={SLASH_TABS} selected={state.slashTab} keepFocus
            onSelect={(tab) => dispatch({ type: "slashTab", tab })} />
          : <TabStrip label="Scripts" tabs={seqOnly ? SEQ_TABS : TABS} selected={state.tab} keepFocus
            onSelect={(tab) => dispatch({ type: "tab", tab })} />}
        <div className="order-last md:order-none basis-full md:basis-auto flex-1 min-w-0 pb-2 md:pb-0 flex justify-end">
          {showSearch ? (
            <input
              ref={searchRef}
              type="text"
              autoFocus={searching}
              aria-label={SEARCH}
              placeholder={SEARCH}
              value={slash ?? state.q}
              readOnly={slashMode}
              onMouseDown={slashMode ? keepFocus : undefined}
              onChange={(e) => dispatch({ type: "q", q: e.target.value })}
              onKeyDown={(e) => {
                if (!slashMode && e.key === "Enter" && rows.length > 0 && !isImeComposing(e)) {
                  e.preventDefault();
                  onPick(rows[0].pick);
                }
              }}
              className="w-full max-w-[536px] bg-bg border border-border rounded-md px-3 py-1.5 text-base md:text-sm focus:outline-none focus:border-accent"
            />
          ) : (
            <button type="button" aria-label={SEARCH} onClick={() => setSearching(true)}
              className="text-fg-dim hover:text-fg">
              <Search size={20} aria-hidden />
            </button>
          )}
        </div>
        {(slashMode || !phone) && expandedSwitch}
        {!slashMode && <>
          {!phone && <span aria-hidden className="w-px h-[18px] bg-border" />}
          <button type="button" onClick={onManage}
            className={cn("shrink-0 flex items-center gap-1.5 text-sm text-[var(--inf-accent-text,var(--color-accent))]",
              phone && "ml-auto")}>
            <LayoutGrid size={16} aria-hidden />
            Manage
          </button>
        </>}
      </div>
      <div className={cn("flex-1 min-h-0 flex", phone ? "flex-col" : "flex-row")}>
        {!slashMode && (
          <EntryPicker
            accountId={accountId}
            phone={phone}
            tab={state.tab}
            entries={entries}
            entry={entry}
            expanded={state.expanded}
            onSelect={(id) => dispatch({ type: "select", kind: state.tab, id })}
            beside={expandedSwitch}
          />
        )}
        <div className="flex-1 min-w-0 min-h-0 flex flex-col">
          {header && (
            <div className="shrink-0 px-4 py-1 text-xs text-[var(--inf-accent-text,var(--color-accent))] border-b border-border/40 bg-accent/5">
              {header}
            </div>
          )}
          <Pane rows={rows} cap={cap} hasMore={hasMore} more={more} sentinel={sentinel} loading={loading} error={error}>
            {(shown) => (
              <Cards rows={shown} accountId={accountId} expanded={state.expanded} sent={sent} now={now}
                onItemClick={handleItemClick} onItemDoubleClick={handleItemDoubleClick}
                onHoverStart={phone ? undefined : onHoverStart} onHoverEnd={phone ? undefined : scheduleHide}
                onOpenMedia={onOpenMedia} />
            )}
          </Pane>
          <div className="shrink-0 px-4 py-1.5 border-t border-border text-[10px] text-fg-dim">
            {canSend ? "Click to insert · double-click to send" : "Click to insert"}
          </div>
        </div>
      </div>
      {!phone && overlay.hover && (
        <ScriptHoverPreview
          preview={overlay.hover}
          accountId={accountId}
          fanSent={overlay.hover.row.reply ? sent.byId.get(overlay.hover.row.reply.id) : undefined}
          now={now}
          previewRef={previewRef}
          ownerRef={rootRef}
          onKeepOpen={clearHideTimer}
          onLeave={scheduleHide}
          onOpenMedia={onOpenMedia}
        />
      )}
      {overlay.lightbox && (
        <ScriptMediaLightbox
          media={overlay.lightbox.media}
          index={overlay.lightbox.index}
          accountId={accountId}
          ownerRef={rootRef}
          onIndex={(index) => overlayDispatch({ type: "setLightboxIndex", index })}
          onClose={() => overlayDispatch({ type: "closeLightbox" })}
        />
      )}
    </div>
  );
}

export function ManageScripts({ items, metas, phone, accountId, loading, error, onClose }: {
  items: readonly PopoverItem[];
  metas: ReadonlyMap<string, SavedReplySequenceMeta>;
  phone: boolean;
  accountId: string | null;
  loading: boolean;
  error: Error | null;
  onClose: () => void;
}) {
  const [raw, dispatch] = useReducer(scriptsPopoverReducer, INITIAL);
  const seqOnly = useScriptsSequencesOnly(accountId);
  const state = useMemo(() => sequencesOnly(raw, seqOnly), [raw, seqOnly]);
  const { entries, entry, rows } = useMemo(
    () => paneView(sourceVisible(items, state.q, null, SCRIPT_SOURCE), metas, state),
    [items, metas, state],
  );
  const { cap, hasMore, more, sentinel } = useRenderCap(rows.length, `${state.tab}|${entry}|${state.q}`, SCRIPT_CARD_STEP);
  const applied = useAppliedSettings().data;
  const resolved = applied != null;
  const pages = applied?.permissions?.pages;
  const granted = !pages || pages.includes(SCRIPTS_PAGE);
  return (
    <IfModal
      title={(
        <span className="inline-flex items-center gap-2">
          Manage scripts
          <span title="Browse every Script here; edit them on the Scripts page." className="text-fg-dim">
            <Info size={14} aria-hidden />
          </span>
        </span>
      )}
      width={1100}
      closable={false}
      keyboard
      onClose={onClose}
      footer={<>
        {resolved && granted && accountId && (
          <a
            href={`${SCRIPTS_PAGE}?creator=${encodeURIComponent(accountId)}`}
            target="_blank"
            rel="noopener noreferrer"
            className="mr-auto text-sm text-[var(--inf-accent-text,var(--color-accent))] hover:underline"
          >
            Open Scripts page
          </a>
        )}
        <IfButton onClick={onClose}>Close</IfButton>
      </>}
    >
      <div className="-m-6 flex flex-col h-[min(560px,calc(var(--vvh,100dvh)-180px))]">
        <div className="shrink-0 px-6 flex flex-wrap md:flex-nowrap items-center gap-x-6 border-b border-border">
          <TabStrip label="Scripts" tabs={seqOnly ? SEQ_TABS : TABS} selected={state.tab} onSelect={(tab) => dispatch({ type: "tab", tab })} />
          <input
            type="text"
            aria-label={SEARCH}
            placeholder={SEARCH}
            value={state.q}
            onChange={(e) => dispatch({ type: "q", q: e.target.value })}
            className="basis-full md:basis-auto flex-1 min-w-0 mb-2 md:mb-0 bg-bg border border-border rounded-md px-3 py-1.5 text-base md:text-sm focus:outline-none focus:border-accent"
          />
        </div>
        <div className={cn("flex-1 min-h-0 flex", phone ? "flex-col" : "flex-row")}>
          <EntryPicker
            accountId={accountId}
            phone={phone}
            tab={state.tab}
            entries={entries}
            entry={entry}
            expanded
            onSelect={(id) => dispatch({ type: "select", kind: state.tab, id })}
          />
          <div className="flex-1 min-w-0 min-h-0 flex flex-col">
            <Pane rows={rows} cap={cap} hasMore={hasMore} more={more} sentinel={sentinel} loading={loading} error={error}>
              {(shown) => <Cards rows={shown} accountId={accountId} expanded />}
            </Pane>
          </div>
        </div>
      </div>
    </IfModal>
  );
}
