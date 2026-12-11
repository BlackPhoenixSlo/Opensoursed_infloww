"use client";


import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { useIsRestoring, useQuery, useQueryClient } from "@tanstack/react-query";

import { FanList, type FanListSelection } from "@/components/chat/FanList";
import { FanListButtons } from "@/components/chat/FanListButtons";
import { LazyChatSurface, preloadChatSurface } from "@/components/chat/LazyChatSurface";
import { FanTabsRow } from "@/components/chat/FanTabsRow";
import { InflowwPalette } from "@/components/chat/InflowwPalette";
import { initialMessagesProSelection, messagesProSelectionReducer, pressRevert } from "@/components/chat/messagesProSelection";
import { FAN_TABS_FULL_LABEL, fanTabKey, useFanTabs, useFanTabsCloseRule, type FanTab } from "@/components/chat/useFanTabs";
import { ThreadEmptyState } from "@/components/chat/ThreadEmptyState";
import { MsgNotifSwitch } from "@/components/chat/MsgNotifSwitch";
import { WindowHeader } from "@/components/chat/WindowHeader";
import { useCreatorTabs } from "@/components/chat/useCreatorTabs";
import { ScopeSelect } from "@/components/shell/ScopeSelect";
import { UNREAD_WARM_REUSE_MS } from "@/hooks/useUnreadMessagesPrefetch";
import { notifyWarmer } from "@/hooks/notifyWarmer";
import { useInboxNotificationPick } from "@/hooks/useInboxPickGate";
import { useMsgNotif } from "@/hooks/useMsgNotif";
import { ofUserFullKey, ofUserNameKey, ofUserNameQuery, ofUserQuery, type OFUserName } from "@/hooks/useOFUser";
import { useFan } from "@/hooks/useFan";
import { useAccountVaultWarm } from "@/hooks/useAccountVaultWarm";
import { usePlatformAccounts } from "@/hooks/useAccounts";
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
import { useScope } from "@/contexts/ScopeContext";
import { WINDOW_HEADER_ACTIONS } from "@/lib/chatUiSlots";
import { MP } from "@/lib/messagesPro";
import { FAN_TAB_PARAM, setFanTabOpener } from "@/lib/notificationLink";
import { fanSources, pickFanName } from "@/lib/fanName";
import { cn } from "@/lib/utils";
import { nextUnread } from "@/lib/chatUnread";
import { relay, setRelayFocus, type FanRecord, type OFChatItem, type OFUserMini } from "@/lib/relay";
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
  const [selState, dispatchSelection] = useReducer(
    messagesProSelectionReducer,
    deepLink,
    (link) => initialMessagesProSelection(link ? { ...link, chat: deepLinkChat(link, undefined) } : null),
  );
  const { selected: selection, linkState, press } = selState;
  const arrival = linkState ? deepLink : undefined;
  const desktop = useIsDesktop();
  const qc = useQueryClient();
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
  useMsgNotif(useInboxNotificationPick());
  const focusAccountId = selected?.accountId ?? (scope.kind === "model" ? scope.accountId : null);
  useEffect(() => {
    setRelayFocus(focusAccountId);
    return () => setRelayFocus(null);
  }, [focusAccountId]);

  const arrivalFanQ = useFan(deepLink?.accountId ?? null, deepLink?.fanId ?? null);
  const arrivalHasIdentity = !!(arrivalFanQ.data?.of_display_name || arrivalFanQ.data?.of_username);
  const profileQ = useQuery({
    ...ofUserNameQuery(deepLink?.accountId ?? "", deepLink?.fanId ?? ""),
    enabled: !!deepLink && arrivalFanQ.isFetched && !arrivalHasIdentity && rowCan(accountRows(deepLink.accountId), "fan_profile") === true,
    refetchOnWindowFocus: false,
  });
  const arrivalChat = useMemo(
    () => arrival && deepLinkChat(arrival, profileQ.data, arrivalFanQ.data),
    [arrival, profileQ.data, arrivalFanQ.data],
  );

  const handleSelect = useCallback((sel: FanListSelection, start: OpenStart | null = "click") => {
    const msg = new URL(window.location.href).searchParams.get("msg");
    if (deepLink && !(sel.accountId === deepLink.accountId && sameUserId(sel.fanId, deepLink.fanId))) {
      // drop `msg` before the next Thread mounts: its effect would page back through up to six live OF calls
      stripSearchParam("msg");
    }
    if (start && !(selected && selected.accountId === sel.accountId && sameUserId(selected.fanId, sel.fanId))) {
      chatOpenStart(sel.accountId, sel.fanId, start, threadCached(qc.getQueryData(["messages", sel.accountId, sel.fanId])));
    }
    dispatchSelection(start === "press" ? { type: "press", sel, msg } : { type: "select", sel });
  }, [deepLink, selected, qc]);
  useEffect(() => chatOpenAbandon, []);

  const sortedRows = useRef<readonly OFChatItem[]>([]);
  const afterSend = useCallback((jump: boolean) => {
    const next = nextUnread(sortedRows.current, selected);
    if (!next) return;
    if (jump) handleSelect(next);
    else if (next.chat.lastMessage) notifyWarmer(qc)({ accountId: next.accountId, fanId: next.fanId, msg: next.chat.lastMessage });
  }, [selected, handleSelect, qc]);

  const handleActivateTab = useCallback((tab: FanTab, timed = true) => {
    if (selected && selected.accountId === tab.accountId && sameUserId(selected.fanId, tab.fanId)) return;
    if (scope.kind === "model" && scope.accountId !== tab.accountId) {
      setScope({ kind: "model", accountId: tab.accountId });
    }
    const link = { accountId: tab.accountId, fanId: tab.fanId };
    handleSelect({
      ...link,
      chat: deepLinkChat(link, qc.getQueryData<OFUserName | null>(ofUserNameKey(tab.accountId, tab.fanId))),
    }, timed ? "click" : null);
  }, [selected, scope, setScope, handleSelect, qc]);

  const { open: openFanTab, close: closeFanTab, employeeKey: fanTabsEmployeeKey } = useFanTabs();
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
    dispatchSelection({ type: "pressEnd", commit });
  }, [selState]);
  const backToList = useChatBackEntry(!desktop, selected !== null, clearSelection);

  const handleClosedTab = useCallback((next: FanTab | null) => {
    if (next) handleActivateTab(next, false);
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
    if (deepLink) setScope({ kind: "model", accountId: deepLink.accountId }, { persist: false });
  }, [deepLink, setScope]);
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
    if (linkState === "settling" && scopeCreatorId === deepLink?.accountId) {
      dispatchSelection({ type: "scopeSettled" });
    }
    if (selection && !selected) clearSelection();
  }, [clearSelection, deepLink, linkState, scopeCreatorId, selected, selection]);

  const warmId = scope.kind === "model" && accounts.some((a) => a.id === scope.accountId) ? scope.accountId : null;
  const warmVault = useAccountVaultWarm();
  const vaultWarmId = warmId ?? (scope.kind === "all" && linkState !== "settling" ? selected?.accountId ?? null : null);
  const warmThumbs = warmId !== null;
  useEffect(() => {
    if (vaultWarmId === null) return;
    let cancelled = false;
    const BG = { priority: "background" as const };

    type IdleHandle = number;
    type IdleWin = Window & {
      requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number;
      cancelIdleCallback?: (h: number) => void;
    };
    const w = window as IdleWin;
    const hasRic = typeof w.requestIdleCallback === "function";
    // arrows keep the `window` receiver: bare WebIDL refs throw "Illegal invocation" in some browsers
    const ric: (cb: () => void) => IdleHandle = hasRic
      ? (cb) => w.requestIdleCallback!(cb, { timeout: 2000 })
      : (cb) => window.setTimeout(cb, 0) as unknown as IdleHandle;
    const cic: (h: IdleHandle) => void = hasRic && typeof w.cancelIdleCallback === "function"
      ? (h) => w.cancelIdleCallback!(h)
      : (h) => window.clearTimeout(h as unknown as number);

    let r1: IdleHandle | null = null;
    let r2: IdleHandle | null = null;
    const t1 = window.setTimeout(() => {
      if (cancelled) return;
      r1 = ric(() => {
        if (cancelled) return;
        warmVault(vaultWarmId, { thumbs: warmThumbs });
      });
    }, 1500);

    const t2 = warmId === null ? null : window.setTimeout(() => {
      if (cancelled) return;
      r2 = ric(() => {
        if (cancelled) return;
        void qc.prefetchQuery({
          queryKey: ["wall-media", warmId],
          queryFn: () => relay.get(`/admin/vault/wall-media?account_id=${encodeURIComponent(warmId)}`, BG),
          staleTime: 60 * 60 * 1000,
        }).catch(() => {});
      });
    }, 15_000);

    return () => {
      cancelled = true;
      window.clearTimeout(t1);
      if (t2 != null) window.clearTimeout(t2);
      if (r1 != null) cic(r1);
      if (r2 != null) cic(r2);
    };
  }, [vaultWarmId, warmId, warmThumbs, qc, warmVault]);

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
          <MsgNotifSwitch />
        </div>
      )}
      <div className="flex-1 min-h-0 lg:flex">
        {mountFanList && (
          <div data-mp-pane="fan-list" className={cn(
            MP.panes.fanList, "min-h-0 h-full lg:block border-[var(--inf-rule,var(--color-border))]",
            selected ? "hidden" : "block",
          )}>
            <FanList
              selected={selected}
              onSelect={handleSelect}
              onPressEnd={desktop ? endPress : undefined}
              hidden={!desktop && !!selected}
              warmWindowMs={UNREAD_WARM_REUSE_MS}
              sortedRowsRef={sortedRows}
              actions={(rowAccountIds) => (
                <FanListButtons
                  rowAccountIds={rowAccountIds}
                  onOpenFan={handleOpenNotificationFan}
                  onOpenOnlineFan={handleOpenOnlineFan}
                />
              )}
            />
          </div>
        )}
        {selected ? (
          <LazyChatSurface
            key={`${selected.accountId}:${selected.fanId}`}
            accountId={selected.accountId}
            fanId={selected.fanId}
            chat={arrivalChat || selected.chat}
            insightsOpenAtStart={!arrival}
            markHeld={!!press}
            prefetchWindowMs={UNREAD_WARM_REUSE_MS}
            onBack={backToList}
            afterSend={afterSend}
          />
        ) : (
          <ThreadEmptyState />
        )}
      </div>
    </InflowwPalette>
  );
}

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

function deepLinkChat(link: MessagesProDeepLink, profile: OFUserMini | null | undefined, fan?: FanRecord): OFChatItem {
  return {
    withUser: {
      id: link.fanId,
      name: profile?.name ?? pickFanName(fanSources(undefined, undefined, fan)),
      username: profile?.username ?? fan?.of_username ?? undefined,
      avatar: profile?.avatar ?? fan?.avatar_url ?? null,
      customNickname: profile?.customNickname ?? null,
    },
    __accountId: link.accountId,
    hasUnread: false,
  };
}
