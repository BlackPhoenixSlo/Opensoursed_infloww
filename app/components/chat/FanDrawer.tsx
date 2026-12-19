"use client";


import { Fragment, memo, useCallback, useEffect, useId, useMemo, useReducer, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { useQueryClient, type QueryCacheNotifyEvent } from "@tanstack/react-query";
import { X } from "lucide-react";

import { useFan } from "@/hooks/useFan";
import { useExitGhost } from "@/hooks/useExitGhost";
import { useSwipe } from "@/hooks/useSwipe";
import { useAccountLabel } from "@/hooks/useAccounts";
import { OF_USER_STALE_MS, ofUserNameKey, useCachedOFUser, useOFUser } from "@/hooks/useOFUser";
import { useFanActivity } from "@/hooks/useLastPurchases";
import { useFanPpvHistory } from "@/hooks/useFanPpvHistory";
import { useFanChatMedia } from "@/hooks/useFanChatMedia";
import { useAccountPlatform, useCan } from "@/hooks/useCan";
import { useSplitInboxConfig } from "@/hooks/useSplitInbox";
import { errorCode } from "@/lib/refusalText";
import { useDefaultFanNote } from "@/lib/appliedSettings";
import { isChatterOnly } from "@/lib/session";
import { useOptionalUser } from "@/contexts/UserContext";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import { DEFAULT_PLATFORM, PLATFORM_NAME, platformRow } from "@/lib/platform";
import { useFanInsights } from "@/hooks/useFanInsights";
import { cachedSpendBatch, useFanSpendEntry } from "@/hooks/useFanSpend";
import { findFanChatRow } from "@/hooks/useInboxRealtime";
import { decodeChatsKey, keyHoldsAccount } from "@/lib/chatsCache";
import { scheduleStoreNotify } from "@/lib/frameNotify";
import { currencySign, fmtPrice, minorDigits, money } from "@/lib/format";
import { relay, SALARY_FREQUENCIES, type OFChatItem } from "@/lib/relay";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { type FanId } from "@/lib/fanId";
import { MP, PINNED_INSIGHTS } from "@/lib/messagesPro";
import { extraTitle } from "@/lib/openinflowwwwExtras";
import { useReorder } from "@/hooks/useReorder";
import { useOutsideClose } from "@/components/ui/Menu";
import { PartialCells } from "@/components/ui/PartialCells";
import { IfButton } from "@/components/ui/ifControls";
import { enqueueIdleChunks } from "@/lib/idlePreload";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { cn, fmtRelTime, interpretSubStatus } from "@/lib/utils";
import { afterChatWrite } from "@/lib/ofMirrorKeys";
import { message as writeError } from "@/lib/ofMirrorWrites";
import { fanName, fanSources } from "@/lib/fanName";
import { fanInboxGroup } from "@/lib/splitInbox";
import { FanOnlineDot } from "./OnlineDot";
import { drawerSpend, storedSpendCents, totalSpendOf } from "./totalSpend";
import { useInsightsBlocks } from "./useInsightsBlocks";
import type { InsightsBlockId } from "./insightsLayout";
import { type PickedTemplate } from "./TemplatePicker";
import {
  botPatch, effectiveFields, fanDrawerFormReducer, INITIAL_FORM, nickPatch, notesPatch, ofNickToPush,
  tagsPatch,
} from "./fanDrawerForm";
import {
  fmtChartDate, fmtSummDollars, ledgerHasMore, PPV_LEDGER_MAX, PPV_WINDOW, ppvTimeline, salesSummary,
  spendDetail, tipAvgCents, totalSpendText, unsoldOf, type LightboxMedia,
} from "./fanDrawerSales";
import { applyListMembership, INITIAL_LIST_DROP, listDropReducer, rowLocked } from "./saveToLists";
import { UnsoldPpvsSection } from "./FanDrawerUnsoldSection";
import { PpvChartModal } from "./PpvChartModal";
import { PpvTimelineChart } from "./PpvTimelineChart";
import {
  autoRenewal, Badge, BLOCK_TITLE, BlurEdit, InfoIcon, INLINE_EDIT, INSIGHTS_TABS, InsightsBlock, InsightsRow, LANGUAGE_OPTIONS,
  languageHint, LocalTime,
  InsightsHead, MassExcludeToggle, birthdayField, birthdayFromField, NickEdit, RULE, TAB_HINT, TAB_ICON, TAB_LABEL, toneClass, useFocusRequest,
  type BlockCard, type InsightsTab,
} from "./FanDrawerParts";

function touchesFanCaches(e: QueryCacheNotifyEvent, accountId: string): boolean {
  const k = e.query.queryKey;
  const mine = k[0] === "chats" ? keyHoldsAccount(decodeChatsKey(k), accountId) : k[0] === "fan-spend" && k[1] === accountId;
  if (!mine) return false;
  if (e.type === "added" || e.type === "removed") return true;
  return e.type === "updated" && (e.action.type === "success" || e.action.type === "setState");
}

const salesViewMod = lazyModule(() => import("./FanDrawerSalesView"));
const profileCardMod = lazyModule(() => import("./FanDrawerProfileCard"));
const personaClaimsMod = lazyModule(() => import("./PersonaClaims"));
const creatorNotesMod = lazyModule(() => import("./CreatorNotes"));
const saveToListsMod = lazyModule(() => import("./SaveToListsModal"));
const editDefaultNotesMod = lazyModule(() => import("./EditDefaultNotesModal"));

export const FanDrawer = memo(function FanDrawer({
  open, onClose, accountId, fanId, chat, name,
  pinned = false,
  defer = false,
  onComposeWith,
  focusNotesRequest,
  focusNicknameRequest,
}: {
  open: boolean;
  onClose: () => void;
  accountId: string;
  fanId: FanId;
  chat: OFChatItem;
  name?: string;
  pinned?: boolean;
  defer?: boolean;
  onComposeWith?: (t: PickedTemplate) => void;
  focusNotesRequest?: number;
  focusNicknameRequest?: number;
}) {
  const { data: fan, isLoading, update } = useFan(accountId, fanId);
  const accountLabel = useAccountLabel(accountId);
  const inboxGroup = fanInboxGroup(fanId, useSplitInboxConfig(accountId, open));
  const ofUserQ = useOFUser(accountId, fanId, open && !defer);
  const cachedProfile = useCachedOFUser(accountId, fanId);
  const profile = ofUserQ.isSuccess ? ofUserQ.data ?? null : cachedProfile ?? undefined;
  const lastPurchaseAccountIds = useMemo(() => [accountId], [accountId]);
  const activity = useFanActivity(lastPurchaseAccountIds, !defer);
  const recentSpend = activity.recentSpend.get(`${accountId}:${fanId}`) ?? 0;
  const [salesLimit, setSalesLimit] = useState(PPV_WINDOW);
  const ppvHistoryQ = useFanPpvHistory(accountId, fanId, salesLimit);
  const insights = useFanInsights(accountId, fanId, open).data;
  const [tab, setTab] = useState<InsightsTab>("insights");
  const fanKey = `${accountId}:${fanId}`;
  const [salesWarmKey, setSalesWarmKey] = useState<string | null>(null);
  const salesWarm = salesWarmKey === fanKey;
  const [chartKey, setChartKey] = useState<string | null>(null);
  if (chartKey !== null && (chartKey !== fanKey || !open)) setChartKey(null);
  const chartOpen = open && chartKey === fanKey;
  const warmSales = () => setSalesWarmKey(fanKey);
  const chatMediaQ = useFanChatMedia(accountId, fanId, {
    purchased: true,
    limit: 20,
    enabled: open && !defer && (tab === "sales" || salesWarm) && (ppvHistoryQ.data?.items.length ?? 0) > 0,
  });
  const purchasedPages = chatMediaQ.isPlaceholderData ? undefined : chatMediaQ.data?.pages;

  // from_user=<accountId>: creator-sent items only
  const allMediaQ = useFanChatMedia(accountId, fanId, {
    purchased: false,
    limit: 50,
    enabled: open && !defer,
  });
  const allPages = allMediaQ.isPlaceholderData ? undefined : allMediaQ.data?.pages;
  const allMedia = useMemo(() => allPages?.flatMap((p) => p.list) ?? [], [allPages]);
  const { hasNextPage: allHasMore, isFetching: allFetching, isError: allFailed, fetchNextPage: allNextPage } = allMediaQ;
  const ledgerItems = ppvHistoryQ.data?.items;
  const recent = insights?.ppv_recent;
  const currency = ppvHistoryQ.data ? ppvHistoryQ.data.currency : recent?.currency ?? null;
  const digits = currency ? minorDigits(currency) : 2;
  const currencyPrefix = currency ? currencySign(currency) : "";
  const points = useMemo(
    () => ppvTimeline(allMedia, purchasedPages?.flatMap((p) => p.list) ?? [], ledgerItems ?? [], digits),
    [allMedia, purchasedPages, ledgerItems, digits],
  );
  const unsoldPpvs = useMemo(() => unsoldOf(points, allMedia), [points, allMedia]);
  const canMedia = useCan(accountId, "chat_media");

  const qc = useQueryClient();
  const refreshChatMedia = () => {
    void qc.invalidateQueries({
      queryKey: ["fan-chat-media", accountId, fanId],
      exact: false,
    });
    void qc.invalidateQueries({
      queryKey: ["fan-ppv-history", accountId, fanId],
      exact: false,
    });
    void qc.invalidateQueries({ queryKey: ["last-purchases", accountId] });
    void qc.invalidateQueries({ queryKey: ofUserNameKey(accountId, fanId) });
    void qc.invalidateQueries({ queryKey: ["fan", accountId, fanId] });
    void qc.invalidateQueries({ queryKey: ["fan-insights", accountId, fanId] });
  };

  const { effectiveNickname, effectiveNotes } = effectiveFields(profile, chat.withUser, fan);

  const [form, dispatch] = useReducer(fanDrawerFormReducer, INITIAL_FORM);
  const noteLayout = useDefaultFanNote(accountId);
  const noteTemplate = noteLayout?.template;
  const notesKnown = ofUserQ.isSuccess;
  const ownerSession = !isChatterOnly(useOptionalUser()?.user, useOptionalChatter()?.chatter);
  const [lightbox, setLightbox] = useState<LightboxMedia | null>(null);
  const { open: addOpen, setOpen: setAddOpen, ref: addRef } = useOutsideClose();
  const platform = useAccountPlatform(accountId);
  const site = PLATFORM_NAME[platform ?? DEFAULT_PLATFORM];
  const spendFromLedger = platformRow(platform)?.spendFromLedger ?? false;
  const ledgerEntry = useFanSpendEntry(accountId, fanId, open && spendFromLedger).data;
  const subscribeFanCaches = useCallback(
    (cb: () => void) => qc.getQueryCache().subscribe((e) => {
      if (touchesFanCaches(e, accountId)) scheduleStoreNotify(cb);
    }),
    [qc, accountId],
  );
  const listHandle = useSyncExternalStore(
    subscribeFanCaches, () => findFanChatRow(qc, accountId, fanId)?.withUser.username || null, () => null,
  );
  const heldBatch = useSyncExternalStore(subscribeFanCaches, () => cachedSpendBatch(qc, accountId, fanId), () => null);
  const heldEntry = heldBatch?.spend[String(fanId)];
  const heldCents = heldEntry ? totalSpendOf(heldEntry, recentSpend) : null;
  const heldCurrency = heldBatch ? (heldBatch.currency === undefined ? "USD" : heldBatch.currency) : null;
  const held = heldCents != null && heldCurrency ? heldCurrency : null;
  const blocks = useInsightsBlocks(canMedia ? null : "unsoldPpvs");
  const drag = useReorder(blocks.shown, blocks.reorder, (id) => id);
  const uid = useId();
  // of-user is cached 5 min and not refetched on open: re-read OF when an edit starts, else a stale prefill gets typed over and a save reverts the other change
  const ofRefetch = ofUserQ.refetch;
  const canReadProfile = useCan(accountId, "fan_profile");
  const editRefreshAtRef = useRef(0);
  useEffect(() => { editRefreshAtRef.current = 0; }, [open, accountId, fanId]);
  const refreshBeforeEdit = useCallback(() => {
    if (!canReadProfile || Date.now() - editRefreshAtRef.current < OF_USER_STALE_MS) return;
    editRefreshAtRef.current = Date.now();
    void ofRefetch();
  }, [ofRefetch, canReadProfile]);

  const showInsights = () => setTab("insights");
  const notesShown = blocks.shown.includes("notes");
  const profileShown = blocks.shown.includes("profile");
  const { ref: notesRef, asked: notesAsked } = useFocusRequest<HTMLTextAreaElement>(
    focusNotesRequest, showInsights, notesShown ? fan : null);
  const { ref: nicknameRef, asked: nicknameAsked } = useFocusRequest<HTMLInputElement>(
    focusNicknameRequest, showInsights, profileShown ? fan : null);
  const addBlock = blocks.show;
  useEffect(() => { if (notesAsked) addBlock("notes"); }, [notesAsked, addBlock]);
  useEffect(() => { if (nicknameAsked) addBlock("profile"); }, [nicknameAsked, addBlock]);

  useEffect(() => {
    if (!fan) return;
    dispatch({
      type: "adopt", nick: effectiveNickname, notes: effectiveNotes, tags: (fan.tags ?? []).join(", "),
      bot: fan.nickname_for_bot ?? "", template: notesKnown ? noteTemplate : undefined,
    });
  }, [fan, effectiveNickname, effectiveNotes, notesKnown, noteTemplate]);

  // While the media lightbox is open it owns Esc: no listener here, so one Esc closes one layer
  useEffect(() => {
    if (!open || pinned || lightbox) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (window.matchMedia("(min-width: 1024px)").matches) return;
      onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose, pinned, lightbox]);
  const overlayRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLElement>(null);
  const backdropRef = useRef<HTMLDivElement>(null);
  useSwipe(overlayRef, {
    enabled: open && !pinned && !lightbox, dir: "right", onSwipe: onClose, sheet: { panel: panelRef, backdrop: backdropRef },
  });
  useExitGhost(open && !pinned, overlayRef);

  useEffect(() => {
    if (!open) return;
    return enqueueIdleChunks([salesViewMod, creatorNotesMod, profileCardMod, personaClaimsMod], 2);
  }, [open]);

  const salesUi = useLazyModule(salesViewMod, tab === "sales" || lightbox != null);
  const notesUi = useLazyModule(creatorNotesMod, tab === "notes");
  const [listsFor, setListsFor] = useState<string | null>(null);
  const listsOpen = listsFor === fanKey;
  const listsUi = useLazyModule(saveToListsMod, listsOpen);
  const [listDrop, dispatchListDrop] = useReducer(listDropReducer, INITIAL_LIST_DROP);
  const [notesGearFor, setNotesGearFor] = useState<string | null>(null);
  const notesGearOpen = notesGearFor === fanKey && noteTemplate !== undefined;
  const notesGearUi = useLazyModule(editDefaultNotesMod, notesGearOpen);
  const profileUi = useLazyModule(profileCardMod, tab === "notes" && blocks.notes.includes("aiProfile"));
  const personaUi = useLazyModule(personaClaimsMod, tab === "notes" && blocks.notes.includes("personaClaims"));

  if (!open) return null;

  const displayName = fanName([...fanSources(chat.withUser, profile, fan), { name }], fanId);

  // OF signs CDN URLs for the account's egress IP: go through the relay's /img
  const avatar = proxyImage(chat.withUser.avatar || fan?.avatar_url, accountId, null, thumbWidth(48), "cover") || null;

  const sub = ofUserQ.data?.subscribedOnData;
  const subStatus = interpretSubStatus(
    sub?.status ?? fan?.subscription_status,
    sub?.expiredAt ?? null,
  );
  const fanLists = (ofUserQ.data?.listsStates ?? []).filter((l) => l.hasUser && l.name);
  const dropList = (id: string, listName: string) => {
    if (listDrop.fanKey === fanKey && listDrop.pending[id]) return;
    const key = fanKey;
    dispatchListDrop({ type: "start", fanKey: key, id });
    relay.delete(`/api/of/v2/lists/${encodeURIComponent(id)}/users/${encodeURIComponent(String(fanId))}`, { accountId }).then(
      () => {
        dispatchListDrop({ type: "done", fanKey: key, id });
        void afterChatWrite(qc, accountId);
        applyListMembership(qc, accountId, fanId, id, listName, false);
      },
      (e) => dispatchListDrop({ type: "failed", fanKey: key, id, name: listName, message: writeError(e) }),
    );
  };
  // Largest wins: OF's totalSumm briefly reads 0; the recent and stored fallbacks keep known spend showing; insights carries Fanvue's banked total, fresher than the 24 h fan record. With ledger net it is OF net vs ledger net only: stored and recent are gross.
  const { cents: spendCents, last: ledgerLast, net: spendNet } = drawerSpend(spendFromLedger, {
    ofTotalDollars: sub?.totalSumm,
    recentCents: recentSpend,
    storedCents: Math.max(storedSpendCents(fan), heldCents ?? 0),
    insightsCents: insights?.total_spend_cents,
    recentLast: null,
    ledgerLast: ledgerEntry?.last_purchase_at,
    ledgerNetCents: fan?.lifetime_net_cents,
  });
  const handle = chat.withUser.username || listHandle || fan?.of_username;
  const summ = ppvHistoryQ.data?.summary;
  const spendText = spendFromLedger ? (spendCents ? fmtPrice(spendCents) : "—") : totalSpendText(spendCents, summ, currency, held);
  const lastSpend = summ?.last ?? null;
  const lastSpendAt = spendFromLedger ? ledgerLast : lastSpend?.at;
  const lastSpendDetail = spendDetail(lastSpend, currency, "amount");
  const highestSpend = summ?.highest ?? null;
  const tipAvg = tipAvgCents(summ);
  const mediaFailed = canMedia && allFailed;
  const { buyRate, priceRange } = salesSummary(recent);
  const priceRangeCurrency = recent?.currency ?? null;
  const chartLoading = defer || (canMedia && allMediaQ.isLoading) || ppvHistoryQ.isLoading;
  const olderPage = () => {
    if (canMedia && allHasMore && !allFetching) void allNextPage({ cancelRefetch: false });
  };
  const retryMedia = () => {
    if (allMediaQ.isFetchNextPageError) olderPage();
    else if (!allFetching) void allMediaQ.refetch();
  };
  const hasOlder = canMedia && !!allHasMore;
  const moreLedger = ledgerHasMore(ledgerItems, salesLimit);
  const ledgerFailed = ppvHistoryQ.isError && salesLimit > PPV_WINDOW;

  const card = (id: InsightsBlockId): BlockCard => {
    const i = blocks.shown.indexOf(id);
    const dragging = drag.draggingIndex;
    return {
      onDragStart: (e) => drag.onDragStart(e, i),
      onDragOver: (e) => { if (dragging !== null) drag.onDragOver(e, i); },
      onDrop: (e) => drag.onDrop(e, i),
      onDragEnd: drag.onDragEnd,
      onMove: (dir) => drag.onKeyboardMove(i, dir),
      dragging: dragging === i,
      over: dragging !== null && dragging !== i && drag.dragOverIndex === i,
    };
  };

  const insightsBlocks = fan ? ({
    spending: (
      <InsightsBlock
        card={card("spending")}
        title={BLOCK_TITLE.spending}
        lead={
          <>
            <dl className={cn(MP.insights.spendTop, "grid grid-cols-2")}>
              <div>
                <dt className={cn(MP.insights.spendLabel, "text-fg-dim")}>Total spend{spendNet && " (net)"}</dt>
                <dd className={MP.insights.spendBig}>{spendText}</dd>
              </div>
              <div className={cn(MP.insights.spendSplit, "border-border min-w-0")}>
                <dt className={cn(MP.insights.spendLabel, "text-fg-dim")}>Last spend</dt>
                <dd>
                  <span className={cn(MP.insights.spendSub, "block")}>{fmtRelTime(lastSpendAt)}</span>
                  {lastSpendDetail && (
                    <span className={cn(MP.insights.metricAvg, "block text-fg-dim truncate")}>{lastSpendDetail}</span>
                  )}
                </dd>
              </div>
            </dl>
            <hr className={RULE} />
          </>
        }
      >
        <InsightsRow
          term="PPV"
          value={
            <>
              <span className={MP.insights.metricValue}>{fmtSummDollars(spendFromLedger ? undefined : sub?.messagesSumm, summ?.messages_cents, currency)}</span> Total
              <br />
              <span className={cn(MP.insights.metricAvg, "text-fg-dim")}>{summ?.count ? money(summ.avg_cents, currency) : "-"} Avg</span>
            </>
          }
        />
        <InsightsRow
          term="Tip"
          value={
            <>
              <span className={MP.insights.metricValue}>{fmtSummDollars(spendFromLedger ? undefined : sub?.tipsSumm, summ?.tips_cents, currency)}</span> Total
              <br />
              <span className={cn(MP.insights.metricAvg, "text-fg-dim")}>{tipAvg != null ? money(tipAvg, currency) : "-"} Avg</span>
            </>
          }
        />
        <InsightsRow
          term="Highest spend"
          value={
            highestSpend?.cents != null ? (
              <>
                <span className={MP.insights.metricValue}>{money(highestSpend.cents, currency)}</span>
                <br />
                <span className={cn(MP.insights.metricAvg, "text-fg-dim")}>{spendDetail(highestSpend, currency, "date")}</span>
              </>
            ) : "—"
          }
        />
      </InsightsBlock>
    ),
    org: (
      <InsightsBlock title={BLOCK_TITLE.org} card={card("org")} trail={<PartialCells cells={insights?.failedCells} className="text-xs" />}>
        <InsightsRow
          term={<>Spending power<InfoIcon title="This fan's spend over the last 30 days on all your creators, ranked against every fan who spent" /></>}
          value={<Badge>{insights?.spending_power?.label ?? "—"}</Badge>}
        />
        <InsightsRow
          term="Chargeback risk"
          value={
            <span title={insights?.chargeback_risk?.pct != null ? `${insights.chargeback_risk.pct}% of his payments on your creators were charged back or refunded` : undefined}>
              <Badge>{insights?.chargeback_risk?.label ?? "—"}</Badge>
            </span>
          }
        />
      </InsightsBlock>
    ),
    subscription: (
      <InsightsBlock title={BLOCK_TITLE.subscription} card={card("subscription")}>
        <InsightsRow
          term="Status"
          value={<span className={toneClass(subStatus.tone)}>{subStatus.expired ? `Expired: ${fmtChartDate(sub?.expiredAt ?? null)}` : subStatus.short}</span>}
        />
        <InsightsRow
          term="Cost"
          value={typeof sub?.price === "number" ? (sub.price ? `${fmtPrice(Math.round(sub.price * 100))}/month` : "free") : "—"}
        />
        <InsightsRow term="Duration" value={sub?.duration || "—"} />
        <InsightsRow term="Auto-renewal" value={autoRenewal(subStatus)} />
      </InsightsBlock>
    ),
    profile: (
      <InsightsBlock
        card={card("profile")}
        key={`nickname-${nicknameAsked}`}
        title={BLOCK_TITLE.profile}
        trail={
          <>
            <hr className={RULE} />
            <dl>
              <InsightsRow
                term={<label htmlFor={`${uid}-salary`}>Salary</label>}
                value={
                  <span className={cn(MP.ours.FanDrawer.salary, "flex items-center justify-end")}>
                    {currencyPrefix && <span className="text-fg-dim">{currencyPrefix}</span>}
                    <BlurEdit
                      key={fan.salary ?? ""}
                      id={`${uid}-salary`}
                      saved={fan.salary ?? null}
                      placeholder="0"
                      onSave={(salary) => update.mutate({ salary })}
                    />
                    <select
                      id={`${uid}-salary-frequency`}
                      aria-label="Salary frequency"
                      value={fan.salary_frequency ?? ""}
                      onChange={(e) => update.mutate({
                        salary_frequency: SALARY_FREQUENCIES.find((f) => f.value === e.target.value)?.value ?? null,
                      })}
                      className={cn(INLINE_EDIT, "flex-none max-w-full appearance-none cursor-pointer [text-align-last:right] supports-[appearance:base-select]:[appearance:base-select] [&::picker-icon]:hidden")}
                    >
                      <option value="" disabled hidden>Monthly</option>
                      {SALARY_FREQUENCIES.map((f) => (
                        <option key={f.value} value={f.value}>{f.label}</option>
                      ))}
                    </select>
                  </span>
                }
              />
              <InsightsRow
                term={<label htmlFor={`${uid}-last-pay-date`}>Last pay date</label>}
                value={
                  <BlurEdit
                    key={fan.last_pay_date ?? ""}
                    id={`${uid}-last-pay-date`}
                    type="date"
                    placeholder="Select date"
                    saved={fan.last_pay_date ?? null}
                    onSave={(last_pay_date) => update.mutate({ last_pay_date })}
                  />
                }
              />
            </dl>
          </>
        }
      >
        <InsightsRow
          term={
            <>
              <label htmlFor={`${uid}-nickname`}>Nickname</label>
              <InfoIcon title={`Synced with ${site}. Saving updates ${site}'s per-fan custom name and our local mirror.`} />
            </>
          }
          value={
            <NickEdit fieldId={`${uid}-nickname`}>
              <input
                ref={nicknameRef}
                id={`${uid}-nickname`}
                type="text"
                value={form.nick}
                maxLength={platformRow(platform)?.nicknameMax}
                onChange={(e) => dispatch({ type: "edit", field: "nick", value: e.target.value })}
                onFocus={refreshBeforeEdit}
                onBlur={() => {
                  const patch = nickPatch(form.nick, effectiveNickname);
                  if (!patch) return;
                  dispatch({ type: "clearError" });
                  update.mutate(patch);
                  void writeOFCustomName(accountId, fanId, patch.custom_nickname ?? "").catch((err) => {
                    console.warn("[fan-drawer] OF custom-name write failed", err);
                    dispatch({ type: "ofWriteFailed", field: "nick", site });
                  });
                }}
                placeholder={chat.withUser.name ?? fan.of_display_name ?? ""}
                className={INLINE_EDIT}
              />
            </NickEdit>
          }
        />
        {/* OF has no birthday field: ours, "MM-DD", read by Smart Messages' Birthday Trigger. */}
        <InsightsRow
          term={<label htmlFor={`${uid}-birthday`}>Birthday</label>}
          value={
            <BlurEdit
              key={fan.birthday ?? ""}
              id={`${uid}-birthday`}
              type="date"
              saved={birthdayField(fan.birthday ?? null)}
              placeholder="Select date"
              title="Smart Messages' Birthday Trigger greets the fan on this day"
              onSave={(day) => update.mutate({ birthday: birthdayFromField(day) })}
            />
          }
        />
        <InsightsRow
          term={
            <svg aria-hidden viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7"
                 className={cn(MP.insights.locationIcon, "shrink-0")}>
              <path d="M12 21s7-5.2 7-11a7 7 0 1 0-14 0c0 5.8 7 11 7 11z" /><circle cx="12" cy="10" r="2.4" />
            </svg>
          }
          value={
            <span role="group" aria-label="Location" className={cn(MP.insights.location, "flex min-w-0 border-border")}>
              {[fan.home_city, fan.home_country].filter(Boolean).join(", ") || "Unknown"}
            </span>
          }
        />
        <InsightsRow term="Local time" value={<LocalTime zone={fan.local_timezone ?? null} />} />
        {/* FanRecord.source is a relationship class, not how the Fan was acquired. */}
        <InsightsRow term="Source" value="Unknown" />
      </InsightsBlock>
    ),
    lists: (
      <>
      <InsightsBlock
        card={card("lists")}
        title={BLOCK_TITLE.lists}
        onSettings={() => setListsFor(fanKey)}
        trail={
          fanLists.length ? (
            <>
              <ul className="flex flex-wrap gap-1">
                {fanLists.map((l) => {
                  const id = String(l.id);
                  const locked = rowLocked(l);
                  const pending = listDrop.fanKey === fanKey && !!listDrop.pending[id];
                  return (
                    <li
                      key={l.id}
                      aria-busy={pending || undefined}
                      className={cn(MP.ours.FanDrawer.listChip, "bg-bg-elev-1 border-border", !locked && "group relative inline-flex items-center", pending && "opacity-50")}
                    >
                      {l.name}
                      {!locked && (
                        <button
                          type="button"
                          disabled={pending}
                          aria-label={`Remove from ${l.name}`}
                          title={`Remove from ${l.name}`}
                          onClick={() => dropList(id, l.name!)}
                          className={cn(
                            "grid h-3.5 w-3.5 place-items-center rounded-full bg-bg-elev-1 text-fg-dim hover:text-err focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-accent",
                            "absolute right-0.5 top-1/2 -translate-y-1/2",
                            "opacity-0 pointer-events-none transition-opacity",
                            "group-hover:opacity-100 group-hover:pointer-events-auto group-focus-within:opacity-100 group-focus-within:pointer-events-auto",
                            "[@media(hover:none)]:static [@media(hover:none)]:translate-y-0 [@media(hover:none)]:ml-1 [@media(hover:none)]:opacity-100 [@media(hover:none)]:pointer-events-auto",
                            "disabled:cursor-not-allowed",
                          )}
                        >
                          <X className="h-2.5 w-2.5" aria-hidden />
                        </button>
                      )}
                    </li>
                  );
                })}
              </ul>
              {listDrop.fanKey === fanKey && listDrop.error && (
                <p role="alert" className="mt-1 text-xs text-err">{listDrop.error}</p>
              )}
            </>
          ) : (
            <p className={MP.insights.metricPlain}>—</p>
          )
        }
      />
      {listsOpen && listsUi && (
        <listsUi.SaveToListsModal accountId={accountId} fanId={fanId} onClose={() => setListsFor(null)} />
      )}
      </>
    ),
    notes: (
      <>
      <InsightsBlock
        card={card("notes")}
        key={`notes-${notesAsked}`}
        title={BLOCK_TITLE.notes}
        onSettings={ownerSession && noteTemplate !== undefined ? () => setNotesGearFor(fanKey) : undefined}
        trail={
          <textarea
            ref={notesRef}
            aria-label="Fan notes"
            title={`Synced with ${site}'s private note. Anything the AI should know later goes here.`}
            value={form.notes}
            onChange={(e) => dispatch({ type: "edit", field: "notes", value: e.target.value })}
            onFocus={refreshBeforeEdit}
            onBlur={() => {
              const patch = notesPatch(form.notes, effectiveNotes, form.applied.notes);
              if (!patch) return;
              dispatch({ type: "clearError" });
              update.mutate(patch);
              void writeOFNotice(accountId, fanId, form.notes).catch((err) => {
                console.warn("[fan-drawer] OF notice write failed", err);
                dispatch({ type: "ofWriteFailed", field: "notes", site, code: errorCode(err) ?? undefined });
              });
            }}
            placeholder={`loves bondage, German, paid ${currencyPrefix}500 last week…`}
            className={cn(MP.insights.note, "block w-full bg-bg border-border focus:outline-none focus:border-accent resize-y")}
          />
        }
      />
      {notesGearOpen && noteLayout && notesGearUi && (
        <notesGearUi.EditDefaultNotesModal key={fanKey} initial={noteLayout.template} aiLabels={noteLayout.aiLabels}
          onClose={() => setNotesGearFor(null)} />
      )}
      </>
    ),
    fan: (
      <InsightsBlock
        card={card("fan")}
        title={BLOCK_TITLE.fan}
        trail={
          <div title={extraTitle("Fan identity")} className="flex items-start gap-3">
            <div className="relative shrink-0">
              <div className="w-12 h-12 rounded-full bg-bg-elev-1 overflow-hidden grid place-items-center">
                {avatar ? (
                  <img
                    src={avatar}
                    alt=""
                    loading="lazy"
                    decoding="async"
                    className="w-full h-full object-cover"
                  />
                ) : (
                  <span className="text-base">
                    {displayName.slice(0, 1).toUpperCase()}
                  </span>
                )}
              </div>
              <FanOnlineDot accountId={accountId} fanId={fanId} row={chat} profile={ofUserQ.data} />
            </div>
            <div className="min-w-0 flex-1">
              <div className="text-sm font-semibold truncate">{displayName}</div>
              {handle && (
                <div className={cn(MP.ours.FanDrawer.extrasHandle, "text-fg-dim truncate")}>@{handle}</div>
              )}
              <div className={cn(MP.ours.FanDrawer.extrasMeta, "text-fg-dim")}>
                {accountLabel}{platformRow(platform)?.aliasFanIds ? null : ` · id ${fanId}`}
              </div>
            </div>
          </div>
        }
      />
    ),
    massExclude: (
      <InsightsBlock
        card={card("massExclude")}
        title={BLOCK_TITLE.massExclude}
        trail={
          <MassExcludeToggle accountId={accountId} fanId={fanId}
            title="MASSdmEXCLUDE" hint="Never include in any mass send." />
        }
      />
    ),
    unsoldPpvs: (
      <InsightsBlock
        card={card("unsoldPpvs")}
        title={BLOCK_TITLE.unsoldPpvs}
        trail={
          <UnsoldPpvsSection
            items={unsoldPpvs}
            loading={allMediaQ.isLoading || allMediaQ.isPlaceholderData}
            failed={!!mediaFailed}
            onRetry={retryMedia}
            accountId={accountId}
            currency={currency}
            digits={digits}
            onComposeWith={onComposeWith}
          />
        }
      />
    ),
    fanExtras: (
      <InsightsBlock card={card("fanExtras")} title={BLOCK_TITLE.fanExtras}>
        {inboxGroup != null && (
          <InsightsRow
            term="Split inbox"
            value={<span data-inbox-group={inboxGroup}><Badge>Inbox {inboxGroup}</Badge></span>}
          />
        )}
        <InsightsRow
          term={
            <>
              <label htmlFor={`${uid}-bot-nickname`}>Nickname for bot</label>
              <InfoIcon title="Name the AI and {name} use. Empty = taken from Nickname." />
            </>
          }
          value={
            <NickEdit fieldId={`${uid}-bot-nickname`}>
              <input
                id={`${uid}-bot-nickname`}
                data-testid="fan-bot-nickname"
                type="text"
                value={form.bot}
                onChange={(e) => dispatch({ type: "edit", field: "bot", value: e.target.value })}
                onBlur={() => {
                  const patch = botPatch(form.bot, fan.nickname_for_bot ?? "", effectiveNickname,
                    platform, ofUserQ.isSuccess);
                  if (!patch) return;
                  dispatch({ type: "clearError" });
                  update.mutate(patch, {
                    onSuccess: (next) => {
                      const name = ofNickToPush(patch, next.custom_nickname);
                      if (!name) return;
                      void writeOFCustomName(accountId, fanId, name).catch((err) => {
                        console.warn("[fan-drawer] OF custom-name write failed", err);
                        dispatch({ type: "ofWriteFailed", field: "nick" });
                      });
                    },
                  });
                }}
                placeholder={fan.script_name ?? ""}
                className={INLINE_EDIT}
              />
            </NickEdit>
          }
        />
        <InsightsRow
          term={<label htmlFor={`${uid}-tags`} title="Comma-separated. Saves on blur.">Tags</label>}
          value={
            <NickEdit fieldId={`${uid}-tags`}>
              <input
                id={`${uid}-tags`}
                type="text"
                value={form.tags}
                onChange={(e) => dispatch({ type: "edit", field: "tags", value: e.target.value })}
                onBlur={() => {
                  const patch = tagsPatch(form.tags, fan.tags ?? []);
                  if (patch) update.mutate(patch);
                }}
                placeholder="whale, EU, kink:feet"
                className={INLINE_EDIT}
              />
            </NickEdit>
          }
        />
        <InsightsRow
          term={
            <label htmlFor={`${uid}-language`} title={languageHint(fan.language, fan.language_source)}>
              Language
            </label>
          }
          value={
            <NickEdit fieldId={`${uid}-language`}>
              <select
                id={`${uid}-language`}
                value={fan.language ?? ""}
                onChange={(e) => update.mutate({ language: e.target.value })}
                className={cn(INLINE_EDIT, "flex-none max-w-full appearance-none cursor-pointer [text-align-last:right] supports-[appearance:base-select]:[appearance:base-select] [&::picker-icon]:hidden")}
              >
                <option value="">Default (account)</option>
                {LANGUAGE_OPTIONS.map((l) => (
                  <option key={l.code} value={l.code}>{l.label}</option>
                ))}
              </select>
            </NickEdit>
          }
        />
        <InsightsRow
          term={<>Unbought streak<InfoIcon title="Manual PPVs sent in a row since the last one bought (excludes mass messages)" /></>}
          value={recent?.unbought_streak != null ? recent.unbought_streak : "—"}
        />
      </InsightsBlock>
    ),
    aiProfile: null,
    personaClaims: null,
  } satisfies Record<InsightsBlockId, React.ReactNode>) : null;

  const panel = (
    <aside
      ref={panelRef}
      role={pinned ? undefined : "dialog"}
      aria-modal={pinned ? undefined : true}
      aria-label="Fan insights"
      data-mp-pane={pinned ? "insights" : undefined}
      className={
        pinned
          ? cn(MP.panes.insights, PINNED_INSIGHTS)
          : cn(MP.ours.FanDrawer.slideOver, MP.ours.FanDrawer.pullFill, "sheet-right bg-[var(--inf-insights,var(--color-panel))] border-[var(--inf-rule,var(--color-border))] shadow-2xl pointer-events-auto flex flex-col after:bg-[var(--inf-insights,var(--color-panel))]")
      }
    >
        <InsightsHead uid={uid} tab={tab} setTab={setTab} blocks={blocks} onClose={onClose}
                      addOpen={addOpen} setAddOpen={setAddOpen} addRef={addRef}
                      action={fan && tab === "sales" ? (
                        <IfButton variant="primary" className={MP.ours.FanDrawer.seeChart} aria-haspopup="dialog"
                                  onClick={() => setChartKey(fanKey)}>
                          See chart
                        </IfButton>
                      ) : tab === "notes" && notesUi && <notesUi.CreatorAvatar accountId={accountId} nickname={accountLabel} />} />

        <div
          role="tabpanel"
          aria-labelledby={`${uid}-tab-${tab}`}
          className={cn(MP.insights.body, "flex-1 min-h-0 overflow-y-auto flex flex-col")}
        >
          {fan && tab === "insights" && insightsBlocks && (
            <div className="flex flex-col gap-3">
              {blocks.shown.map((id) => <Fragment key={id}>{insightsBlocks[id]}</Fragment>)}
            </div>
          )}

          {fan && tab === "sales" && (
            <section aria-label="Sales" className="flex flex-col gap-3">
              <p className={cn(MP.insights.blockTitle, MP.insights.titleRow, "flex items-center")}>
                <span>
                  Buy rate: {buyRate ? (
                    <span title={`${buyRate.bought} of ${buyRate.all} manual PPVs bought`}>
                      {buyRate.bought}/{buyRate.all} ({buyRate.pct}%)
                    </span>
                  ) : "—"}
                </span>
                <InfoIcon title="% of manually sent PPV messages purchased" />
              </p>
              <dl className="grid grid-cols-2 gap-2">
                {([["Highest price", priceRange?.max], ["Lowest price", priceRange?.min]] as const).map(([term, cents]) => (
                  <div key={term} className={cn(MP.insights.block, "flex flex-col-reverse bg-[var(--inf-card,var(--color-bg-elev-1))] border-[var(--inf-card-border,var(--color-border))]")}>
                    <dt className={cn(MP.insights.metricKey, "text-fg-dim")}>{term}</dt>
                    <dd className={MP.insights.spendBig}>{cents != null ? money(cents, priceRangeCurrency) : "—"}</dd>
                  </div>
                ))}
              </dl>
              {salesUi && (
                <salesUi.PpvSalesSection
                  points={points}
                  currency={currency}
                  accountId={accountId}
                  fetching={allMediaQ.isFetching || chatMediaQ.isFetching}
                  updatedAt={allMediaQ.dataUpdatedAt}
                  canLoadMore={hasOlder || moreLedger || ledgerFailed}
                  loadMoreFailed={ledgerFailed}
                  loadingMore={allFetching || ppvHistoryQ.isFetching}
                  onLoadMore={() => {
                    if (ledgerFailed) {
                      void ppvHistoryQ.refetch();
                      return;
                    }
                    if (moreLedger) setSalesLimit(Math.min(salesLimit + PPV_WINDOW, PPV_LEDGER_MAX));
                    olderPage();
                  }}
                  onRefresh={canMedia ? refreshChatMedia : undefined}
                  onOpenMedia={setLightbox}
                  onComposeWith={onComposeWith}
                />
              )}
            </section>
          )}

          {fan && tab === "notes" && (
            <>
              {notesUi && <notesUi.CreatorNotes accountId={accountId} readOnly={!ownerSession} />}
              {profileUi && blocks.notes.includes("aiProfile") && <profileUi.ProfileCard fan={fan} />}
              {personaUi && blocks.notes.includes("personaClaims") && (
                <div title={extraTitle("Persona claims")}>
                  <personaUi.PersonaClaims accountId={accountId} fan={fan}
                                 onSave={(patch) => update.mutate(patch)} />
                </div>
              )}
            </>
          )}

          {isLoading && (
            <div className="text-xs text-fg-dim">Loading fan profile…</div>
          )}
          {fan && update.error && (
            <div className="text-err text-xs">
              {(update.error as Error).message || "save failed"}
            </div>
          )}
          {fan && form.ofWriteError && (
            <div className="text-err text-xs">{form.ofWriteError}</div>
          )}
        </div>

        <div role="tablist" aria-label="Fan insights tabs" className={cn(MP.insights.tabs, "flex shrink-0")}>
          {INSIGHTS_TABS.map((t) => (
            <button
              key={t}
              type="button"
              role="tab"
              id={`${uid}-tab-${t}`}
              data-track={t === "sales" ? "drawer-tab-sales" : t === "notes" ? "drawer-tab-notes" : "drawer-tab-insights"}
              aria-selected={tab === t}
              title={TAB_HINT[t]}
              onPointerEnter={() => {
                if (t === "sales") { preloadQuietly(salesViewMod); warmSales(); }
                else if (t === "notes") { preloadQuietly(creatorNotesMod); preloadQuietly(profileCardMod); preloadQuietly(personaClaimsMod); }
              }}
              onFocus={() => {
                if (t === "sales") { preloadQuietly(salesViewMod); warmSales(); }
                else if (t === "notes") { preloadQuietly(creatorNotesMod); preloadQuietly(profileCardMod); preloadQuietly(personaClaimsMod); }
              }}
              onPointerDown={() => {
                if (t === "sales") { preloadQuietly(salesViewMod); warmSales(); }
                else if (t === "notes") { preloadQuietly(creatorNotesMod); preloadQuietly(profileCardMod); preloadQuietly(personaClaimsMod); }
              }}
              onClick={() => setTab(t)}
              className={cn(
                MP.insights.tab,
                "flex-1 flex flex-col items-center",
                tab === t
                  ? "bg-[var(--inf-card,var(--color-bg-elev-1))] text-[var(--inf-insights-tab-on,var(--color-fg))]"
                  : "text-[var(--inf-insights-tab-off,var(--color-fg-dim))] hover:text-fg",
              )}
            >
              {TAB_ICON[t]}
              {TAB_LABEL[t]}
            </button>
          ))}
        </div>
        {fan && chartOpen && (
          <PpvChartModal keyboard={!lightbox} onClose={() => setChartKey(null)}>
            <PpvTimelineChart
              points={points}
              currency={currency}
              accountId={accountId}
              loading={chartLoading}
              failed={!!mediaFailed}
              onRetry={retryMedia}
              hasOlder={hasOlder}
              fetching={allFetching}
              onOpenMedia={setLightbox}
            />
          </PpvChartModal>
        )}
        {lightbox && salesUi && createPortal(<salesUi.MediaLightbox media={lightbox} onClose={() => setLightbox(null)} />, document.body)}
      </aside>
  );

  if (pinned) return panel;
  return (
    <div ref={overlayRef} className="absolute inset-0 z-30 flex pointer-events-none lg:hidden">
      <div ref={backdropRef} className="pop-backdrop flex-1 min-w-14 sm:min-w-0 bg-black/40 pointer-events-auto" onClick={onClose} />
      {panel}
    </div>
  );
});

// PUT /subscriptions/{id}: empty string clears the field on OF; X-Account-Id routes it to the right OFClient
function writeOFCustomName(accountId: string, fanId: FanId, name: string) {
  return relay.put(
    `/api/of/v2/subscriptions/${fanId}/custom-name`,
    { name },
    { accountId },
  );
}

function writeOFNotice(accountId: string, fanId: FanId, note: string) {
  return relay.put(
    `/api/of/v2/subscriptions/${fanId}/note`,
    { note },
    { accountId },
  );
}
