"use client";


import { useCallback, useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState, type ComponentProps, type RefObject } from "react";
import { createPortal } from "react-dom";
import { Captions, Library, Loader2, RefreshCw, SlidersHorizontal, Star, X, Zap } from "lucide-react";

import { IF_FIELD, IfButton, IfNativeSelect, IfSegmented, IfSwitch } from "@/components/ui/ifControls";
import { useModalFocus } from "@/components/ui/ifModal";
import { useVaultFreshFilter } from "@/lib/appliedSettings";
import { cn } from "@/lib/utils";


import { useQueryClient } from "@tanstack/react-query";
import { revalidateVaultLists, revalidateVaultMediaFirstPage, useChatterFolderAccess, useVaultLists, useVaultMedia } from "@/hooks/useVaultMedia";
import { useThumbAutoRefresh } from "@/hooks/useThumbAutoRefresh";
import { SUMMARY_WAIT_MS, useOfRefresh, vaultPickerSource } from "@/hooks/vaultRefresh";
import { useVaultDriftCheck } from "@/hooks/useVaultDriftCheck";
import { VaultSyncToast } from "@/components/vault/VaultSyncToast";
import { useMirrorItems, useOfSearch, useVaultCacheSummary } from "@/hooks/useVaultCacheRead";
import { useFanHistorySyncBlocking, useFanVaultHistory, type FanVaultEntry } from "@/hooks/useFanVaultHistory";
import { useVaultMediaStats } from "@/hooks/useVaultMediaStats";
import { useWallMedia } from "@/hooks/useWallMedia";
import { useVaultUsedMedia } from "@/hooks/useVaultUsedMedia";
import { useBlurMode, blurImageClass } from "@/hooks/useBlurMode";
import { type VaultMedia } from "@/lib/relay";
import { type FanId } from "@/lib/fanId";
import { nowMs, perfLog, perfOpId, perfPainted } from "@/lib/perfLog";
import { readRid, worstRead, type RidRead } from "@/lib/sendPerf";
import { useInflowwPalette } from "./InflowwPalette";
import { onIdle } from "@/lib/idle";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { DURATION_RANGES, inDurationRange, type DurationRange } from "./vaultDurationFilter";
import { buildPicked, pickedInit, pickedReducer } from "./vaultPickerPicked";
import { VAULT_SHEET } from "./vaultPickerSheet";
import { HOVER_DELAY_MS, useHoverPreviewController } from "@/hooks/useHoverPreview";
import { useStableHandler } from "@/hooks/useStableHandler";
import { KEYBOARD_HINT, PhotoHoverPanel, useGridSelection, usePhotoHover } from "./vaultPickerSelection";
import { STATS_SORTS, attachable, hiddenBySeenFilter, isStatsSort, seenFilterState, sortByStats } from "./vaultPickerStats";
import { aiCaptionFor, useCaptionOverlay } from "./vaultAiCaption";
import { TILE_HINT, VaultPickerTile } from "./VaultPickerTile";
import { resolveStatus } from "./vaultTileStatus";
import { firstUsableFolderId, folderChips, folderSelectItems } from "./vaultPickerFolders";
import { bumpAccountCount, initialCapForScroll, loadAccountCounts, loadFanMru, loadFanState, MRU_CAP, nextMru, saveFanMru, saveFanState } from "./vaultPickerPersist";
import { fetchSort, initialFilters, vaultFiltersReducer, type MediaType, type Sort } from "./vaultPickerFilters";
import { mediaReady, revalidateDue, revalidateInit, revalidateReducer } from "./vaultPickerRevalidate";
import {
  capForIndex, capScopeKey, defaultRenderCap, hydratedViewFilters, isScrollPersistableView,
  MAX_SCROLL_RESTORE_PAGES, pickerScopeKey, sameSavedRecord, savedRecordFor, scrollRestoreStep, viewFilterKey,
  type SavedFanRecord,
} from "./vaultPickerViewState";

const TILE_RENDER_STEP = 48;
const EAGER_TILE_CAP = 24;

const vaultDetailsMod = lazyModule(() => import("./VaultMediaDetails"));
const vaultVideoPreviewMod = lazyModule(() => import("./VaultVideoPreview"));
const preloadDetails = () => preloadQuietly(vaultDetailsMod);
const preloadPreview = () => preloadQuietly(vaultVideoPreviewMod);

export { progressiveVideoSrc, gifClipSrc, videoPosterFrames, isDrmVideo, isDrmOnlyVideo } from "@/lib/vaultVideoSrc";
export { evenFrameIndex } from "./vaultTilePreview";
export { aiCaptionFor, VaultAiCaptionOverlay, useCaptionOverlay, type CaptionSurface } from "./vaultAiCaption";

const EMPTY_HISTORY: Record<string, FanVaultEntry> = {};
const EMPTY_VAULT_ITEMS: VaultMedia[] = [];
const NOOP = () => {};

function sameFanIds(a: readonly FanId[], b: readonly FanId[]): boolean {
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

const TYPE_CHIPS: Array<{ value: MediaType; label: string }> = [
  { value: "all",   label: "All"    },
  { value: "photo", label: "Photos" },
  { value: "video", label: "Videos" },
  { value: "gif",   label: "GIFs"   },
  { value: "audio", label: "Audio"  },
];

export interface VaultPickerSheetClassNames {
  panel: string;
  pickerHead: string;
  pickerTitle: string;
  pickerGrid: string;
  pickerTile: string;
}

interface VaultPickerBaseProps {
  open: boolean;
  onClose: () => void;
  accountId: string | null;
  fanId?: FanId | null;
  initialSelectedIds: number[];
  onConfirm: (picked: VaultMedia[]) => void;
  openedAt?: number | null;
}

export type VaultPickerProps = VaultPickerBaseProps & (
  | { messagesPro?: false }
  | { messagesPro: true; sheet: VaultPickerSheetClassNames }
);

function PickerDialog({ rootRef, onEscape, className, ...rest }: ComponentProps<"div"> & {
  rootRef: RefObject<HTMLDivElement | null>; onEscape: () => void;
}) {
  useModalFocus(rootRef, onEscape);
  return <div ref={rootRef} role="dialog" aria-modal="true" tabIndex={-1} className={cn(className, "outline-none")} {...rest} />;
}

export function VaultPicker(props: VaultPickerProps) {
  const { open, onClose, accountId, fanId = null, initialSelectedIds, onConfirm, openedAt = null } = props;
  const rootRef = useRef<HTMLDivElement>(null);
  const sheet = props.messagesPro ? props.sheet : null;
  const messagesPro = sheet !== null;
  const palette = useInflowwPalette();
  const [initialSaved] = useState(() => (open ? loadFanState(accountId, fanId) : null));
  const [filters, dispatch] = useReducer(
    vaultFiltersReducer,
    initialSaved,
    (saved) => (saved ? vaultFiltersReducer(initialFilters, { type: "hydrate", saved }) : initialFilters),
  );
  const { type, listId, sort, hideSeen, lengthRange, queryInput, query } = filters;
  const [filtersOpen, setFiltersOpen] = useState(false);
  const ofSort = fetchSort(sort);
  useEffect(() => {
    if (queryInput.trim() === query) return;
    const t = setTimeout(() => dispatch({ type: "commitQuery", value: queryInput }), 300);
    return () => clearTimeout(t);
  }, [queryInput, query]);
  const [folderMru, setFolderMru] = useState<FanId[]>(() => (open ? loadFanMru(accountId, fanId) : []));
  const [picked, pick] = useReducer(pickedReducer, initialSelectedIds, pickedInit);
  const selectedIds = picked.ids;
  const revalidationRef = useRef(revalidateInit);

  const listsQ = useVaultLists(accountId, open);
  const folderAccessQ = useChatterFolderAccess(accountId, open);
  const restricted = !!folderAccessQ.data?.restricted;
  const folderAccessPending = open && folderAccessQ.isFetching;
  const allowedFolders = useMemo(
    () => folderAccessQ.data?.folders ?? [],
    [folderAccessQ.data],
  );
  const allowedFolderIds = useMemo(
    () => new Set(allowedFolders.map((f) => f.folder_id)),
    [allowedFolders],
  );
  const firstUsable = useMemo<FanId | null>(
    () => firstUsableFolderId(allowedFolders, listsQ.data?.list ?? []),
    [allowedFolders, listsQ.data],
  );
  const folderAllowed = !restricted || (listId != null && allowedFolderIds.has(listId));
  const effectiveListId = restricted ? (folderAllowed ? listId : firstUsable) : listId;
  const folderBlocked = (restricted && effectiveListId == null) || (open && folderAccessQ.isError);
  const mediaGateReady = !folderAccessPending && !folderBlocked;

  const qc = useQueryClient();
  const readRef = useRef<RidRead | null>(null);
  const onRead = (r: RidRead) => { readRef.current = worstRead(readRef.current, r); };
  const cacheSummary = useVaultCacheSummary(open ? accountId : null, onRead);
  const summaryPending = open && vaultPickerSource(cacheSummary) === "pending";
  const [stalledFor, setStalledFor] = useState<string | null>(null);
  useEffect(() => {
    if (!summaryPending) return;
    const t = setTimeout(() => setStalledFor(accountId), SUMMARY_WAIT_MS);
    return () => clearTimeout(t);
  }, [summaryPending, accountId]);
  const pickerSource = open ? vaultPickerSource(cacheSummary, accountId !== null && stalledFor === accountId) : "live";
  const source = pickerSource === "pending" ? "live" : pickerSource;
  const useLocalVault = pickerSource === "mirror";
  const vaultLive = useVaultMedia({
    accountId, type, listId: effectiveListId, sort: ofSort, query,
    enabled: open && pickerSource === "live" && mediaGateReady, onRead,
  });
  const vaultMirror = useMirrorItems({
    accountId, type, query, sort: ofSort, ofFolderId: effectiveListId, enabled: useLocalVault && mediaGateReady, onRead,
  });
  const vaultShown = folderBlocked || folderAccessPending
    ? {
        items: EMPTY_VAULT_ITEMS,
        hasMore: false,
        isLoading: folderAccessPending,
        isFetching: false,
        isFetchingNextPage: false,
        error: folderAccessQ.isError ? folderAccessQ.error : null,
        loadMore: NOOP,
        refetch: NOOP,
      }
    : (useLocalVault
        ? vaultMirror
        : (restricted && vaultLive.isPlaceholderData ? { ...vaultLive, items: EMPTY_VAULT_ITEMS } : vaultLive));
  const vault = pickerSource === "pending" ? { ...vaultShown, isLoading: true } : vaultShown;

  const thumbs = useThumbAutoRefresh(accountId, source, open);

  const ofRefresh = useOfRefresh(open ? accountId : null, thumbs);
  const driftPhase = useVaultDriftCheck({
    accountId,
    enabled: open && useLocalVault && mediaGateReady && !cacheSummary.data?.running,
    activeFolderId: effectiveListId,
  });

  const ofSearch = useOfSearch(accountId, query, useLocalVault);
  const searchingOf = ofSearch.searching;

  const folderItems = useMemo(
    () => (mediaGateReady ? folderSelectItems(restricted, allowedFolders, listsQ.data?.list ?? []) : []),
    [mediaGateReady, restricted, allowedFolders, listsQ.data],
  );

  const cosmeticScope = pickerScopeKey(accountId, fanId);
  const [cosmeticReadyFor, setCosmeticReadyFor] = useState<string | null>(null);
  const cosmeticReady = open && cosmeticReadyFor === cosmeticScope;
  useEffect(() => {
    if (!open || cosmeticReady || vault.isLoading) return;
    setCosmeticReadyFor(cosmeticScope);
  }, [open, vault.isLoading, cosmeticReady, cosmeticScope]);
  const historyQ = useFanVaultHistory(accountId, fanId ?? null, cosmeticReady);
  const { blocking: historySyncing, checking: historyChecking } = useFanHistorySyncBlocking(accountId, fanId ?? null, open);
  const historyMap = historyQ.data?.by_media ?? EMPTY_HISTORY;
  const statsQ = useVaultMediaStats(accountId, open && (cosmeticReady || isStatsSort(sort)));
  const statsMap = statsQ.data?.by_media;
  const wall = useWallMedia(accountId, cosmeticReady);
  const freshFlag = useVaultFreshFilter(accountId);
  const usedQ = useVaultUsedMedia(accountId, open && freshFlag && fanId == null && hideSeen);
  const usedMap = usedQ.data;
  const { filterSwitch, massFresh, filterUnavailable, filterPending, filterActive } = seenFilterState({
    fresh: freshFlag, hasFan: fanId != null, hideSeen,
    usageFailed: usedQ.isError, usageReady: !!usedMap,
    wallFailed: wall.isError, wallReady: cosmeticReady && !wall.isLoading,
  });
  const historyByMedia = historyQ.data?.by_media;
  const hiddenBySeen = useCallback((id: number) => hiddenBySeenFilter(
    id, filterActive, fanId != null,
    resolveStatus(historyByMedia?.[String(id)], wall.set.has(id)), usedMap, wall.set.has(id),
  ), [filterActive, fanId, historyByMedia, usedMap, wall.set]);
  const [blurMode] = useBlurMode();
  const blurCls = blurImageClass(blurMode);
  const [captionOn, setCaptionOn] = useCaptionOverlay("picker");
  const hover = useHoverPreviewController(HOVER_DELAY_MS);
  const [previewMedia, setPreviewMedia] = useState<VaultMedia | null>(null);
  const photoHover = usePhotoHover();
  const { shown: hoverPhoto, start: startPhoto, close: closePhoto } = photoHover;
  const photoActions = useMemo(() => ({ start: startPhoto, close: closePhoto }), [startPhoto, closePhoto]);
  const [details, setDetails] = useState<{ media: VaultMedia; atHistory: boolean } | null>(null);

  const openOpIdRef = useRef<string | null>(null);
  const paintedRef = useRef(false);
  const firstTileElRef = useRef<HTMLButtonElement | null>(null);
  const markFirstTilePainted = () => {
    const el = firstTileElRef.current;
    if (!el || paintedRef.current) return;
    const id = openOpIdRef.current;
    if (!id) return;
    paintedRef.current = true;
    perfPainted(id, "vault.open", { accountId, firstTileId: Number(el.dataset.tileId) });
  };
  const firstTileRef = useStableHandler((el: HTMLButtonElement | null) => {
    firstTileElRef.current = el;
    markFirstTilePainted();
  });

  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const visibleLenRef = useRef(0);
  const initialSavedScroll = initialSaved?.scrollTop ?? 0;
  const wasOpenRef = useRef(false);
  const mountedHydratedRef = useRef(open);
  const hydratedScopeRef = useRef<string | null>(open ? cosmeticScope : null);
  const pendingScrollRef = useRef(initialSavedScroll);
  const restorePagesRef = useRef(0);
  const savedOpenScrollRef = useRef(initialSavedScroll);
  const lastScrollTopRef = useRef(initialSavedScroll);
  const restoringScrollRef = useRef(false);
  const scrollSaveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const filterKey = viewFilterKey(filters);
  const prevFilterKeyRef = useRef(filterKey);
  const prevListIdRef = useRef<FanId | null>(listId);
  const hydratingTargetRef = useRef<{ scope: string; filterKey: string } | null>(null);
  const capKey = capScopeKey(open, accountId, filters);
  const defaultCap = defaultRenderCap(
    savedOpenScrollRef.current,
    filters,
    TILE_RENDER_STEP,
  );
  const [capState, setCapState] = useState({ key: capKey, cap: defaultCap });
  const renderCap = capState.key === capKey ? capState.cap : defaultCap;
  const renderCapRef = useRef(renderCap);
  renderCapRef.current = renderCap;
  const savedStateRef = useRef<SavedFanRecord | null>(
    open ? savedRecordFor(accountId, fanId, initialSaved) : null,
  );
  const persistableView = isScrollPersistableView(filters);
  const persistStateRef = useRef({
    accountId,
    fanId,
    listId,
    sort,
    type,
    persistable: persistableView,
  });
  const persistFanState = useCallback((
    p: { accountId: string | null; fanId: FanId | null; listId: FanId | null; sort: Sort; type: MediaType; persistable?: boolean },
    scrollTop: number,
  ) => {
    const scope = pickerScopeKey(p.accountId, p.fanId);
    const prev = savedStateRef.current;
    if (p.persistable === false) {
      if (prev !== null && prev.scope === scope && prev.listId === p.listId && prev.sort === p.sort && prev.type === p.type) {
        return;
      }
      scrollTop = 0;
    }
    const nextRecord: SavedFanRecord = {
      scope,
      listId: p.listId,
      sort: p.sort,
      type: p.type,
      scrollTop,
    };
    if (sameSavedRecord(prev, nextRecord)) return;
    const saved = saveFanState(p.accountId, p.fanId, {
      listId: p.listId,
      sort: p.sort,
      type: p.type,
      ...(scrollTop > 0 ? { scrollTop } : {}),
    });
    if (saved) savedStateRef.current = nextRecord;
  }, []);
  const flushScrollState = useCallback(() => {
    if (scrollSaveTimerRef.current != null) {
      clearTimeout(scrollSaveTimerRef.current);
      scrollSaveTimerRef.current = null;
    }
    persistFanState(persistStateRef.current, lastScrollTopRef.current);
  }, [persistFanState]);
  const cancelPendingScrollRestore = useCallback(() => {
    pendingScrollRef.current = 0;
    restorePagesRef.current = 0;
  }, []);
  useEffect(() => {
    const scopeChanged = open && wasOpenRef.current && hydratedScopeRef.current !== cosmeticScope;
    const hydrateForScope = () => {
      const saved = loadFanState(accountId, fanId);
      const targetFilters = hydratedViewFilters(saved, filters);
      const targetPersistable = isScrollPersistableView(targetFilters);
      const savedScroll = targetPersistable ? (saved?.scrollTop ?? 0) : 0;
      const targetFilterKey = viewFilterKey(targetFilters);
      savedStateRef.current = savedRecordFor(accountId, fanId, saved);
      hydratedScopeRef.current = cosmeticScope;
      prevFilterKeyRef.current = targetFilterKey;
      prevListIdRef.current = targetFilters.listId;
      hydratingTargetRef.current = filterKey !== targetFilterKey
        ? { scope: cosmeticScope, filterKey: targetFilterKey }
        : null;
      pendingScrollRef.current = savedScroll;
      restorePagesRef.current = 0;
      savedOpenScrollRef.current = savedScroll;
      lastScrollTopRef.current = savedScroll;
      persistStateRef.current = {
        accountId,
        fanId,
        listId: targetFilters.listId,
        sort: targetFilters.sort,
        type: targetFilters.type,
        persistable: targetPersistable,
      };
      dispatch({ type: "hydrate", saved });
      const mru = loadFanMru(accountId, fanId);
      setFolderMru((prev) => (sameFanIds(prev, mru) ? prev : mru));
      if (savedScroll > 0) {
        const nextCapKey = capScopeKey(true, accountId, targetFilters);
        const nextCap = initialCapForScroll(savedScroll, TILE_RENDER_STEP);
        setCapState((prev) => (prev.key === nextCapKey && prev.cap >= nextCap ? prev : { key: nextCapKey, cap: nextCap }));
        if (scrollerRef.current && visibleLenRef.current > 0) {
          restoringScrollRef.current = true;
          scrollerRef.current.scrollTop = savedScroll;
          if (typeof requestAnimationFrame === "function") {
            requestAnimationFrame(() => { restoringScrollRef.current = false; });
          } else {
            restoringScrollRef.current = false;
          }
          if (scrollerRef.current.scrollTop >= savedScroll - 8) {
            pendingScrollRef.current = 0;
          }
        }
      } else if (scrollerRef.current) {
        scrollerRef.current.scrollTop = 0;
      }
    };
    if (open && !wasOpenRef.current) {
      const id = perfOpId("vault.open");
      openOpIdRef.current = id;
      paintedRef.current = false;
      readRef.current = null;
      perfLog(id, "vault.open", "requested", { accountId, fanId }, openedAt ?? nowMs());
      pick({ type: "reset", ids: initialSelectedIds });
      revalidationRef.current = revalidateReducer(revalidationRef.current, { type: "open" });
      if (mountedHydratedRef.current && hydratedScopeRef.current === cosmeticScope) {
        mountedHydratedRef.current = false;
      } else {
        mountedHydratedRef.current = false;
        hydrateForScope();
      }
      markFirstTilePainted();
    } else if (scopeChanged) {
      flushScrollState();
      hydrateForScope();
    } else if (!open && wasOpenRef.current) {
      flushScrollState();
      openOpIdRef.current = null;
      hydratingTargetRef.current = null;
      revalidationRef.current = revalidateInit;
      setCapState((prev) => (prev.cap === TILE_RENDER_STEP ? prev : { key: "", cap: TILE_RENDER_STEP }));
    }
    wasOpenRef.current = open;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, cosmeticScope]);

  const deliveredRef = useRef<string | null>(null);
  useEffect(() => {
    if (!open) {
      openOpIdRef.current = null;
      return;
    }
    const id = openOpIdRef.current;
    if (!id || deliveredRef.current === id || vault.isLoading) return;
    deliveredRef.current = id;
    perfLog(id, "vault.open", "delivered", {
      accountId,
      itemCount: vault.items.length,
      hadError: !!vault.error,
      ...readRid("vault.open", readRef.current),
    });
  }, [open, vault.isLoading, vault.items.length, vault.error, accountId]);

  useEffect(() => {
    if (!open || !restricted) return;
    if (listId != null && allowedFolderIds.has(listId)) return;
    if (firstUsable != null) dispatch({ type: "setListId", value: firstUsable });
  }, [open, restricted, listId, allowedFolderIds, firstUsable]);

  const listsPainted = listsQ.data !== undefined && !listsQ.isFetching;
  const mediaPainted = mediaReady({
    source,
    sourceSettled: cacheSummary.data !== undefined || cacheSummary.isError,
    folderSettled: !folderAccessQ.isFetching && !folderAccessQ.isError && (!restricted || (effectiveListId != null && allowedFolderIds.has(effectiveListId))),
    painted: !vaultLive.isLoading && !vaultLive.isFetching && !vaultLive.isPlaceholderData && !vaultLive.error,
  });
  useEffect(() => {
    const waiting = hydratingTargetRef.current !== null
      && hydratingTargetRef.current.scope === cosmeticScope
      && hydratingTargetRef.current.filterKey !== filterKey;
    if (!open || !accountId || waiting || hydratedScopeRef.current !== cosmeticScope) return;
    for (const target of revalidateDue(revalidationRef.current, { lists: listsPainted, media: mediaPainted })) {
      revalidationRef.current = revalidateReducer(revalidationRef.current, { type: "sent", target });
      const read = target === "lists"
        ? revalidateVaultLists(qc, accountId)
        : revalidateVaultMediaFirstPage(qc, { accountId, type, listId: effectiveListId, sort: ofSort, query });
      read.catch(() => {});
    }
  }, [open, accountId, cosmeticScope, filterKey, listsPainted, mediaPainted, qc, type, effectiveListId, sort, ofSort, query]);

  useEffect(() => {
    if (!open || hydratedScopeRef.current !== cosmeticScope) return;
    if (hydratingTargetRef.current !== null && hydratingTargetRef.current.scope === cosmeticScope) {
      if (hydratingTargetRef.current.filterKey !== filterKey) return;
      hydratingTargetRef.current = null;
    }
    if (prevFilterKeyRef.current !== filterKey) {
      prevFilterKeyRef.current = filterKey;
      savedOpenScrollRef.current = 0;
      pendingScrollRef.current = 0;
      restorePagesRef.current = 0;
      lastScrollTopRef.current = 0;
      if (scrollSaveTimerRef.current != null) {
        clearTimeout(scrollSaveTimerRef.current);
        scrollSaveTimerRef.current = null;
      }
      if (scrollerRef.current) scrollerRef.current.scrollTop = 0;
    }
    persistStateRef.current = {
      accountId,
      fanId,
      listId,
      sort,
      type,
      persistable: persistableView,
    };
    persistFanState(persistStateRef.current, lastScrollTopRef.current);
  }, [open, cosmeticScope, filterKey, listId, sort, type, persistableView, accountId, fanId, persistFanState]);

  useEffect(() => {
    const waiting = hydratingTargetRef.current !== null
      && hydratingTargetRef.current.scope === cosmeticScope
      && hydratingTargetRef.current.filterKey !== filterKey;
    if (!open || hydratedScopeRef.current !== cosmeticScope || waiting) return;
    if (prevListIdRef.current === listId) return;
    prevListIdRef.current = listId;
    if (listId == null) return;
    bumpAccountCount(accountId, listId);
    setFolderMru((prev) => {
      const next = nextMru(prev, listId);
      if (sameFanIds(prev, next)) return prev;
      saveFanMru(accountId, fanId, next);
      return next;
    });
  }, [open, cosmeticScope, filterKey, listId, accountId, fanId]);

  const accountCounts = useMemo(
    () => (open ? loadAccountCounts(accountId) : {}),
    [open, accountId],
  );

  const onEscape = () => {
    if (hoverPhoto) {
      closePhoto();
      return;
    }
    if (previewMedia) {
      setPreviewMedia(null);
      return;
    }
    if (details) {
      setDetails(null);
      return;
    }
    onClose();
  };

  const loadMoreRef = useRef(vault.loadMore);
  loadMoreRef.current = vault.loadMore;
  const hasMoreRef = useRef(vault.hasMore);
  hasMoreRef.current = vault.hasMore;
  const fetchingNextRef = useRef(vault.isFetchingNextPage);
  fetchingNextRef.current = vault.isFetchingNextPage;
  const hasErrorRef = useRef(!!vault.error);
  hasErrorRef.current = !!vault.error;
  const bumpRenderCap = useCallback(() => {
    setCapState((prev) => {
      const base = prev.key === capKey ? prev.cap : defaultCap;
      const next = Math.min(visibleLenRef.current, base + TILE_RENDER_STEP);
      return prev.key === capKey && prev.cap === next ? prev : { key: capKey, cap: next };
    });
  }, [capKey, defaultCap]);
  const ensureRenderIndex = useCallback((index: number) => {
    setCapState((prev) => {
      const base = prev.key === capKey ? prev.cap : defaultCap;
      const next = Math.max(base, capForIndex(index, TILE_RENDER_STEP, visibleLenRef.current));
      return prev.key === capKey && prev.cap === next ? prev : { key: capKey, cap: next };
    });
  }, [capKey, defaultCap]);
  const onGridScroll = useCallback(() => {
    if (restoringScrollRef.current) {
      restoringScrollRef.current = false;
      return;
    }
    closePhoto();
    const s = scrollerRef.current;
    if (!s) return;
    const top = Math.max(0, Math.floor(s.scrollTop));
    if (pendingScrollRef.current === 0 && persistStateRef.current.persistable) {
      lastScrollTopRef.current = top;
      if (scrollSaveTimerRef.current != null) clearTimeout(scrollSaveTimerRef.current);
      scrollSaveTimerRef.current = setTimeout(() => {
        scrollSaveTimerRef.current = null;
        persistFanState(persistStateRef.current, lastScrollTopRef.current);
      }, 200);
    }
    if (s.scrollHeight - s.scrollTop - s.clientHeight >= 480) return;
    if (renderCapRef.current < visibleLenRef.current) {
      bumpRenderCap();
    } else if (vault.hasMore && !vault.isFetchingNextPage && !vault.error) {
      loadMoreRef.current();
    }
  }, [closePhoto, bumpRenderCap, vault.hasMore, vault.isFetchingNextPage, vault.error, persistFanState]);
  useEffect(() => () => {
    if (wasOpenRef.current) flushScrollState();
  }, [flushScrollState]);

  const addMany = (ms: VaultMedia[]) => pick({ type: "addMany", media: ms });
  const toggle = (m: VaultMedia) => pick({ type: "toggle", media: m });

  const confirmWith = useCallback(
    (extra?: VaultMedia) => {
      if (filterPending || historySyncing) return;
      const media = buildPicked(picked, vault.items, extra).filter((m) => attachable(m.id, massFresh, hiddenBySeen));
      if (!media.length) return;
      onConfirm(media);
      onClose();
    },
    [vault.items, picked, filterPending, historySyncing, massFresh, hiddenBySeen, onConfirm, onClose],
  );
  const confirm = useCallback(() => confirmWith(), [confirmWith]);

  const attachableCount = massFresh ? [...selectedIds].filter((id) => attachable(id, massFresh, hiddenBySeen)).length : selectedIds.size;
  // Order is server-side (OF honors sort=asc|desc); a client reverse would put new pages at the top under infinite scroll.
  const visibleItems = useMemo(() => {
    // OF repeats items across adjacent pages; keep the first occurrence.
    const seen = new Set<number>();
    const out: VaultMedia[] = [];
    for (const m of vault.items) {
      if (seen.has(m.id)) continue;
      seen.add(m.id);
      if (!inDurationRange(m, lengthRange)) continue;
      if (hiddenBySeen(m.id)) continue;
      out.push(m);
    }
    return isStatsSort(sort) && statsMap ? sortByStats(out, statsMap, sort) : out;
  }, [vault.items, lengthRange, hiddenBySeen, sort, statsMap]);
  visibleLenRef.current = visibleItems.length;
  const renderedItems = visibleItems.length > renderCap ? visibleItems.slice(0, renderCap) : visibleItems;
  const capCaughtUp = renderCap >= visibleItems.length;
  useEffect(() => {
    if (!open) return;
    const el = sentinelRef.current;
    if (!el) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (!entries.some((e) => e.isIntersecting)) return;
        if (renderCapRef.current < visibleLenRef.current) return;
        if (vault.hasMore && !vault.isFetchingNextPage && !vault.error) {
          loadMoreRef.current();
        }
      },
      { root: null, rootMargin: "800px" },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [open, vault.hasMore, vault.isFetchingNextPage, vault.error, capCaughtUp]);
  useLayoutEffect(() => {
    if (!open || pendingScrollRef.current <= 0 || renderedItems.length === 0) return;
    const s = scrollerRef.current;
    if (!s) return;
    const target = pendingScrollRef.current;
    restoringScrollRef.current = true;
    s.scrollTop = target;
    let rafId: number | null = null;
    if (typeof requestAnimationFrame === "function") {
      rafId = requestAnimationFrame(() => { restoringScrollRef.current = false; });
    } else {
      restoringScrollRef.current = false;
    }
    const decision = scrollRestoreStep({
      target,
      currentScrollTop: s.scrollTop,
      renderedLen: renderedItems.length,
      visibleLen: visibleItems.length,
      hasMore: vault.hasMore && !vault.error,
      isFetching: vault.isFetching,
      isFetchingNextPage: vault.isFetchingNextPage,
      pagesLoaded: restorePagesRef.current,
      maxPages: useLocalVault ? MAX_SCROLL_RESTORE_PAGES : 0,
    });
    if (decision === "done") {
      pendingScrollRef.current = 0;
      restorePagesRef.current = 0;
    } else if (decision === "expandCap") {
      bumpRenderCap();
    } else if (decision === "loadMore") {
      restorePagesRef.current += 1;
      loadMoreRef.current();
    }
    return () => {
      if (rafId != null && typeof cancelAnimationFrame === "function") cancelAnimationFrame(rafId);
      restoringScrollRef.current = false;
    };
  }, [open, renderedItems.length, visibleItems.length, vault.hasMore, vault.isFetching, vault.isFetchingNextPage, vault.error, useLocalVault, bumpRenderCap]);
  const fillIfShort = useCallback(() => {
    const s = scrollerRef.current;
    if (!s || s.clientHeight <= 0 || s.scrollHeight > s.clientHeight + 40) return;
    if (renderCapRef.current < visibleLenRef.current) {
      bumpRenderCap();
    } else if (hasMoreRef.current && !fetchingNextRef.current && !hasErrorRef.current) {
      loadMoreRef.current();
    }
  }, [bumpRenderCap]);
  useEffect(() => {
    if (!open || (renderCap >= visibleItems.length && (!vault.hasMore || vault.isFetchingNextPage || !!vault.error))) return;
    return onIdle(fillIfShort, 800);
  }, [open, renderCap, visibleItems.length, vault.hasMore, vault.isFetchingNextPage, vault.error, fillIfShort]);
  useEffect(() => {
    if (!open || typeof ResizeObserver === "undefined") return;
    const s = scrollerRef.current;
    if (!s) return;
    let lastH: number | null = null;
    const ro = new ResizeObserver((entries) => {
      const h = entries[0]?.contentRect.height ?? null;
      if (lastH === null) {
        lastH = h;
        return;
      }
      if (h !== lastH) {
        lastH = h;
        fillIfShort();
      }
    });
    ro.observe(s);
    return () => ro.disconnect();
  }, [open, fillIfShort]);
  useEffect(() => {
    const hoveredId = hover.hoveredId();
    if (!open || (hoveredId != null && !visibleItems.some((m) => m.id === hoveredId))) hover.stop();
  }, [open, visibleItems, hover]);
  const grid = useGridSelection({
    items: visibleItems,
    renderedCount: renderedItems.length,
    onEnsureIndex: ensureRenderIndex,
    toggle,
    addMany,
    attach: (focused) => (selectedIds.size > 0 ? confirm() : focused && confirmWith(focused)),
  });
  const onTileClick = useStableHandler(grid.onTileClick);
  const onAttach = useStableHandler(confirmWith);
  const { tile: thumbTile, refreshed: thumbRefreshed } = thumbs;
  const tileThumbs = useMemo(() => ({ tile: thumbTile, refreshed: thumbRefreshed }), [thumbTile, thumbRefreshed]);

  const quickChips = useMemo(
    () => folderChips(folderItems, folderMru, accountCounts, MRU_CAP),
    [folderItems, folderMru, accountCounts],
  );

  const detailsUi = useLazyModule(vaultDetailsMod, Boolean(details));
  const previewUi = useLazyModule(vaultVideoPreviewMod, Boolean(previewMedia));

  if (!open) return null;
  if (typeof document === "undefined") return null;

  // Portal to body: ancestor containing blocks / modal grid cells squash a fixed picker.
  return createPortal(
    <PickerDialog
      rootRef={rootRef}
      onEscape={onEscape}
      aria-label="Vault picker"
      className={cn("fixed inset-0 z-[60] flex items-stretch", messagesPro && VAULT_SHEET.backdrop)}
      style={palette}
      // React bubbles portal events to the parent composer, whose onClick closes it.
      onClick={(e) => e.stopPropagation()}
      onMouseDown={(e) => e.stopPropagation()}
    >
      <button
        type="button"
        data-track="vault-close"
        onClick={() => {
          if (selectedIds.size > 0) return;
          onClose();
        }}
        aria-label="Close vault picker"
        className="absolute inset-0 bg-black/70 cursor-default"
      />
      <div className={cn("relative bg-panel border-border flex flex-col shadow-2xl [contain:layout_style]", sheet ? cn(VAULT_SHEET.panel, sheet.panel) : "ml-auto w-full max-w-4xl border-l")}>
        <header className={cn("flex items-center justify-between px-6 py-4 border-b border-border", sheet?.pickerHead)}>
          <div>
            <h2 className={cn("text-[16px] font-semibold inline-flex items-center gap-1.5", sheet?.pickerTitle)}>
              <Library size={16} aria-hidden />
              Vault
              {useLocalVault && (
                <span
                  className="text-[12px] font-medium text-ok inline-flex items-center gap-0.5"
                  title="Served instantly from the local cache (Collect in the Vault manager)"
                >
                  <Zap className="h-3 w-3" aria-hidden />
                  cached
                </span>
              )}
            </h2>
            <p className="text-[12px] text-muted">
              <span className="hidden md:inline">{TILE_HINT} · {KEYBOARD_HINT}.</span>
              <span className="md:hidden">Tap to select, then Attach.</span>
            </p>
          </div>
          {filterSwitch && (
            <span className="ml-auto mr-3 shrink-0" title={filterSwitch.title}>
              <IfSwitch
                checked={hideSeen && !filterUnavailable}
                onChange={(value) => dispatch({ type: "setHideSeen", value })}
                label={filterUnavailable ? "Fresh only unavailable" : filterSwitch.label}
                aria-label={filterSwitch.label}
                disabled={filterUnavailable}
                loading={filterPending}
                className="gap-2"
              />
              {filterPending && <span role="status" className="sr-only">Checking media usage</span>}
            </span>
          )}
          <button
            type="button"
            data-track="vault-close"
            onClick={onClose}
            className="text-muted hover:text-fg w-11 h-11 md:w-6 md:h-6 inline-grid place-items-center rounded"
            title="Close (Esc)"
            aria-label="Close"
          >
            <X className="h-4 w-4" aria-hidden />
          </button>
        </header>

        <div className="flex flex-wrap items-center gap-1 px-3 md:px-6 py-2 border-b border-border bg-bg/40">
          <IfSegmented
            aria-label="Media type"
            className="max-md:min-w-0 max-md:flex-1 max-md:[&>button]:flex-1 max-md:[&>button]:px-0 md:shrink-0"
            value={type}
            onChange={(value) => dispatch({ type: "setType", value })}
            options={TYPE_CHIPS}
          />

          <button
            type="button"
            aria-label="Search and filters"
            aria-expanded={filtersOpen}
            onClick={() => setFiltersOpen(!filtersOpen)}
            className={cn(
              "grid size-9 place-items-center rounded-md border border-border md:hidden",
              (filtersOpen || queryInput || listId != null || sort !== "newest" || lengthRange !== "any") && "bg-accent/15 text-accent",
            )}
          >
            <SlidersHorizontal size={17} aria-hidden />
          </button>
          <div className={cn("w-full flex-wrap gap-1 md:contents", filtersOpen ? "flex" : "hidden")}>
            {folderItems.length > 0 && (
              <IfNativeSelect
                value={listId ?? ""}
                onChange={(e) => {
                  const pickedFolder = folderItems.find((f) => String(f.id) === e.target.value);
                  dispatch({ type: "setListId", value: pickedFolder ? pickedFolder.id : null });
                }}
                className="min-w-0 flex-1 md:hidden"
                title="Filter by folder"
              >
                {!restricted && <option value="">All folders</option>}
                {folderItems.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.label}
                  </option>
                ))}
              </IfNativeSelect>
            )}

            <IfNativeSelect
              value={sort}
              onChange={(e) => dispatch({ type: "setSort", value: e.target.value as Sort })}
              className="min-w-0 flex-1 md:flex-none md:ml-2"
              title="Sort order. Newest / Oldest are OF's; the stats sorts rank the loaded media by our send records."
            >
              <option value="newest">Newest</option>
              <option value="oldest">Oldest</option>
              {STATS_SORTS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
            </IfNativeSelect>

            {fanId != null && (
              <IfNativeSelect
                value={lengthRange}
                onChange={(e) => dispatch({ type: "setLengthRange", value: e.target.value as DurationRange })}
                className="min-w-0 flex-1 md:flex-none md:ml-2"
                title="Filter by length"
              >
                {DURATION_RANGES.map((r) => (
                  <option key={r.value} value={r.value}>{r.label}</option>
                ))}
              </IfNativeSelect>
            )}

            <div className="relative w-full md:w-auto md:flex-none md:ml-2">
              <input
                type="search"
                value={queryInput}
                onChange={(e) => dispatch({ type: "setQueryInput", value: e.target.value })}
                placeholder={fanId != null ? "Search hashtag, note or caption" : "Search vault…"}
                title="Search your vault (OnlineFans-native full-text search)"
                className={cn(IF_FIELD, "h-8 w-full md:w-60 pl-[11px] pr-7 text-base md:text-[14px] outline-none focus:border-accent placeholder:text-muted")}
              />
              {queryInput && (
                <button
                  type="button"
                  onClick={() => dispatch({ type: "clearQuery" })}
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-muted hover:text-fg"
                  aria-label="Clear search"
                  title="Clear search"
                >
                  <X className="h-3.5 w-3.5" aria-hidden />
                </button>
              )}
            </div>
          </div>
        </div>
        <div role="group" aria-label="Folder shortcuts and actions" className="flex shrink-0 items-center gap-2 border-b border-border bg-bg/30 px-3 py-1.5 md:px-6">
          {quickChips.length > 0 && (
            <div className="flex min-w-0 items-center gap-1 overflow-hidden whitespace-nowrap text-[12px] max-md:[&>button]:px-1.5">
              <span className="hidden md:inline text-muted mr-1">Folders</span>
              {!restricted && <button
                type="button"
                onClick={() => dispatch({ type: "setListId", value: null })}
                className={cn(
                  "shrink-0 px-2 py-0.5 rounded-full border transition-colors",
                  listId == null
                    ? "bg-info/15 border-info/40 text-info"
                    : "bg-transparent border-border text-fg-dim hover:text-fg",
                )}
                title="All vault items, regardless of folder"
              >
                All
              </button>}
              {quickChips.map((f) => (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => dispatch({ type: "setListId", value: f.id })}
                  title={
                    f.source === "mru"
                      ? `Switch to '${f.name}' · last-used for this fan`
                      : f.source === "global"
                      ? `Switch to '${f.name}' · most-used across all your fans`
                      : `Switch to '${f.name}'`
                  }
                  className={cn(
                    "min-w-0 px-2 py-0.5 rounded-full border transition-colors max-w-[10rem] truncate",
                    effectiveListId === f.id
                      ? "bg-info/15 border-info/40 text-info"
                      : "bg-transparent border-border text-fg-dim hover:text-fg",
                  )}
                >
                  {f.source === "mru" && <Star className="mr-0.5 inline h-3 w-3 align-[-2px] opacity-60" aria-hidden />}
                  {f.source === "global" && <span className="opacity-50 mr-0.5">•</span>}
                  {f.name}
                </button>
              ))}
            </div>
          )}
          <div className="shrink-0 ml-auto flex items-center gap-1 md:gap-3">
            <IfButton
              icon={Captions}
              onClick={() => setCaptionOn(!captionOn)}
              aria-pressed={captionOn}
              title={captionOn ? "Hide AI descriptions on thumbs" : "Show AI descriptions on thumbs"}
              className={cn(
                "gap-1.5 px-[11px]",
                captionOn && "border-accent/60 bg-accent/15 text-[var(--inf-accent-text,var(--color-accent))]",
              )}
            >
              <span className="sr-only md:not-sr-only">captions</span>
            </IfButton>
            {wall.hasMore && (
              <span
                className="hidden md:inline text-[12px] text-muted"
                title="The 'posted on wall' ring is being filled in across vault opens. Older posts will get marked on subsequent picker opens."
              >
                {wall.isFetching ? "scanning wall…" : "wall scan incomplete"}
              </span>
            )}
            <IfButton
              variant="link"
              disabled={!accountId || ofRefresh.isPending}
              aria-busy={ofRefresh.isPending}
              // Reads what OF holds now: mirror urls carry the old Collect's signature and proxy IP.
              onClick={() => { ofRefresh.mutate(listId); wall.refresh(); }}
              className="gap-1.5 min-w-9"
            >
              <RefreshCw className={cn("h-3.5 w-3.5", (ofRefresh.isPending || vault.isFetching || wall.isFetching) && "animate-spin")} aria-hidden />
              <span className="sr-only md:not-sr-only">refresh</span>
            </IfButton>
          </div>
        </div>
        {ofRefresh.note && <span role="status" className="px-6 text-[12px] text-warn">{ofRefresh.note}</span>}

        <div className="flex-1 min-h-0 flex overflow-hidden">
          {folderItems.length > 0 && (
            <aside
              aria-label="Folders"
              className="hidden md:block w-52 shrink-0 border-r border-border bg-bg-elev-1/40 overflow-y-auto"
            >
              {!restricted && (
                <button
                  type="button"
                  aria-current={listId == null ? "true" : undefined}
                  onClick={() => dispatch({ type: "setListId", value: null })}
                  className={cn(
                    "shrink-0 block w-full text-left px-3 py-2 border-b border-border",
                    listId == null ? "bg-accent/10 text-fg" : "text-fg-dim hover:bg-bg-elev-1",
                  )}
                >
                  <div className="text-sm font-medium truncate">All media</div>
                </button>
              )}
              {folderItems.map((f) => {
                const active = effectiveListId === f.id;
                return (
                  <button
                    key={f.id}
                    type="button"
                    aria-current={active ? "true" : undefined}
                    title={f.label}
                    onClick={() => dispatch({ type: "setListId", value: f.id })}
                    className={cn(
                      "shrink-0 block w-full text-left px-3 py-2 border-b border-border/60",
                      active ? "bg-accent/10 text-fg" : "text-fg-dim hover:bg-bg-elev-1",
                    )}
                  >
                    <div className="text-sm font-medium truncate">
                      <span aria-hidden>📁 </span>
                      {f.name}
                    </div>
                    {f.counts && <div className="text-[11px] text-fg-dim mt-0.5 truncate">{f.counts}</div>}
                  </button>
                );
              })}
            </aside>
          )}

          <div
            ref={scrollerRef}
            className="flex-1 min-h-0 overflow-y-auto px-6 py-3 [contain:layout_paint_style]"
            onScroll={onGridScroll}
            onWheel={cancelPendingScrollRestore}
            onPointerDown={cancelPendingScrollRestore}
            onTouchStart={cancelPendingScrollRestore}
          >
          {vault.isLoading && vault.items.length === 0 && (
            <div className="text-sm text-fg-dim text-center py-12">Loading vault…</div>
          )}
          {vault.error && !vault.isFetching && vault.items.length === 0 && (
            <div className="text-sm text-err text-center py-6">
              Failed: {(vault.error as Error).message || "unknown"}
            </div>
          )}
          {!vault.isLoading && searchingOf && visibleItems.length === 0 && (
            <div role="status" className="flex items-center justify-center gap-2 text-sm text-fg-dim py-12">
              <Loader2 className="h-4 w-4 animate-spin text-accent" />
              Searching OnlyFans…
            </div>
          )}
          {!vault.isLoading && !searchingOf && ofSearch.failed && visibleItems.length === 0 && (
            <div role="alert" className="flex items-center justify-center gap-2 text-sm text-fg-dim py-12">
              OnlyFans search failed
              <button type="button" onClick={ofSearch.retry} className="text-accent hover:underline">Retry</button>
            </div>
          )}
          {!vault.isLoading && !vault.isFetching && !searchingOf && !ofSearch.failed && visibleItems.length === 0
            && !vault.error && (
            <div className="text-sm text-fg-dim text-center py-12">
              No media in this filter.
            </div>
          )}

          <div
            ref={grid.gridRef}
            onKeyDown={grid.onGridKeyDown}
            onKeyUp={grid.onGridKeyUp}
            className={cn(
              "grid grid-cols-3 sm:grid-cols-4 gap-2 transition-opacity",
              sheet ? sheet.pickerGrid : "md:grid-cols-5 lg:grid-cols-6 xl:grid-cols-7",
              !useLocalVault && vaultLive.isFetching && vaultLive.isPlaceholderData && "opacity-60",
            )}
          >
            {renderedItems.map((m, tileIdx) => (
              <VaultPickerTile
                key={m.id}
                m={m}
                selected={selectedIds.has(m.id)}
                accountId={accountId}
                fanId={fanId}
                sheetTile={sheet?.pickerTile}
                useLocalVault={useLocalVault}
                eager={useLocalVault && tileIdx < EAGER_TILE_CAP}
                blurCls={blurCls}
                captionOn={captionOn}
                fanEntry={fanId != null ? historyMap[String(m.id)] : undefined}
                onWall={wall.set.has(m.id)}
                hover={hover}
                photoHover={photoActions}
                firstTileRef={tileIdx === 0 ? firstTileRef : undefined}
                onTileClick={onTileClick}
                onAttach={onAttach}
                onPreview={setPreviewMedia}
                onDetails={setDetails}
                onPreloadDetails={preloadDetails}
                onPreloadPreview={preloadPreview}
                thumbs={tileThumbs}
              />
            ))}
          </div>

          <div ref={sentinelRef} className="h-8 flex items-center justify-center text-[12px] text-muted">
            {vault.isFetchingNextPage
              ? "Loading more…"
              : vault.error && vault.items.length > 0
                ? <button type="button" onClick={vault.loadMore} className="text-err hover:underline">Failed to load more — retry</button>
                : vault.hasMore || renderedItems.length < visibleItems.length ? "" : (vault.items.length > 0 ? "End of vault." : "")}
          </div>
          </div>
        </div>

        <footer className="border-t border-border px-6 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] flex items-center gap-3 bg-panel">
          <span className="text-[12px] text-fg-dim">
            {attachableCount === 0
              ? "No items selected"
              : `${attachableCount} item${attachableCount === 1 ? "" : "s"} selected`}
          </span>
          {selectedIds.size > 0 && (
            <button
              type="button"
              onClick={() => pick({ type: "reset", ids: [] })}
              className="text-[12px] text-accent hover:underline"
            >
              Clear all
            </button>
          )}
          {historyChecking && (
            <span role="status" className="text-[12px] text-fg-dim inline-flex items-center gap-1.5">
              <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" aria-hidden />
              {historySyncing ? "Checking purchases…" : "Still checking purchases, owned marks may be missing"}
            </span>
          )}
          <div className="ml-auto flex items-center gap-2">
            <IfButton data-track="vault-close" onClick={onClose}>Cancel</IfButton>
            <IfButton data-track="vault-attach" variant="primary" disabled={filterPending || historySyncing || attachableCount === 0} onClick={confirm}>
              Attach
            </IfButton>
          </div>
        </footer>
        {details && detailsUi && (
          <detailsUi.VaultMediaDetails
            media={details.media}
            accountId={accountId}
            fanId={fanId}
            entry={historyQ.isSuccess ? (historyMap[String(details.media.id)] ?? null) : undefined}
            onWall={wall.set.has(details.media.id)}
            wallCents={wall.priceById.get(details.media.id) ?? 0}
            tags={aiCaptionFor(details.media)?.tags ?? []}
            atHistory={details.atHistory}
            onExpand={() => setPreviewMedia(details.media)}
            onClose={() => setDetails(null)}
          />
        )}
      </div>
      {hoverPhoto && <PhotoHoverPanel {...hoverPhoto} accountId={accountId} blurCls={blurCls} />}
      {previewMedia && previewUi && (
        <previewUi.VaultVideoPreview
          media={previewMedia}
          accountId={accountId}
          onClose={() => setPreviewMedia(null)}
        />
      )}
      <VaultSyncToast phase={driftPhase} />
    </PickerDialog>,
    document.body,
  );
}
