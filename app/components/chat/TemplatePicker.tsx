"use client";


import { useEffect, useEffectEvent, useLayoutEffect, useMemo, useReducer, useRef, useState, type MutableRefObject, type RefObject } from "react";
import { useDeferredClick } from "@/hooks/useDeferredClick";
import { useStableHandler } from "@/hooks/useStableHandler";
import { createPortal } from "react-dom";
import { MessageCircle } from "lucide-react";

import { useRenderCap } from "@/hooks/useRenderCap";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import {
  NO_SEQUENCE_METAS, useFanSentScripts, useSavedReplies, useSavedReplySequences, useScriptStats,
} from "@/hooks/useSavedReplies";
import { useTemplates } from "@/hooks/useTemplates";
import { SCRIPT_SOURCE } from "@/lib/chatSlots";
import { enqueueIdleChunks } from "@/lib/idlePreload";
import { isImeComposing } from "@/lib/ime";
import { useLazyModule } from "@/lib/lazyModule";
import { anchorPanel, type PopoverCoords } from "@/lib/anchorPanel";
import type { FanId } from "@/lib/fanId";
import { cn } from "@/lib/utils";
import { nowMs } from "@/lib/perfLog";
import { scriptsOpenPainted, startScriptsOpen, worstRead, type RidRead } from "@/lib/sendPerf";
import { afterPaint } from "@/hooks/useVisibleWait";
import type { OFMessageTemplate, SavedReply, VaultMedia } from "@/lib/relay";
import { useInflowwPalette } from "./InflowwPalette";
import { PILL, PILL_ICON, PILL_LABEL } from "./ComposerToolbar";
import { fmtPrice } from "@/lib/format";
import { ofPlainText } from "@/lib/ofRichText";
import { OfRichText } from "./OfRichText";
import { fromLocal, type PickedTemplate } from "./pickedTemplate";
import { scriptsPopoverMod } from "./scriptsPopoverChunk";
import { entriesWithStats } from "@/components/growth/scriptStats";
import {
  fanSentView, INITIAL, markSentSequences, paneView, rankByQuery, runningSequence, scriptsPopoverReducer, slashSheet,
  sourceVisible, warmScopeReducer, type PopoverItem,
} from "./scriptsPopoverState";

export type { PickedTemplate };

const localItemCache = new WeakMap<SavedReply, PopoverItem>();
function localItem(r: SavedReply): PopoverItem {
  let item = localItemCache.get(r);
  if (!item) {
    item = { pick: fromLocal(r), reply: r };
    localItemCache.set(r, item);
  }
  return item;
}

function fromOF(t: OFMessageTemplate): PickedTemplate {
  return {
    source: "of",
    text: ofPlainText(t.displayText || t.text),
    displayText: t.displayText || t.text,
    mediaCount: t.mediaCount ?? (t.media?.length ?? 0),
    price: t.price ?? 0,
    lockedText: !!t.lockedText,
    isWelcome: t.template === "reply_on_subscribe",
    media: (t.media ?? []).map((m) => ({
      id: m.id,
      type: (m.type as VaultMedia["type"]) || "photo",
      files: m.files ?? null,
    })),
    previews: [],
    taggedUsers: [],
  };
}

const SHEET_COORDS: PopoverCoords = { maxHeight: 0 };

export interface TemplatePickerAnchor {
  rootRef: RefObject<HTMLDivElement | null>;
  buttonRef: RefObject<HTMLButtonElement | null>;
  pillClicks: number;
  rectRef?: RefObject<DOMRect | null>;
  toggleRef?: MutableRefObject<((rect?: DOMRect | null) => void) | null>;
}

export interface TemplatePickerProps {
  accountId: string | null;
  onPick: (t: PickedTemplate, clickedAt?: number) => void;
  onPickSend?: (t: PickedTemplate, clickedAt?: number, inputTs?: number) => void;
  hideImageTemplates?: boolean;
  messagesPro?: boolean;
  slashQuery?: string | null;
  onSlashClose?: () => void;
  activeScriptId?: string | null;
  pinnedScriptId?: string | null;
  fanId?: FanId | null;
  externalAnchor?: TemplatePickerAnchor;
}

function templateHasNoImageMedia(t: PickedTemplate): boolean {
  if (!t.media || t.media.length === 0) return true;
  return !t.media.some((m) => {
    const tp = (m.type || "").toLowerCase();
    return tp !== "gif";
  });
}

const PHONE = "(max-width: 767.98px)";

const COMPOSER = "[data-composer-area]";

function composerInput(host: HTMLElement | null, target: EventTarget | null): boolean {
  return target instanceof Element && !!host?.closest(COMPOSER)?.contains(target)
    && !!target.closest("textarea, [contenteditable='true']");
}

function layerAbove(panel: HTMLElement | null, host: HTMLElement | null, target: EventTarget | null): boolean {
  const own = (el: Element) => !!panel?.contains(el) || (!!host && el.contains(host));
  const inDialog = target instanceof Element ? target.closest("[role='dialog'], [aria-modal='true']") : null;
  return (!!inDialog && !own(inDialog)) || [...document.querySelectorAll("[aria-modal='true']")].some((m) => !own(m));
}

export function TemplatePicker({
  accountId, onPick, onPickSend, hideImageTemplates, messagesPro, slashQuery = null, onSlashClose,
  activeScriptId = null, pinnedScriptId = null, fanId = null, externalAnchor,
}: TemplatePickerProps) {
  const palette = useInflowwPalette();
  const initialOpen = !!externalAnchor && externalAnchor.pillClicks % 2 === 1 && slashQuery === null;
  const [state, dispatch] = useReducer(scriptsPopoverReducer, initialOpen, (openNow) =>
    openNow ? scriptsPopoverReducer(INITIAL, { type: "open", runningSequence: null, fromHistory: false }) : INITIAL);
  const { surface } = state;
  const pillOpen = surface === "pill";
  const slash = slashQuery !== null;
  const open = pillOpen || slash;
  const live = open || surface === "manage";
  const wide = !!messagesPro;
  const scriptsUi = useLazyModule(scriptsPopoverMod, live && (wide || surface === "manage"));
  useEffect(() => {
    if (!wide) return;
    return enqueueIdleChunks([scriptsPopoverMod], 2);
  }, [wide]);
  const phone = useMediaQuery(PHONE);
  const sheet = phone && wide;
  const search = slash ? slashQuery : state.q;
  const { defer: deferClick, cancel: cancelClick } = useDeferredClick();
  const close = () => {
    cancelClick();
    dispatch({ type: "close" });
    if (slash) onSlashClose?.();
  };
  const openManage = () => {
    cancelClick();
    dispatch({ type: "manage" });
  };
  const closeManage = () => {
    dispatch({ type: "close" });
    buttonRef.current?.focus({ preventScroll: true });
  };
  const [initialOpenOp] = useState(() => (initialOpen && accountId ? startScriptsOpen(accountId) : null));
  const openOpRef = useRef<string | null>(initialOpenOp);
  const readRef = useRef<RidRead | null>(null);
  const pick = useStableHandler((t: PickedTemplate, clickedAt: number = nowMs()) => {
    onPick(t, clickedAt);
    close();
  });
  const onItemClick = useStableHandler((t: PickedTemplate) => {
    const clickedAt = nowMs();
    if (!onPickSend) return pick(t, clickedAt);
    const popover = popRef.current;
    deferClick(() => {
      if (popover && popover === popRef.current) pick(t, clickedAt);
    });
  });
  const onItemDoubleClick = useStableHandler((t: PickedTemplate, inputTs?: number) => {
    if (!onPickSend) return;
    onPickSend(t, nowMs(), inputTs);
    close();
  });
  const stableOpenManage = useStableHandler(openManage);
  const ownRootRef = useRef<HTMLDivElement | null>(null);
  const ownButtonRef = useRef<HTMLButtonElement | null>(null);
  const rootRef = externalAnchor?.rootRef ?? ownRootRef;
  const buttonRef = externalAnchor?.buttonRef ?? ownButtonRef;
  const popRef = useRef<HTMLDivElement | null>(null);
  const searchRef = useRef<HTMLInputElement | null>(null);
  const coordsFor = (preRead?: DOMRect | null, slashNow = slash): PopoverCoords | null => {
    if (typeof window === "undefined") return null;
    if (sheet && !slashNow) return SHEET_COORDS;
    if (sheet && slashNow) {
      const vv = window.visualViewport;
      const view = vv ? { top: vv.offsetTop, height: vv.height } : { top: 0, height: window.innerHeight };
      return slashSheet((rootRef.current ?? buttonRef.current)?.closest(COMPOSER)?.getBoundingClientRect().top ?? view.top + view.height, view);
    }
    const r = preRead ?? buttonRef.current?.getBoundingClientRect();
    if (!r) return null;
    const viewport = { width: window.innerWidth, height: window.innerHeight };
    return wide
      ? anchorPanel(r, { width: Math.min(1100, viewport.width - 16), height: 640 }, viewport, "right")
      : anchorPanel(r, { width: 320, height: 384 }, viewport);
  };
  const coordsFreshRef = useRef(false);
  const [coords, setCoords] = useState<PopoverCoords | null>(() => {
    if (!initialOpen) return null;
    const c = coordsFor(externalAnchor?.rectRef?.current ?? null, false);
    if (c) coordsFreshRef.current = true;
    return c;
  });
  const onRead = (r: RidRead) => { readRef.current = worstRead(readRef.current, r); };
  const curFanKey = accountId && fanId != null ? `${accountId}:${fanId}` : null;
  const [warm, dispatchWarm] = useReducer(warmScopeReducer, {
    accountId: live ? accountId : null,
    fanKey: live ? curFanKey : null,
  });
  if (live && ((accountId && warm.accountId !== accountId) || (curFanKey && warm.fanKey !== curFanKey))) {
    dispatchWarm({ type: "touch", accountId, fanKey: curFanKey });
  }
  const queryAccount = live || (accountId != null && warm.accountId === accountId) ? accountId : null;
  const fanSentAccount = live || (curFanKey != null && warm.fanKey === curFanKey) ? accountId : null;
  const tplQ = useTemplates(queryAccount, onRead);
  const replyQ = useSavedReplies(queryAccount, onRead);
  const metas = useSavedReplySequences(wide ? queryAccount : null).data ?? NO_SEQUENCE_METAS;
  const panel = wide && open;
  const statMap = useScriptStats(accountId, panel && !sheet);
  const fanSentRows = useFanSentScripts(wide ? fanSentAccount : null, fanId);
  const sent = useMemo(() => fanSentView(fanSentRows), [fanSentRows]);
  const refetchReplies = replyQ.refetch;
  // Re-read on every open: a cached list can be a restored snapshot predating a script just saved.
  useEffect(() => {
    if (live && accountId) void refetchReplies({ cancelRefetch: false });
  }, [live, accountId, refetchReplies]);

  useLayoutEffect(() => {
    return cancelClick;
  }, [slash, cancelClick]);
  useEffect(() => {
    if (!open) return;
    if (slash || wide) return;
    const t = setTimeout(() => searchRef.current?.focus({ preventScroll: true }), 30);
    return () => clearTimeout(t);
  }, [open, slash, wide]);


  const onOutsidePress = useEffectEvent((e: PointerEvent) => {
    const t = e.target as Node;
    if (rootRef.current?.contains(t)) return;
    if (popRef.current?.contains(t)) return;
    if (slash && composerInput(rootRef.current, t)) return;
    close();
  });
  useEffect(() => {
    if (!open) return;
    const onPress = (e: PointerEvent) => onOutsidePress(e);
    document.addEventListener("pointerdown", onPress);
    return () => document.removeEventListener("pointerdown", onPress);
  }, [open]);

  useLayoutEffect(() => {
    if (!open) return;
    if (sheet && !slash) {
      coordsFreshRef.current = false;
      setCoords((prev) => (prev === SHEET_COORDS ? prev : SHEET_COORDS));
      return;
    }
    let raf = 0;
    const update = () => {
      raf = 0;
      const next = coordsFor(null, slash);
      if (next) setCoords(next);
    };
    const schedule = () => {
      if (!raf) raf = requestAnimationFrame(update);
    };
    const onScroll = (e: Event) => {
      if (popRef.current && e.target instanceof Node && popRef.current.contains(e.target)) return;
      schedule();
    };
    if (coordsFreshRef.current) {
      coordsFreshRef.current = false;
    } else {
      update();
    }
    window.addEventListener("resize", schedule);
    window.addEventListener("scroll", onScroll, true);
    window.visualViewport?.addEventListener("resize", schedule);
    window.visualViewport?.addEventListener("scroll", schedule);
    const block = sheet && slash ? (rootRef.current ?? buttonRef.current)?.closest(COMPOSER) : null;
    const ro = block && typeof ResizeObserver !== "undefined" ? new ResizeObserver(schedule) : null;
    if (block) ro?.observe(block);
    return () => {
      if (raf) cancelAnimationFrame(raf);
      ro?.disconnect();
      window.removeEventListener("resize", schedule);
      window.removeEventListener("scroll", onScroll, true);
      window.visualViewport?.removeEventListener("resize", schedule);
      window.visualViewport?.removeEventListener("scroll", schedule);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- coordsFor reads live refs and layout flags already listed
  }, [open, wide, sheet, slash]);

  const { allItems, visibleByImageFilter } = useMemo(() => {
    const welcome = (tplQ.data ?? []).find((t) => t.template === "reply_on_subscribe");
    const all: PopoverItem[] = [
      ...(welcome ? [{ pick: fromOF(welcome), reply: null }] : []),
      ...(replyQ.data ?? []).map(localItem),
    ];
    return { allItems: all, visibleByImageFilter: hideImageTemplates ? all.filter((i) => templateHasNoImageMedia(i.pick)) : all };
  }, [tplQ.data, replyQ.data, hideImageTemplates]);
  const hiddenCount = hideImageTemplates ? allItems.length - visibleByImageFilter.length : 0;
  const q = search.trim().toLowerCase();
  const pool = useMemo(
    () => sourceVisible(visibleByImageFilter, q, pinnedScriptId, SCRIPT_SOURCE),
    [visibleByImageFilter, q, pinnedScriptId],
  );
  const items = useMemo(() => (wide ? [] : rankByQuery(pool, q)), [wide, q, pool]);
  const { cap, hasMore, more, sentinel } = useRenderCap(items.length, `${open}|${q}`);
  const lastSent = fanSentRows?.find((row) => row.script_id)?.script_id ?? null;
  const running = useMemo(
    () => runningSequence(sourceVisible(visibleByImageFilter, "", pinnedScriptId, SCRIPT_SOURCE), pinnedScriptId, activeScriptId, lastSent),
    [visibleByImageFilter, pinnedScriptId, activeScriptId, lastSent],
  );
  useLayoutEffect(() => {
    dispatch({ type: "slash", active: slash });
    dispatch({ type: "running", ...running });
  }, [slash, running]);
  const warmWide = wide && (open || queryAccount !== null);
  const { entries, entry, rows } = useMemo(
    () => paneView(warmWide ? pool : [], metas, state, slashQuery),
    [warmWide, pool, metas, state, slashQuery],
  );
  const shownEntries = useMemo(() => {
    const replies = panel && !sheet ? pool.flatMap((i) => (i.reply ? [i.reply] : [])) : [];
    return markSentSequences(entriesWithStats(entries, replies, statMap), sent.sequences);
  }, [panel, sheet, pool, entries, statMap, sent.sequences]);

  // Escape stops at document so it never reaches the window Escape of Find or Fan insights.
  const onSlashKey = useEffectEvent((e: KeyboardEvent) => {
    if (isImeComposing(e)) return;
    const fromAnchor = composerInput(rootRef.current, e.target);
    const inPanel = e.target instanceof Node && !!popRef.current?.contains(e.target);
    if (e.key === "Escape" && (fromAnchor || inPanel) && !layerAbove(popRef.current, rootRef.current, e.target)) {
      e.stopPropagation();
      close();
      return;
    }
    const rowsShown = !wide || !!scriptsUi;
    if (!fromAnchor || e.key !== "Enter" || e.shiftKey || !rowsShown) return;
    const first = wide ? rows[0] : items[0];
    if (first) pick(first.pick);
  });
  const onPopoverKey = useEffectEvent((e: KeyboardEvent) => {
    if (e.key !== "Escape" || isImeComposing(e) || layerAbove(popRef.current, rootRef.current, e.target)) return;
    e.preventDefault();
    e.stopPropagation();
    cancelClick();
    if (state.q) dispatch({ type: "q", q: "" });
    else close();
  });
  useEffect(() => {
    if (!pillOpen || slash || !wide) return;
    const onKey = (e: KeyboardEvent) => onPopoverKey(e);
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [pillOpen, slash, wide]);
  useEffect(() => {
    if (!slash) return;
    const onKey = (e: KeyboardEvent) => onSlashKey(e);
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [slash]);

  const loading = tplQ.isFetching || replyQ.isFetching;
  const err = tplQ.error || replyQ.error;
  const listCount = wide ? rows.length : items.length;
  const listShown = open && !!coords && (!wide || !!scriptsUi) && (!loading || listCount > 0);
  useEffect(() => {
    const id = openOpRef.current;
    if (!id || !listShown || !accountId) return;
    openOpRef.current = null;
    const failed = !!err;
    afterPaint(() => scriptsOpenPainted(id, accountId, listCount, failed, readRef.current));
  }, [listShown, accountId, listCount, err]);

  const togglePill = (preReadRect?: DOMRect | null) => {
    if (open) return close();
    const nextCoords = coordsFor(preReadRect ?? null, false);
    if (nextCoords) {
      coordsFreshRef.current = true;
      setCoords(nextCoords);
    }
    readRef.current = null;
    if (accountId) openOpRef.current = startScriptsOpen(accountId);
    dispatch({ type: "open", runningSequence: running.name, fromHistory: running.fromHistory });
  };
  const onExternalToggle = useEffectEvent(togglePill);
  const stableToggle = useStableHandler(togglePill);
  const extToggleRef = externalAnchor?.toggleRef;
  useLayoutEffect(() => {
    if (!extToggleRef) return;
    extToggleRef.current = stableToggle;
    return () => { extToggleRef.current = null; };
  }, [extToggleRef, stableToggle]);
  const extClicks = externalAnchor?.pillClicks;
  const lastExtClicksRef = useRef(extClicks ?? 0);
  useLayoutEffect(() => {
    if (extClicks == null || extClicks === lastExtClicksRef.current) return;
    lastExtClicksRef.current = extClicks;
    onExternalToggle(externalAnchor?.rectRef?.current ?? null);
  }, [extClicks, externalAnchor?.rectRef]);

  const portals = (<>
      {open && coords && typeof document !== "undefined" && createPortal(
        <div
          ref={popRef}
          role={wide ? "dialog" : undefined}
          aria-label={wide ? "Scripts" : undefined}
          style={sheet ? {
            ...palette,
            position: "fixed",
            left: 0,
            right: 0,
            top: slash ? coords.top : "calc(var(--vvt, 0px) + var(--vvh, 100dvh))",
            transform: "translateY(-100%)",
            maxHeight: slash ? coords.maxHeight : "calc(var(--vvh, 100dvh) * 0.8)",
          } : {
            ...palette,
            position: "fixed",
            top: coords.top,
            bottom: coords.bottom,
            left: coords.left,
            right: coords.right,
            maxHeight: coords.maxHeight,
            ...(wide && { width: "min(1100px, calc(100vw - 16px))", height: coords.maxHeight }),
          }}
          className={cn(!wide && "w-80", "flex flex-col overflow-hidden bg-panel border border-border rounded-lg shadow-xl z-[100]",
            sheet && "border-x-0 border-b-0 rounded-b-none")}
        >
          {wide ? (scriptsUi && (
            <scriptsUi.ScriptsPopover
              state={state}
              dispatch={dispatch}
              entries={shownEntries}
              entry={entry}
              rows={rows}
              phone={sheet}
              accountId={accountId}
              pinnedScriptId={pinnedScriptId}
              slash={slashQuery}
              canSend={!!onPickSend}
              loading={loading}
              error={err}
              sent={sent}
              onItemClick={onItemClick}
              onItemDoubleClick={onItemDoubleClick}
              onPick={pick}
              onPaneChange={cancelClick}
              onManage={stableOpenManage}
            />
          )) : (<>
            <div className="px-3 py-2 border-b border-border space-y-1.5">
              <input
                ref={searchRef}
                type="text"
                value={search}
                readOnly={slash}
                onChange={(e) => dispatch({ type: "q", q: e.target.value })}
                onKeyDown={(e) => {
                  if (e.key === "Escape") {
                    if (search && !slash) {
                      e.preventDefault();
                      dispatch({ type: "q", q: "" });
                    } else {
                      close();
                    }
                  }
                  if (e.key === "Enter" && items.length > 0 && !isImeComposing(e)) {
                    e.preventDefault();
                    pick(items[0].pick);
                  }
                }}
                placeholder="Search templates…"
                className="w-full bg-bg border border-border rounded-md px-2 py-1 text-base md:text-sm focus:outline-none focus:border-accent"
              />
              <div className="text-[10px] text-fg-dim">
                {loading
                  ? "Loading…"
                  : `${items.length} of ${pool.length}`}
                {search && items.length > 0 && " · Enter to pick first"}
                {onPickSend && items.length > 0 && " · double-click to send"}
              </div>
            </div>
            <div className="flex-1 overflow-y-auto">
              {err && (
                <div className="px-3 py-2 text-xs text-err">
                  {(err as Error).message || "failed"}
                </div>
              )}
              {!loading && items.length === 0 && (
                <div className="px-3 py-4 text-xs text-fg-dim text-center">
                  {search
                    ? `No templates match "${search}".`
                    : hiddenCount > 0
                      ? `No text/GIF-only templates. ${hiddenCount} hidden because they contain images.`
                      : "No templates yet. Create one in Settings → Templates."}
                </div>
              )}
              {hiddenCount > 0 && items.length > 0 && !search && (
                <div className="px-3 py-1.5 text-[10px] text-fg-dim border-b border-border/40 bg-bg/40">
                  {hiddenCount} template{hiddenCount === 1 ? "" : "s"} hidden — contain images, not supported here.
                </div>
              )}
              {items.slice(0, cap).map(({ pick: t }, i) => (
                <button
                  key={`${t.source}:${t.title ?? i}:${i}`}
                  type="button"
                  onClick={() => onItemClick(t)}
                  onDoubleClick={(e) => onItemDoubleClick(t, e.timeStamp)}
                  data-track="script-card"
                  className="w-full text-left px-3 py-2 border-b border-border/40 hover:bg-bg-elev-1 transition-colors"
                >
                  <div className="flex items-center flex-wrap md:flex-nowrap gap-x-2 gap-y-0.5 mb-0.5">
                    {t.isWelcome && (
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-accent/15 text-[var(--inf-accent-text,var(--color-accent))]">👋 welcome</span>
                    )}
                    {t.source === "local" && (
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-bg-elev-1 text-fg-dim">local</span>
                    )}
                    {t.title && (
                      <span className="text-[10px] font-medium text-fg">{t.title}</span>
                    )}
                    {t.mediaCount > 0 && (
                      <span className="text-[10px] text-fg-dim">📎 {t.mediaCount}</span>
                    )}
                    {t.gifId && (
                      <span className="text-[10px] text-fg-dim" title="Includes a GIF">
                        🎬<span className="md:hidden"> gif</span>
                      </span>
                    )}
                    {t.scriptId && (
                      <span
                        className="text-[10px] px-1 rounded bg-accent/10 text-[var(--inf-accent-text,var(--color-accent))]"
                        title={`Part of script "${t.scriptId}" · step ${t.scriptStep ?? "?"}`}
                      >
                        ▶ {t.scriptId}{t.scriptStep != null ? `·${t.scriptStep}` : ""}
                      </span>
                    )}
                    {t.price > 0 && (
                      <span className="text-[10px] text-warn">🔒 {fmtPrice(Math.round(t.price * 100))}</span>
                    )}
                    {t.previews.length > 0 && (
                      <span className="text-[10px] text-fg-dim" title="Free previews on apply">
                        👁 {t.previews.length}<span className="md:hidden"> free</span>
                      </span>
                    )}
                    {t.taggedUsers.length > 0 && (
                      <span className="text-[10px] text-[var(--inf-accent-text,var(--color-accent))]" title="@-tags applied on pick">
                        @{t.taggedUsers.length}<span className="md:hidden"> tagged</span>
                      </span>
                    )}
                  </div>
                  <div className="text-sm md:text-xs text-fg line-clamp-2"><OfRichText raw={t.displayText} /></div>
                </button>
              ))}
              {hasMore && (
                <div ref={sentinel}>
                  <button type="button" onClick={more} className="w-full py-2 text-xs text-fg-dim hover:text-fg">
                    Show more ({items.length - cap})
                  </button>
                </div>
              )}
            </div>
          </>)}
        </div>,
        document.body,
      )}
      {surface === "manage" && scriptsUi && typeof document !== "undefined" && createPortal(
        <div style={palette}>
          <scriptsUi.ManageScripts
            items={visibleByImageFilter}
            metas={metas}
            phone={phone}
            accountId={accountId}
            loading={loading}
            error={err}
            onClose={closeManage}
          />
        </div>,
        document.body,
      )}
  </>);

  if (externalAnchor) return portals;

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        onClick={() => togglePill()}
        data-track="scripts"
        disabled={!accountId}
        title="Insert saved template"
        className={messagesPro ? cn(PILL, "bg-[var(--inf-scripts-pill,var(--color-bg-elev-2))] text-[var(--inf-accent-text,var(--color-accent))]") : cn(
          "w-8 h-8 grid place-items-center rounded-md border text-sm",
          open
            ? "bg-accent/15 text-[var(--inf-accent-text,var(--color-accent))] border-accent/40"
            : "bg-transparent text-fg-dim border-border hover:bg-bg-elev-1",
          !accountId && "opacity-40 cursor-not-allowed",
        )}
      >
        {messagesPro ? <><MessageCircle {...PILL_ICON} /><span className={PILL_LABEL}>Scripts</span></> : "⌘"}
      </button>
      {portals}
    </div>
  );
}
