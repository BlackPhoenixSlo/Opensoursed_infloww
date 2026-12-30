"use client";


import { memo, useCallback, useEffect, useMemo, useReducer, useRef, useState, type ComponentProps } from "react";
import { useIsRestoring, useQuery, useQueryClient } from "@tanstack/react-query";

import { ErrorBoundary } from "@/components/ErrorBoundary";
import type { FanListSelection } from "@/components/chat/FanList";
import { LazyFanList, warmFanList } from "@/components/chat/LazyFanList";
import { LazyChatSurface, preloadChatSurface } from "@/components/chat/LazyChatSurface";
import { FanTabsRow } from "@/components/chat/FanTabsRow";
import { InflowwPalette } from "@/components/chat/InflowwPalette";
import { initialMessagesProSelection, messagesProSelectionReducer, pressRevert } from "@/components/chat/messagesProSelection";
import { createPressHold } from "@/components/chat/pressHold";
import { FAN_TABS_FULL_LABEL, fanTabKey, useFanTabs, useFanTabsCloseRule, type FanTab } from "@/components/chat/useFanTabs";
import { ThreadEmptyState } from "@/components/chat/ThreadEmptyState";
import { MsgNotifSwitch } from "@/components/chat/MsgNotifSwitch";
import { chatTogglesInSettings } from "@/lib/chatToggles";
import { WindowHeader } from "@/components/chat/WindowHeader";
import { useCreatorTabs } from "@/components/chat/useCreatorTabs";
import { ScopeSelect } from "@/components/shell/ScopeSelect";
import { UNREAD_WARM_REUSE_MS } from "@/hooks/useUnreadMessagesPrefetch";
import { notifyWarmer } from "@/hooks/notifyWarmer";
import { useInboxNotificationPick } from "@/hooks/useInboxPickGate";
import { useMsgNotif } from "@/hooks/useMsgNotif";
import { ofUserFullKey, ofUserNameKey, ofUserNameQuery, ofUserQuery, type OFUserName } from "@/hooks/useOFUser";
import { DRAWER_MEDIA, fanChatMediaQuery } from "@/hooks/fanChatMediaQuery";
import { useFan } from "@/hooks/useFan";
import { boughtTargets, useIdleFanBought } from "@/hooks/useIdleFanBought";
import { useAccountVaultWarm } from "@/hooks/useAccountVaultWarm";
import { fromThisPage, useAccounts, usePlatformAccounts } from "@/hooks/useAccounts";
import { rowCan, useAccountRows } from "@/hooks/useAccountRow";
import { usePickAllModels } from "@/hooks/usePickAllModels";
import { useSfw } from "@/hooks/useBlurMode";
import { useHotkeys } from "@/hooks/useHotkeys";
import { keepChatEntry, useChatBackEntry } from "@/hooks/useChatBackEntry";
import { useIsDesktop } from "@/hooks/useIsDesktop";
import { chatOpenAbandon, chatOpenStart } from "@/hooks/useVisibleWait";
import { type OpenStart, threadCached } from "@/lib/perfSpans";
import { useModelGroups } from "@/contexts/ModelGroupContext";
import { usePageCreator } from "@/contexts/PageCreatorContext";
import { ScopeOverride, useScope } from "@/contexts/ScopeContext";
import { WINDOW_HEADER_ACTIONS } from "@/lib/chatUiSlots";
import { MP } from "@/lib/messagesPro";
import { FAN_TAB_PARAM, setFanTabOpener } from "@/lib/notificationLink";
import { accountPlatform } from "@/lib/platformTable";
import { cn } from "@/lib/utils";
import { afterDelayThenIdle } from "@/lib/idle";
import { nextUnread } from "@/lib/chatUnread";
import { relay, setRelayFocus, type FanRecord, type OFChatItem } from "@/lib/relay";
import { deepLinkChat } from "@/lib/deepLinkChat";
import { sameUserId, type FanId } from "@/lib/fanId";

const TABS_FULL_NOTICE_MS = 8_000;

const headerActions = WINDOW_HEADER_ACTIONS.length
  ? <>{WINDOW_HEADER_ACTIONS.map((Action, i) => <Action key={i} />)}</>
  : undefined;

export interface MessagesProDeepLink {
  accountId: string;
  fanId: FanId;
}

export function MessagesPro({ deepLink }: { deepLink?: MessagesProDeepLink } = {}) {
  useEffect(preloadChatSurface, []);
  useEffect(warmFanList, []);
  const [selState, dispatchSelection] = useReducer(
    messagesProSelectionReducer,
    deepLink,
    (link) => initialMessagesProSelection(link ? { ...link, chat: deepLinkChat(link, undefined) } : null),
  );
  const { selected: selection, linkState, press } = selState;
  const [pressHold] = useState(createPressHold);
  useEffect(() => { if (!press) pressHold.set(false); }, [press, pressHold]);
  const arrival = linkState ? deepLink : undefined;
  const desktop = useIsDesktop();
  const qc = useQueryClient();
  const accountsQuery = useAccounts();
  const accessibleAccounts = accountsQuery.data?.accounts;
  const accountsLoaded = !accountsQuery.isPending && !accountsQuery.isPlaceholderData && accessibleAccounts !== undefined;
  const freshRoster = accountsLoaded && fromThisPage(accountsQuery.dataUpdatedAt);
  const deepLinkConfirmed = !!deepLink && accountsLoaded && accessibleAccounts.some((a) => a.id === deepLink.accountId);
  const settlingAccountId = linkState === "settling" ? deepLink?.accountId ?? null : null;
  const accounts = usePlatformAccounts();
  const accountRows = useAccountRows();
  const { pickAll } = usePickAllModels();
  const { scope, setScope } = useScope();
  const scopeCreatorId = scope.kind === "model" ? scope.accountId : null;
  const { includes: isMember, roster, rosterPending } = useModelGroups()!;
  const selected = selection && (linkState === "settling" ||
    (isMember(selection.accountId) && (scopeCreatorId === null || scopeCreatorId === selection.accountId)))
    ? selection : null;
  usePageCreator(scope.kind === "model" ? scope.accountId : null);
  useMsgNotif(useInboxNotificationPick(settlingAccountId));
  const focusAccountId = selected?.accountId ?? (scope.kind === "model" ? scope.accountId : null);
  useEffect(() => {
    setRelayFocus(focusAccountId);
    return () => setRelayFocus(null);
  }, [focusAccountId]);

  const warmDrawer = useCallback((accountId: string, fanId: FanId) => {
    const row = accountRows(accountId);
    if (rowCan(row, "fan_profile")) void qc.prefetchQuery({ ...ofUserQuery(accountId, fanId, "background"), staleTime: Infinity });
    if (rowCan(row, "chat_media")) void qc.prefetchInfiniteQuery(fanChatMediaQuery(accountId, fanId, DRAWER_MEDIA));
  }, [accountRows, qc]);
  const handleSelect = useCallback((sel: FanListSelection, start: OpenStart | null = "click") => {
    const msg = new URL(window.location.href).searchParams.get("msg");
    if (deepLink && !(sel.accountId === deepLink.accountId && sameUserId(sel.fanId, deepLink.fanId))) {
      // drop `msg` before the next Thread mounts: its effect would page back through up to six live OF calls
      stripSearchParam("msg");
    }
    if (start && !(selected && selected.accountId === sel.accountId && sameUserId(selected.fanId, sel.fanId))) {
      chatOpenStart(sel.accountId, sel.fanId, start, threadCached(qc.getQueryData(["messages", sel.accountId, sel.fanId])));
      if (desktop) warmDrawer(sel.accountId, sel.fanId);
    }
    if (start === "press") pressHold.set(true);
    dispatchSelection(start === "press" ? { type: "press", sel, msg } : { type: "select", sel });
  }, [deepLink, selected, qc, pressHold, desktop, warmDrawer]);
  useEffect(() => {
    if (deepLink) chatOpenStart(deepLink.accountId, deepLink.fanId, "link", threadCached(qc.getQueryData(["messages", deepLink.accountId, deepLink.fanId])));
    return chatOpenAbandon;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const sortedRows = useRef<readonly OFChatItem[]>([]);
  const afterSend = useCallback((jump: boolean) => {
    const next = nextUnread(sortedRows.current, selected);
    if (!next) return;
    if (jump) handleSelect(next);
    else if (next.chat.lastMessage) notifyWarmer(qc)({ accountId: next.accountId, fanId: next.fanId, msg: next.chat.lastMessage });
  }, [selected, handleSelect, qc]);

  const handleActivateTab = useCallback((tab: FanTab, start: OpenStart = "click") => {
    if (selected && selected.accountId === tab.accountId && sameUserId(selected.fanId, tab.fanId)) return;
    if (scope.kind === "model" && scope.accountId !== tab.accountId) {
      setScope({ kind: "model", accountId: tab.accountId });
    }
    const link = { accountId: tab.accountId, fanId: tab.fanId };
    handleSelect({
      ...link,
      chat: deepLinkChat(link, qc.getQueryData<OFUserName | null>(ofUserNameKey(tab.accountId, tab.fanId))),
    }, start);
  }, [selected, scope, setScope, handleSelect, qc]);

  const { tabs: fanTabs, open: openFanTab, close: closeFanTab, employeeKey: fanTabsEmployeeKey } = useFanTabs();
  useIdleFanBought(selected, boughtTargets(selected, fanTabs, (id) => {
    const row = accountRows(id);
    return !!row && accountPlatform(row) === "onlyfans" && rowCan(row, "media_files") === true;
  }));
  const handleOpenNotificationFan = useCallback((tab: FanTab) => {
    if (!isMember(tab.accountId)) setScope({ kind: "model", accountId: tab.accountId });
    const result = fanTabsEmployeeKey === null ? null : openFanTab(tab);
    handleActivateTab(tab);
    return result;
  }, [isMember, setScope, fanTabsEmployeeKey, openFanTab, handleActivateTab]);
  const refreshMoney = useCallback(({ accountId, fanId }: { accountId: string; fanId: FanId }) => {
    void qc.invalidateQueries({ queryKey: ["messages", accountId, fanId] });
    void qc.invalidateQueries({ queryKey: ["fan-chat-media", accountId, fanId], exact: false });
    void qc.invalidateQueries({ queryKey: ["fan-ppv-history", accountId, fanId], exact: false });
    void qc.invalidateQueries({ queryKey: ["last-purchases", accountId] });
    void qc.invalidateQueries({ queryKey: ofUserFullKey(accountId, fanId), exact: true });
    if (rowCan(accountRows(accountId), "fan_profile")) void qc.prefetchQuery({ ...ofUserQuery(accountId, fanId), staleTime: 0 });
    void qc.invalidateQueries({ queryKey: ["fan", accountId, fanId] });
  }, [qc, accountRows]);
  const [tabsFull, setTabsFull] = useState(false);
  useEffect(() => {
    if (!tabsFull) return;
    const t = setTimeout(() => setTabsFull(false), TABS_FULL_NOTICE_MS);
    return () => clearTimeout(t);
  }, [tabsFull]);
  const handleOpenOnlineFan = useCallback((tab: FanTab) => {
    if (handleOpenNotificationFan(tab) === "full") setTabsFull(true);
  }, [handleOpenNotificationFan]);
  useEffect(() => fanTabsEmployeeKey === null ? undefined : setFanTabOpener((tab, { refresh }) => {
    handleOpenOnlineFan(tab);
    if (refresh) refreshMoney(tab);
  }), [fanTabsEmployeeKey, handleOpenOnlineFan, refreshMoney]);
  const fanTabParamReadRef = useRef(false);
  useEffect(() => {
    if (!deepLink || fanTabsEmployeeKey === null || fanTabParamReadRef.current) return;
    fanTabParamReadRef.current = true;
    const name = new URL(window.location.href).searchParams.get(FAN_TAB_PARAM);
    if (name === null) return;
    if (openFanTab({ ...deepLink, name }) === "full") setTabsFull(true);
    stripSearchParam(FAN_TAB_PARAM);
  }, [deepLink, fanTabsEmployeeKey, openFanTab]);

  const clearSelection = useCallback(() => {
    chatOpenAbandon();
    dispatchSelection({ type: "clear" });
  }, []);
  const endPress = useCallback((commit: boolean) => {
    const back = commit ? null : pressRevert(selState);
    if (back?.msg) setSearchParam("msg", back.msg);
    if (back) chatOpenAbandon();
    if (commit) pressHold.set(false);
    dispatchSelection({ type: "pressEnd", commit });
  }, [selState, pressHold]);
  const backToList = useChatBackEntry(!desktop, selected !== null, clearSelection);

  const handleClosedTab = useCallback((next: FanTab | null) => {
    if (next) handleActivateTab(next, "tab");
    else clearSelection();
  }, [handleActivateTab, clearSelection]);

  const activeTabKey = selected ? fanTabKey(selected.accountId, selected.fanId) : null;
  useFanTabsCloseRule({
    activeKey: activeTabKey,
    creatorId: scopeCreatorId,
    onClosed: handleClosedTab,
    enabled: !desktop,
  });

  const [, toggleSfw] = useSfw();
  useHotkeys([
    {
      keys: "ctrl+w",
      run: () => {
        if (activeTabKey !== null && fanTabsEmployeeKey !== null) closeFanTab(activeTabKey);
      },
    },
    { keys: "mod+shift+s", run: toggleSfw },
  ]);

  const isRestoring = useIsRestoring();
  const refreshFiredRef = useRef(false);
  useEffect(() => {
    // invalidating mid-restore would let the rehydrated snapshot land on top of the fresh refetch
    if (isRestoring || refreshFiredRef.current) return;
    if (!deepLink) return;
    if (new URL(window.location.href).searchParams.get("refresh") !== "media") return;
    refreshFiredRef.current = true;
    refreshMoney(deepLink);
    stripSearchParam("refresh");
  }, [isRestoring, refreshMoney, deepLink]);

  useEffect(() => {
    if (!deepLink || linkState !== "settling") return;
    if (deepLinkConfirmed) {
      setScope({ kind: "model", accountId: deepLink.accountId }, { persist: false });
    } else if (freshRoster || (accountsQuery.isError && !accountsLoaded)) {
      clearSelection();
    }
  }, [deepLink, linkState, deepLinkConfirmed, freshRoster, accountsQuery.isError, accountsLoaded, setScope, clearSelection]);
  useEffect(() => {
    if (!freshRoster || !selection || accessibleAccounts.some((a) => a.id === selection.accountId)) return;
    clearSelection();
    if (scopeCreatorId === selection.accountId) setScope({ kind: "all" }, { persist: false });
  }, [freshRoster, selection, accessibleAccounts, clearSelection, scopeCreatorId, setScope]);
  const creatorTabs = useCreatorTabs();
  const accountParamReadRef = useRef(false);
  useEffect(() => {
    if (accountParamReadRef.current || !creatorTabs.ready || rosterPending) return;
    accountParamReadRef.current = true;
    const id = new URL(window.location.href).searchParams.get("account");
    if (id === null || (deepLink && id !== deepLink.accountId)) return;
    if (!roster.some((a) => a.id === id)) return;
    creatorTabs.reopen(id);
    setScope({ kind: "model", accountId: id }, { persist: false });
  }, [creatorTabs, deepLink, setScope, roster, rosterPending]);

  useEffect(() => {
    if (linkState === "settling" && deepLinkConfirmed && scopeCreatorId === deepLink?.accountId) {
      dispatchSelection({ type: "scopeSettled" });
    }
    if (selection && !selected) clearSelection();
  }, [clearSelection, deepLink, deepLinkConfirmed, linkState, scopeCreatorId, selected, selection]);

  const warmId = scope.kind === "model" && accounts.some((a) => a.id === scope.accountId) ? scope.accountId : null;
  const warmVault = useAccountVaultWarm();
  const vaultWarmId = warmId ?? (scope.kind === "all" && linkState !== "settling" ? selected?.accountId ?? null : null);
  const warmThumbs = warmId !== null;
  const warmFanId = selected?.accountId === vaultWarmId ? selected.fanId : null;
  const warmFanIdRef = useRef(warmFanId);
  warmFanIdRef.current = warmFanId;
  useEffect(() => {
    if (vaultWarmId === null) return;
    let cancelWarm: (() => void) | void;
    const stopDelay = afterDelayThenIdle(1500, () => {
      cancelWarm = warmVault(vaultWarmId, { thumbs: warmThumbs, fanId: warmFanIdRef.current });
    });
    return () => {
      stopDelay();
      cancelWarm?.();
    };
  }, [vaultWarmId, warmThumbs, warmVault]);
  useEffect(() => {
    if (vaultWarmId === null || warmFanId == null) return;
    let cancelWarm: (() => void) | void;
    const stopDelay = afterDelayThenIdle(1500, () => {
      cancelWarm = warmVault(vaultWarmId, { fanId: warmFanId, mirrorFoldersOnly: true });
    });
    return () => {
      stopDelay();
      cancelWarm?.();
    };
  }, [vaultWarmId, warmFanId, warmVault]);
  useEffect(() => {
    if (warmId === null) return;
    return afterDelayThenIdle(15_000, () => {
      void qc.prefetchQuery({
        queryKey: ["wall-media", warmId],
        queryFn: () => relay.get(`/admin/vault/wall-media?account_id=${encodeURIComponent(warmId)}`, { priority: "background" }),
        staleTime: 60 * 60 * 1000,
      }).catch(() => {});
    });
  }, [warmId, qc]);

  const mountFanList = desktop || !selected || linkState === null;

  return (
    <InflowwPalette className={cn(MP.panes.root, "h-chat flex flex-col overflow-hidden")}>
      {desktop && <WindowHeader actions={headerActions} accountId={focusAccountId} />}
      {desktop && <FanTabsRow openFan={selected} creatorId={scopeCreatorId} onActivate={handleActivateTab} onClosed={handleClosedTab} onHome={clearSelection} />}
      {tabsFull && (
        <div role="status" className="shrink-0 px-3 py-1 border-b border-border text-xs text-warn">{FAN_TABS_FULL_LABEL}</div>
      )}
      {!desktop && !selected && (
        <div className="shrink-0 px-2 py-1.5 border-b border-[var(--inf-rule,var(--color-border))] flex items-center gap-2">
          <div className="min-w-0 flex-1"><ScopeSelect accounts={accounts} pickAll={pickAll} /></div>
          {!chatTogglesInSettings() && <MsgNotifSwitch />}
        </div>
      )}
      <div className="flex-1 min-h-0 lg:flex">
        {mountFanList && (
          <div data-mp-pane="fan-list" className={cn(
            MP.panes.fanList, "min-h-0 h-full lg:block border-[var(--inf-rule,var(--color-border))]",
            selected ? "hidden" : "block",
          )}>
            <ErrorBoundary scope="fan-list" compact className="h-full">
              <ScopeOverride accountId={settlingAccountId}>
                <LazyFanList
                  selected={selected}
                  onSelect={handleSelect}
                  onPressEnd={desktop ? endPress : undefined}
                  hidden={!desktop && !!selected}
                  warmWindowMs={UNREAD_WARM_REUSE_MS}
                  sortedRowsRef={sortedRows}
                  onOpenFan={handleOpenNotificationFan}
                  onOpenOnlineFan={handleOpenOnlineFan}
                />
              </ScopeOverride>
            </ErrorBoundary>
          </div>
        )}
        {selected ? (
          <ErrorBoundary
            key={`${selected.accountId}:${selected.fanId}`}
            scope="chat-surface"
            compact
            className="flex-1 min-w-0 h-full"
          >
            <ArrivalChatSurface
              arrival={arrival}
              canProfile={!!arrival && rowCan(accountRows(arrival.accountId), "fan_profile") === true}
              accountId={selected.accountId}
              fanId={selected.fanId}
              fallbackChat={selected.chat}
              insightsOpenAtStart={!arrival}
              pressHold={pressHold}
              prefetchWindowMs={UNREAD_WARM_REUSE_MS}
              onBack={backToList}
              afterSend={afterSend}
            />
          </ErrorBoundary>
        ) : (
          <ThreadEmptyState />
        )}
      </div>
    </InflowwPalette>
  );
}

function pickArrivalFan(fan: FanRecord) {
  return {
    of_display_name: fan.of_display_name,
    of_username: fan.of_username,
    custom_nickname: fan.custom_nickname,
    avatar_url: fan.avatar_url,
  };
}

function pickArrivalProfile(profile: OFUserName | null) {
  if (!profile) return null;
  return {
    id: profile.id,
    name: profile.name,
    username: profile.username,
    avatar: profile.avatar ?? null,
    customNickname: profile.customNickname ?? null,
  };
}

function sameDeepLinkChat(a: OFChatItem, b: OFChatItem): boolean {
  return a.__accountId === b.__accountId
    && a.withUser.id === b.withUser.id
    && a.withUser.name === b.withUser.name
    && a.withUser.username === b.withUser.username
    && a.withUser.avatar === b.withUser.avatar
    && a.withUser.customNickname === b.withUser.customNickname;
}

const ArrivalChatSurface = memo(function ArrivalChatSurface({
  arrival,
  canProfile,
  fallbackChat,
  ...props
}: Omit<ComponentProps<typeof LazyChatSurface>, "chat"> & {
  arrival: MessagesProDeepLink | undefined;
  canProfile: boolean;
  fallbackChat: OFChatItem;
}) {
  const arrivalFanQ = useFan(arrival?.accountId ?? null, arrival?.fanId ?? null, {
    subscribed: !!arrival,
    select: pickArrivalFan,
  });
  const arrivalHasIdentity = !!(arrivalFanQ.data?.of_display_name || arrivalFanQ.data?.of_username);
  const profileQ = useQuery({
    ...ofUserNameQuery(arrival?.accountId ?? "", arrival?.fanId ?? ""),
    enabled: !!arrival && arrivalFanQ.isFetched && !arrivalHasIdentity && canProfile,
    subscribed: !!arrival,
    refetchOnWindowFocus: false,
    select: pickArrivalProfile,
  });
  const arrivalChatRef = useRef<OFChatItem | null>(null);
  const chat = useMemo(() => {
    if (!arrival) {
      arrivalChatRef.current = null;
      return fallbackChat;
    }
    const next = deepLinkChat(arrival, profileQ.data, arrivalFanQ.data);
    const prev = arrivalChatRef.current;
    if (prev && sameDeepLinkChat(prev, next)) return prev;
    arrivalChatRef.current = next;
    return next;
  }, [arrival, profileQ.data, arrivalFanQ.data, fallbackChat]);
  return <LazyChatSurface {...props} chat={chat} />;
});

function stripSearchParam(name: string) {
  setSearchParam(name, null);
}

function setSearchParam(name: string, value: string | null) {
  const url = new URL(window.location.href);
  if (url.searchParams.get(name) === value) return;
  if (value === null) url.searchParams.delete(name);
  else url.searchParams.set(name, value);
  const qs = url.searchParams.toString();
  // not window.history.state: Next's patched replaceState skips its router sync for state with `__NA`, and the param gets written back
  window.history.replaceState(keepChatEntry(), "", url.pathname + (qs ? `?${qs}` : "") + url.hash);
}
