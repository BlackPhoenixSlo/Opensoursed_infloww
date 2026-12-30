"use client";


import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { cn } from "@/lib/utils";
import { enqueueIdleChunks } from "@/lib/idlePreload";
import { nowMs } from "@/lib/perfLog";
import { noteSendInput, noteSendTranslated, scriptsStepPainted } from "@/lib/sendPerf";
import { afterPaint } from "@/hooks/useVisibleWait";
import { PHONE } from "@/hooks/useIsDesktop";
import { MP } from "@/lib/messagesPro";
import { type VaultMedia } from "@/lib/relay";
import { accountPlatform } from "@/lib/platformTable";
import { shortPlatformName } from "@/lib/platform";
import { detailText, namesPlatform } from "@/lib/refusalDetail";
import { plainReason } from "@/lib/sendFailure";
import { type FanId } from "@/lib/fanId";
import { isImeComposing } from "@/lib/ime";
import { readChatDraft, readChatRich, writeChatDraft, writeChatRich } from "@/lib/chatDrafts";
import { syncFanVaultHistory, useFanVaultHistory } from "@/hooks/useFanVaultHistory";
import { scriptPickWarning } from "@/lib/messageScripts";
import { isUploadable, useComposerUploads } from "@/hooks/useComposerUploads";
import { useReorder } from "@/hooks/useReorder";
import { SCRIPT_SOURCE } from "@/lib/chatSlots";
import type { ScriptSendStep } from "@/lib/sendStash";
import { EXECUTOR_MAX_MINUTES, scriptSendBlock, type SendOutcome } from "@/hooks/useSendMessage";
import { useQueueKeys } from "@/hooks/useQueueKeys";
import { episodeComposerRefused, useUpdateEpisode } from "@/hooks/useUpdateEpisode";

import { EmojiPickerButton } from "./EmojiPickerButton";
import { EmojiFavouritesButton, QuickEmojiRow } from "./EmojiFavourites";
import { CopilotPicker } from "./CopilotPicker";
import { GifPickerButton } from "./GifPickerButton";
import { LazyTemplatePicker } from "./LazyTemplatePicker";
import type { PickedTemplate } from "./pickedTemplate";
import { fillName, fillNameText, hasScriptPlaceholder } from "./fillName";
import { isOfHtml, ofPreviewText } from "@/lib/ofRichText";
import { PLAIN_MODE, richMode } from "@/lib/ofRichMode";
import { cachedAccountRow, useRosterRef } from "@/hooks/useAccountRow";
import { useCanOrFallback, useCapability } from "@/hooks/useCan";
import { usePricePlatform } from "@/hooks/usePricePlatform";
import { capsPending, refusalOf, type Presentation } from "@/lib/capabilityPresentation";
import { TagCreatorsPicker, TaggedCreatorChips, type TaggedCreatorChoice } from "./TagCreatorsPicker";
import {
  EMPTY_DRAFT, PLACEHOLDER_REASON, afterRefusedSchedule, buildSendArgs, canBeFreePreview, canSend, composerDraft, draftRestorable, isEmptyDraft,
  composerView, isExpired, quickScriptInsertReason, sameIntent, sendBlocked, sendIntent, type FullDraft, type PendingScriptSend, type ScriptRecipient, type SendArgs, type SendIntent,
} from "./composerDraft";
import { gifPlan, scheduledToast } from "./composerSubmit";
import { ComposerButtonRow, ComposerToolbar } from "./ComposerToolbar";
import { OutboundTranslationStrip, outboundTranslationKey, translateForSend, useOutboundTranslation } from "./OutboundTranslation";
import { autoTarget, sendPlan, translateDocRuns, TRANSLATE_MAX, type OutboundSendStatus, type SubmitOpts } from "./outboundSend";
import { languageName, useSendTranslated } from "@/lib/fanLanguage";
import { useTranslateOnSend } from "@/lib/appliedSettings";
import { toLocalInput } from "./ppvField";
import {
  dismissRefusedOffer, dispatchRefusedOffers, isOfferHere, offerRefusedSchedule, readRefusedOffers, useRefusedOffers,
  type RefusedOffer,
} from "./refusedOffers";
import { dispatchAwaySends, isAwaySendHere, startAwaySend, useAwaySends, type AwaySend } from "./awaySends";
import { useBlobPreviews } from "./useBlobPreviews";
import { useScriptSuggestions } from "./useScriptSuggestions";
import { ScriptSourceError } from "./ScriptSourceError";
import {
  ComposerInput, ComposerSensitiveWarning, createDraftChannel, createSlashController, type ComposerInputHandle,
} from "./ComposerInput";
import { textSignal, type ComposerTextSignal } from "./composerSignal";
import { TimedMessagePopover, TimedReminderNotice } from "./TimedMessagePopover";
import { ReplyStrip, type QuotedReply } from "./ReplyStrip";
import { compileWords, matchSensitiveWords, useSensitiveWords } from "@/lib/sensitiveWords";
import { holdDraftExtras, holdStaleReload } from "@/lib/staleTab";
import { useStableHandler } from "@/hooks/useStableHandler";
import { ifConfirm } from "@/components/ui/ifConfirm";
import { priorSendQuestion, type PriorSend } from "./priorSend";
import { PriorSendBody } from "./PriorSendBody";
import { useLazyModule, useLazyModuleState } from "@/lib/lazyModule";
import { richTextEditorMod, vaultPickerMod } from "./chatChunks";
import { gifPickerStripMod, ppvSectionMod } from "./chatSurfaceChunks";

export type { SendArgs } from "./composerDraft";

const StepAction = SCRIPT_SOURCE?.StepAction ?? null;

export interface ComposerApi {
  applyTemplate(t: PickedTemplate): void;
}

export interface ComposerProps {
  accountId: string | null;
  fanId: FanId;
  fanSpokeLastAt?: string | null;
  fanName?: string | null;
  onSend: (args: SendArgs & { script?: ScriptSendStep }, opts?: { quote?: QuotedReply | null }) => void | Promise<SendOutcome | undefined | void>;
  disabled?: boolean;
  inflight?: number;
  placeholder?: string;
  canSend?: boolean;
  cannotSendReason?: string | null;
  quoted?: QuotedReply | null;
  onClearQuoted?: () => void;
  composerApiRef?: React.MutableRefObject<ComposerApi | null>;
  onAdvance?: (dir: 1 | -1) => void;
  onHoldChange?: (held: boolean) => void;
  enterAdvances?: boolean;
  afterSend?: (jump: boolean) => void;
  detectedLanguage?: string | null;
  detecting?: boolean;
  detectionFailed?: boolean;
  scriptName?: string | null;
  priorSend?: (text: string, target?: { accountId: string; fanId: FanId }) => PriorSend | null;
}



const IDLE: OutboundSendStatus = { kind: "idle" };
const mediaIdOf = (m: VaultMedia) => m.id;
const isOutSendError = (s: OutboundSendStatus): s is Extract<OutboundSendStatus, { draft: string }> =>
  s.kind === "failed" || s.kind === "too-long" || s.kind === "detect-failed";

export const Composer = memo(function Composer({
  accountId, fanId, fanSpokeLastAt = null, fanName = null, onSend, disabled, inflight = 0, placeholder,
  canSend: chatCanSend = true, cannotSendReason,
  quoted, onClearQuoted,
  composerApiRef, onAdvance, onHoldChange, enterAdvances, afterSend, detectedLanguage: detected = null, detecting = false, detectionFailed = false, scriptName = null,
  priorSend,
}: ComposerProps) {
  const site = shortPlatformName(usePricePlatform(accountId));
  const allowRich = useCanOrFallback(accountId, "rich_text");
  const lockCap = useCapability(accountId, "locked_text", { fallback: true });
  const tagCap = useCapability(accountId, "tagged_users", { fallback: true });
  const gifCap = useCapability(accountId, "gif_search", { fallback: true });
  const offReason = (p: Presentation) => refusalOf(p) ?? undefined;
  const mediaOff = offReason(useCapability(accountId, "media_files", { fallback: true }));
  const sendMediaCap = useCapability(accountId, "media_files");
  const sendMediaOff = capsPending(sendMediaCap) ? undefined : offReason(sendMediaCap);
  const [draft, act] = useReducer(composerDraft, null, () => {
    const rich = allowRich ? readChatRich(accountId, fanId) : null;
    return { ...EMPTY_DRAFT, rich, mode: richMode(PLAIN_MODE, { type: "loaded", formatted: !!rich, allowed: allowRich }) };
  });
  const [draftChannel] = useState(() => createDraftChannel(readChatDraft(accountId, fanId)));
  const [slashController] = useState(() => createSlashController(draftChannel));
  useEffect(() => slashController.attach(), [slashController]);
  const [signal, setSignal] = useState(() => textSignal(readChatDraft(accountId, fanId), null, draft.rich?.plain ?? null));
  const savedRich = useRef(draft.rich);
  // Never save while rich text is off (cold accounts cache): this mount never read the stored markup, so null would wipe it.
  useEffect(() => {
    if (!allowRich || draft.rich === savedRich.current) return;
    savedRich.current = draft.rich;
    writeChatRich(accountId, fanId, draft.rich);
  }, [allowRich, accountId, fanId, draft.rich]);
  const richHtml = signal.richMatches ? draft.rich?.html ?? null : null;
  const { price, priceOpen, lockedText, attached, scheduleOpen, scheduleAt, taggedCreators, pickedGifs } = draft;
  const [gifPickerWanted, setGifPickerOpen] = useState(false);
  const gifPickerOpen = gifPickerWanted && gifCap.mode === "show";
  const previews = useBlobPreviews(attached);
  const setTags = useStableHandler((tags: TaggedCreatorChoice[]) => act({ type: "setTags", tags }));
  const vaultOpenRef = useRef<((openedAt: number) => void) | null>(null);
  const attachedRef = useRef(attached);
  attachedRef.current = attached;
  const [sendToast, setSendToast] = useState<string | null>(null);
  const { offers: refusedOffers } = useRefusedOffers();
  const toastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const inputRef = useRef<ComposerInputHandle | null>(null);
  const wantRichFocusRef = useRef(false);
  const richOn = allowRich && draft.mode.rich;
  const focusInput = () => inputRef.current?.focus();
  const fanVaultQ = useFanVaultHistory(accountId, fanId);

  const scripts = useScriptSuggestions(accountId, fanId, fanSpokeLastAt);

  const uploads = useComposerUploads(accountId, (media) => act({ type: "uploaded", media }));
  const draftExtras = !draftRestorable(draft) || uploads.chips.length > 0;
  useEffect(() => (draftExtras ? holdDraftExtras() : undefined), [draftExtras]);
  const uploadDisabled = !!disabled || !accountId || !!mediaOff;
  const view = composerView(draft, {
    text: signal.hasTrimmed ? "x" : "",
    disabled, chatCanSend, uploading: uploads.uploading, uploadFailed: !!uploads.failed, now: Date.now(),
    uploadChips: uploads.chips.length, mediaOff: sendMediaOff,
  });
  const ppvLoad = useLazyModuleState(ppvSectionMod, view.ppvRowOpen, false);
  useEffect(() => enqueueIdleChunks([ppvSectionMod], 2), []);
  const ppvSection = ppvLoad.mod;
  const richEditorMod = useLazyModule(richTextEditorMod, richOn);
  useLayoutEffect(() => {
    if (richOn && richEditorMod && wantRichFocusRef.current) {
      wantRichFocusRef.current = false;
      inputRef.current?.focus();
    } else if (!richOn) {
      wantRichFocusRef.current = false;
    }
  }, [richOn, richEditorMod]);
  const gifStripMod = useLazyModule(gifPickerStripMod, gifPickerOpen);
  const outbound = useOutboundTranslation(accountId, fanId, draftChannel);
  const qc = useQueryClient();
  const roster = useRosterRef();
  const [sendTranslated] = useSendTranslated(accountId);
  const onSendAllowed = useTranslateOnSend(accountId);
  const automatic = autoTarget({
    on: sendTranslated, allowed: outbound.available && onSendAllowed, language: outbound.target ?? detected, detecting,
    failed: detectionFailed,
  });
  const { target } = automatic;
  const [outSend, setOutSend] = useState<OutboundSendStatus>(IDLE);
  if (outSend.kind === "detect-failed" && !automatic.failed) setOutSend(IDLE);
  const outSendErrorDraft = isOutSendError(outSend) ? outSend.draft : null;
  const { sends: awaySends } = useAwaySends();
  const awayTranslating = awaySends.some((s) => s.phase === "translating" && isAwaySendHere(s, accountId, fanId));
  const translating = outSend.kind === "translating" || awayTranslating;
  const readLive = () => {
    const curText = draftChannel.get();
    const curSendCtx = {
      text: curText, disabled, chatCanSend, uploading: uploads.uploading, uploadFailed: !!uploads.failed, now: Date.now(),
      mediaOff: sendMediaOff,
    };
    const curIntent = sendIntent(draft, {
      text: curText, allowRich, accountId, fanId, quoteId: quoted?.messageId, target,
      sendTranslated: sendTranslated && outbound.available && onSendAllowed,
      language: outbound.target ?? detected,
      uploadIds: uploads.chips.filter((chip) => chip.status === "uploading").map((chip) => chip.key),
      caps: { lockedText: lockCap.mode === "show", taggedUsers: tagCap.mode === "show" },
    });
    return {
      intent: curIntent,
      fullDraft: { text: curText, draft, uploadChips: uploads.chips.length },
      sendCtx: curSendCtx,
    };
  };
  const liveRef = useRef<(() => ReturnType<typeof readLive>) | null>(null);
  useLayoutEffect(() => {
    liveRef.current = readLive;
  });
  useLayoutEffect(() => () => { liveRef.current = null; }, []);
  useUpdateEpisode(accountId, fanId, () => {
    const live = liveRef.current?.();
    return live ? {
      text: live.fullDraft.text, price: live.intent.price, lockedText: live.intent.lockedText, ids: live.intent.mediaIds,
      previews: live.intent.previews, uploads: live.fullDraft.uploadChips, script: live.fullDraft.draft.script,
    } : { text: "" };
  });
  const scriptRecipient = useRef<ScriptRecipient | null>(null);
  useLayoutEffect(() => {
    scriptRecipient.current = { accountId, fanId };
    return () => { scriptRecipient.current = null; };
  }, [accountId, fanId]);
  const sensitiveWords = useSensitiveWords(accountId).data?.words;
  const compiledWords = useMemo(() => compileWords(sensitiveWords ?? []), [sensitiveWords]);

  const reorderAttached = useCallback((next: VaultMedia[]) => act({ type: "reorder", attached: next }), [act]);
  const reorder = useReorder(attached, reorderAttached, mediaIdOf);
  const blocked = !chatCanSend;
  const queue = useQueueKeys({ accountId, fanId, held: view.held, onAdvance, onHoldChange, enterAdvances });

  function showToast(msg: string, opts: { ms?: number } = {}) {
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    setSendToast(msg);
    toastTimerRef.current = setTimeout(() => setSendToast(null), opts.ms ?? 6000);
  }

  function putBack(fd: FullDraft) {
    inputRef.current?.setText(fd.text);
    act({ type: "restore", snapshot: fd.draft });
  }

  function restoreOffer(offer: RefusedOffer) {
    putBack(offer);
    dispatchRefusedOffers({ type: "removed", id: offer.id });
  }

  function dismissOffer(offer: RefusedOffer) {
    previews.forget(dismissRefusedOffer(offer, attached.map((m) => m._localPreview)));
  }

  useEffect(() => () => {
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
  }, []);

  const wasAwayTranslating = useRef(false);
  const awaySendEnded = useStableHandler(() => {
    if (draftChannel.get() && !readChatDraft(accountId, fanId)) emptyComposer("sent");
  });
  useEffect(() => {
    if (awayTranslating) wasAwayTranslating.current = true;
    else if (wasAwayTranslating.current) {
      wasAwayTranslating.current = false;
      awaySendEnded();
    }
  }, [awayTranslating, awaySendEnded]);

  const stillDrafted = (sentText: string) =>
    readChatDraft(accountId, fanId).trim() === sentText.trim() &&
    (!allowRich || (readChatRich(accountId, fanId)?.html ?? null) === (draft.rich?.html ?? null));

  async function submit(...args: Parameters<typeof planSend>) {
    const release = holdStaleReload();
    try {
      return await planSend(...args);
    } finally {
      release();
    }
  }

  const confirmingRef = useRef(false);

  async function confirmPriorSend(prior: PriorSend, intent: SendIntent): Promise<boolean> {
    confirmingRef.current = true;
    try {
      const again = await ifConfirm(priorSendQuestion(prior), {
        body: <PriorSendBody prior={prior} />, confirmLabel: "Send anyway", focusCancel: true,
      });
      if (!again) return false;
      const live = liveRef.current?.() ?? null;
      if (!live || !sameIntent(live.intent, intent)) {
        showToast("Draft changed — nothing sent");
        return false;
      }
      return true;
    } finally {
      confirmingRef.current = false;
    }
  }

  async function planSend(opts?: SubmitOpts, preview?: { kind: "preview"; text: string }, inputTs?: number) {
    if (translating) return false;
    if (confirmingRef.current) return;
    let clickedAt = nowMs();
    const submitQuote = quoted ?? null;
    const { intent, fullDraft: { text: curText }, sendCtx } = readLive();
    const body = (preview?.text ?? curText).trim();
    if (!preview && !opts?.english && outSend.kind === "failed" && outSend.draft === body &&
        outSend.intent.target !== null && target === null) {
      showToast("Draft changed — nothing sent");
      return;
    }
    const now = Date.now();
    if (!canSend(draft, { ...sendCtx, text: body, now })) {
      const why = sendBlocked(draft, { ...sendCtx, text: body, now });
      if (why && why.kind !== "media_off") episodeComposerRefused(why.kind, accountId, fanId);
      return false;
    }
    const plan = sendPlan({
      ...(preview ? { target: null, detecting: false, failed: false } : automatic),
      text: body, opts,
    });
    if (plan.kind === "wait") {
      showToast("Detecting the fan’s language. Try again shortly or pick a language in the translation strip.");
      return;
    }
    if (plan.kind === "detect-failed") return setOutSend({ kind: "detect-failed", draft: body, opts: opts ?? {} });
    if (outSend.kind === "failed" || outSend.kind === "detect-failed") setOutSend(IDLE);
    const args = buildSendArgs(draft, {
      text: body, delayMinutes: opts?.delayMinutes, now, plainOnly: !allowRich || !!preview,
      caps: { lockedText: lockCap.mode === "show", taggedUsers: tagCap.mode === "show" },
    });
    if (hasScriptPlaceholder(args.text)) {
      showToast(PLACEHOLDER_REASON);
      return;
    }
    if (plan.kind === "blocked") return setOutSend({ kind: "too-long", draft: body, opts: opts ?? {} });
    let checkedPrior = false;
    if (plan.kind !== "translate") {
      const prior = priorSend?.(body);
      if (prior) {
        if (!(await confirmPriorSend(prior, intent))) return;
        checkedPrior = true;
        clickedAt = nowMs();
        inputTs = undefined;
      }
    }
    if (!args.scheduledAt) {
      args.clickedAt = clickedAt;
      noteSendInput(clickedAt, inputTs);
    }
    if (plan.kind === "translate") {
      setOutSend({ kind: "translating" });
      const awayId = startAwaySend({ accountId, fanId, fanName });
      const offerEpoch = readRefusedOffers().epoch;
      let translated: string | null = null;
      const translateAt = nowMs();
      try {
        const translate = (texts: string[]) => translateForSend(qc, accountId, plan.target, texts);
        translated = args.text === body ? (await translate([body]))[0] : await translateDocRuns(args.text, translate);
      } catch {
        translated = null;
      }
      const translateMs = nowMs() - translateAt;
      if (translated) noteSendTranslated(args.clickedAt, translateMs);
      const live = liveRef.current?.() ?? null;
      if (!live || live.intent.accountId !== intent.accountId || live.intent.fanId !== intent.fanId) {
        if (live) setOutSend(IDLE);
        const why = intent.uploadIds.length > 0 ? "an upload was still running"
          : isExpired(args, Date.now()) ? "the scheduled time passed" : null;
        if (!translated || why) {
          return void dispatchAwaySends({ type: "failed", id: awayId, why: why ?? "the translation failed" });
        }
        if (!stillDrafted(curText)) return void dispatchAwaySends({ type: "ended", id: awayId });
        if (accountId && priorSend?.(translated, { accountId, fanId })) {
          const hasExtras = draft.price !== "" || draft.lockedText || draft.attached.length > 0 || draft.pickedGifs.length > 0 || draft.scheduleOpen;
          if (hasExtras) {
            writeChatDraft(accountId, fanId, "");
            writeChatRich(accountId, fanId, null);
            previews.markSent(draft.attached);
            previews.forget(offerRefusedSchedule({ text: curText, draft, accountId, fanId, fanName, why: "already sent to this fan", kind: "send" }, offerEpoch, []));
            return void dispatchAwaySends({ type: "ended", id: awayId });
          }
          return void dispatchAwaySends({ type: "failed", id: awayId, why: "already sent to this fan" });
        }
        args.text = translated;
        return deliver(args, opts, awayId, curText, { quote: submitQuote });
      }
      dispatchAwaySends({ type: "ended", id: awayId });
      if (!sameIntent(live.intent, intent)) {
        setOutSend(IDLE);
        showToast("Draft changed — nothing sent");
        return;
      }
      if (!translated) return setOutSend({ kind: "failed", draft: body, opts: opts ?? {}, intent });
      args.text = translated;
      setOutSend(IDLE);
      const prior = priorSend?.(translated);
      if (prior) {
        if (!(await confirmPriorSend(prior, intent))) return;
        checkedPrior = true;
        if (!args.scheduledAt) {
          args.clickedAt = nowMs();
          noteSendTranslated(args.clickedAt, translateMs);
        }
      }
    }
    setOutSend(IDLE);
    if (isExpired(args, Date.now())) {
      showToast("Scheduled time passed — nothing sent");
      return;
    }
    const live = liveRef.current?.() ?? null;
    if ((plan.kind === "translate" || checkedPrior) && live &&
        !canSend(live.fullDraft.draft, { ...live.sendCtx, text: preview ? body : live.fullDraft.text.trim(), now: Date.now() })) {
      showToast("Sending is unavailable — nothing sent");
      return;
    }
    await deliver(args, opts, undefined, curText);
  }

  async function deliver(
    args: SendArgs,
    opts?: SubmitOpts,
    awayId?: number,
    sentText = draftChannel.get(),
    sendOpts?: { quote?: QuotedReply | null },
  ) {
    const away = awayId !== undefined;
    const script = draft.script ?? undefined;
    const block = scriptSendBlock(accountId, fanId, script);
    if (block?.reason) {
      if (away) dispatchAwaySends({ type: "failed", id: awayId, why: block.reason });
      else showToast(block.reason);
      return;
    }
    const { trailing: trailingGifs } = gifPlan(pickedGifs);
    const refused: FullDraft = { text: sentText, draft };
    const epoch = readRefusedOffers().epoch;
    previews.markSent(draft.attached);
    if (!args.scheduledAt) {
      const pending = uploads.handOff();
      if (pending.length > 0) args.uploads = pending;
    }
    const payload = script ? { ...args, script } : args;
    const sending = (async () => (sendOpts ? onSend(payload, sendOpts) : onSend(payload)))();
    const release = holdStaleReload();
    void sending.then((s) => s?.settled).catch(() => {}).finally(release);
    if (away) {
      if (accountId && stillDrafted(sentText)) {
        writeChatDraft(accountId, fanId, "");
        writeChatRich(accountId, fanId, null);
      }
      dispatchAwaySends({ type: "ended", id: awayId });
    } else {
      emptyComposer("sent");
      focusInput();
      const go = opts?.next === "advance" ? () => onAdvance?.(1)
        : opts?.next === "jump" && afterSend ? () => afterSend(true) : undefined;
      try {
        if (go) queue.advanceAfter(sending, !!args.scheduledAt, go);
        else afterSend?.(false);
      } catch (err) {
        console.error(err);
      }
    }
    void scripts.afterSend(refused.draft.script, sending, refused.draft.stepDraft);
    let sent: SendOutcome | undefined | void;
    try {
      sent = await sending;
    } catch (err) {
      // An immediate send carries its failure on the red bubble (with retry); only scheduled paths reject here.
      if (!args.scheduledAt) throw err;
      const row = accountId ? cachedAccountRow(qc, roster(), accountId) : null;
      const platform = row ? accountPlatform(row) : null;
      const detail = namesPlatform(platform) ? detailText(err, platform) : null;
      const why = plainReason(detail ?? (err instanceof Error && err.message ? err.message : undefined)) ?? "unknown error";
      const curLive = liveRef.current?.() ?? null;
      if (!away && afterRefusedSchedule(curLive?.fullDraft ?? null) === "restore") {
        putBack(refused);
        showToast(`⚠ Not scheduled — ${why}`);
      } else {
        const shown = (away ? null : curLive)?.fullDraft.draft.attached.map((m) => m._localPreview) ?? [];
        previews.forget(offerRefusedSchedule({ ...refused, accountId, fanId, fanName, why }, epoch, shown));
      }
      return;
    }
    if (args.scheduledAt && !away) showToast(scheduledToast(args.scheduledAt, Date.now(), EXECUTOR_MAX_MINUTES));
    if (!trailingGifs.length) return;
    const sendGifs = async () => {
      const release = holdStaleReload();
      try {
        for (const g of trailingGifs) await onSend({ text: "", giphyId: g.id }, { quote: null });
      } finally {
        release();
      }
    };
    if (args.uploads && sent) {
      void sent.settled.then((ended) => (ended.sent ? sendGifs() : undefined));
    } else {
      await sendGifs();
    }
  }

  useEffect(() => {
    const coarse = typeof window !== "undefined" && !!window.matchMedia?.("(pointer: coarse)")?.matches;
    const fine = typeof window !== "undefined" && !!window.matchMedia?.("(pointer: fine)")?.matches;
    const phone = typeof window !== "undefined" && !!window.matchMedia?.(PHONE)?.matches;
    const skipAutoFocus = coarse || (phone && !fine);
    if (!skipAutoFocus) focusInput();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per mount
  }, []);

  function onKeyDown(e: React.KeyboardEvent<HTMLElement>) {
    // An IME's Enter picks its candidate: no key here sends or moves on.
    if (isImeComposing(e)) return;
    if (e.key === "Enter" && ((!e.shiftKey && slashController.get() !== null) || (e.repeat && (!e.shiftKey || e.ctrlKey || e.metaKey)))) {
      e.preventDefault();
      return;
    }
    const advance = queue.isAdvanceKey(e);
    if (outboundTranslationKey(e, outbound, editText, (t) => sendTranslation(t, advance, e.timeStamp))) return;
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit({ next: advance ? "advance" : e.altKey && !e.ctrlKey && !e.metaKey ? "jump" : undefined }, undefined, e.timeStamp);
    }
    queue.arrowKey(e, draftChannel.get() === "" && !quoted);
  }

  function sendTranslation(translated: string, advance = false, inputTs?: number) {
    submit({ next: advance ? "advance" : undefined }, { kind: "preview", text: translated }, inputTs);
  }

  function editText(next: string) {
    act({ type: "editText", to: next });
    inputRef.current?.setText(next);
  }

  const handleSignal = useCallback((next: ComposerTextSignal) => {
    setSignal(next);
  }, []);
  const handleTextEmpty = useCallback(() => act({ type: "editText", to: "" }), []);
  const handleRichChange = useCallback((rich: typeof draft.rich) => act({ type: "setRich", rich }), []);
  const handleKeyDown = useStableHandler(onKeyDown);
  const handlePaste = useStableHandler(onPaste);

  function onAa() {
    if (allowRich && !draft.mode.rich && !richEditorMod) wantRichFocusRef.current = true;
    act({ type: "aa" });
    setTimeout(() => { if (!confirmingRef.current) focusInput(); }, 0);
  }

  function onEmoji(em: string) {
    inputRef.current?.insert(em);
  }

  const warmVaultHistory = () => {
    if (accountId && fanId != null && !mediaOff) void syncFanVaultHistory(qc, accountId, fanId);
  };
  const openVault = () => {
    warmVaultHistory();
    vaultOpenRef.current?.(nowMs());
  };

  /** The picker pre-selects from `attached`, so its pick replaces them
   *  wholesale; media with a suggested price (set in /vault) price the bundle
   *  at the highest of them. */
  function onPicked(picked: VaultMedia[]) {
    act({ type: "pickVault", picked, text: draftChannel.get() });
  }

  function removeAttachment(id: FanId) {
    act({ type: "removeAttachment", id, text: draftChannel.get() });
  }

  function clearPpvRow() {
    act({ type: "clearPpv", text: draftChannel.get() });
    uploads.clear();
  }

  function emptyComposer(type: "sent" | "clear") {
    inputRef.current?.setText("");
    slashController.reset();
    savedRich.current = null;
    writeChatRich(accountId, fanId, null);
    act({ type });
  }

  function clearDraft() {
    emptyComposer("clear");
    onClearQuoted?.();
    uploads.clear();
    focusInput();
  }

  function onDropFiles(e: React.DragEvent) {
    const files = Array.from(e.dataTransfer?.files ?? []);
    if (files.length === 0 || uploadDisabled) return;
    e.preventDefault();
    uploads.add(files);
  }

  function onPaste(e: React.ClipboardEvent<HTMLElement>) {
    if (Array.from(e.clipboardData?.types ?? []).includes("text/plain")) return;
    const files = Array.from(e.clipboardData?.files ?? []).filter(isUploadable);
    if (files.length === 0 || uploadDisabled) return;
    e.preventDefault();
    uploads.add(files);
  }

  function onPickSuggestion(suggestion: string) {
    inputRef.current?.insert(suggestion, true);
  }

  function onStepDraft(draft: string) {
    act({ type: "dropScript" });
    onPickSuggestion(draft);
  }

  async function onPickScript(picked: PickedTemplate, send = false, clickedAt = nowMs(), inputTs?: number) {
    const t = fillName(picked, scriptName);
    const recipient = scriptRecipient.current;
    const historyLoaded = fanVaultQ.isSuccess;
    const byMedia = fanVaultQ.data?.by_media;
    let waited = false;
    if (t.media.length > 0) warmVaultHistory();
    const insertReason = send && quickScriptInsertReason({
      placeholder: hasScriptPlaceholder(t.text) || hasScriptPlaceholder(t.displayText),
      slotMedia: false,
      historyLoaded,
      sensitive: matchSensitiveWords(t.text, compiledWords).length > 0,
    });
    if (insertReason) {
      onPickTemplate(t, undefined, clickedAt);
      showToast(`${insertReason} — inserted, not sent`);
      return;
    }
    const warning = scriptPickWarning(t, send ? undefined : byMedia);
    const action = send ? (view.scheduling ? "Schedule" : "Send") : "Insert";
    if (warning) {
      waited = true;
      if (!(await ifConfirm(`${warning}\n\n${action} it anyway?`))) return;
    }
    if (!recipient || recipient !== scriptRecipient.current) return;
    onPickTemplate(t, send ? recipient : undefined, clickedAt, waited ? undefined : inputTs);
  }

  const sendPickedScript = useStableHandler(async ({ to, inputTs }: PendingScriptSend) => {
    act({ type: "consumeScriptSend" });
    if (to !== scriptRecipient.current) return;
    if ((await submit(undefined, undefined, inputTs)) === false) showToast("Sending is unavailable — nothing sent");
  });
  useEffect(() => {
    if (draft.pendingScriptSend) void sendPickedScript(draft.pendingScriptSend);
  }, [draft.pendingScriptSend, sendPickedScript]);

  const stepAtRef = useRef<number | null>(null);
  function onPickTemplate(t: PickedTemplate, sendTo?: ScriptRecipient, clickedAt?: number, inputTs?: number) {
    inputRef.current?.setText(t.text);
    act({ type: "pickTemplate", t, allowRich, sendTo, inputTs });
    if (clickedAt != null) stepAtRef.current = clickedAt;
    setTimeout(() => { if (!confirmingRef.current) focusInput(); }, 0);
  }
  useEffect(() => {
    const at = stepAtRef.current;
    if (at == null) return;
    stepAtRef.current = null;
    if (accountId) afterPaint(() => scriptsStepPainted(accountId, at));
  });

  const canSendNow = view.canSend && !translating;
  const verb = view.scheduling ? "Schedule" : "Send";
  const sendingIn = signal.hasTrimmed ? target : null;
  const sendLabel = translating ? "Translating…" : sendingIn ? `${verb} in ${languageName(sendingIn)}` : verb;
  const sendShort = !translating && sendingIn ? `${verb} · ${sendingIn.toUpperCase()}` : undefined;

  const insertEmoji = useStableHandler(onEmoji);
  const pickSuggestion = useStableHandler(onPickSuggestion);
  const pickScript = useStableHandler((t: PickedTemplate, at?: number) => void onPickScript(t, false, at));
  const pickScriptSend = useStableHandler((t: PickedTemplate, at?: number, ts?: number) => void onPickScript(t, true, at, ts));
  const pickVault = useStableHandler(onPicked);
  const useTranslation = useStableHandler(editText);
  const sendOutboundTranslation = useStableHandler((s: string, ts?: number) => sendTranslation(s, false, ts));
  const cancelQuoted = useStableHandler(() => onClearQuoted?.());
  const setPrice = useCallback((raw: string) => act({ type: "setPrice", raw }), [act]);
  const setLockText = useCallback((on: boolean) => act({ type: "setLockText", on }), [act]);
  const setScheduleAt = useCallback((at: string) => act({ type: "schedule", at }), [act]);
  const stepPreviews = useCallback((by: 1 | -1) => act({ type: "stepPreviews", by }), [act]);
  const clearPpv = useStableHandler(clearPpvRow);
  const removeVaultAttachment = useStableHandler(removeAttachment);
  const removeGif = useStableHandler((id: string) => act({ type: "removeGif", id, text: draftChannel.get() }));
  const ppvView = useMemo(
    () => ({ previews: view.previews, paid: view.paid, priceLabel: view.priceLabel, showDivider: view.showDivider }),
    [view.previews, view.paid, view.priceLabel, view.showDivider],
  );
  const startTimed = useStableHandler((m: number) => submit({ delayMinutes: m }));
  const presetTimed = useStableHandler((m: number) => act({ type: "schedule", open: true, at: localFutureForInput(m) }));
  const toggleGif = useStableHandler(() => setGifPickerOpen(!gifPickerOpen));
  const togglePpv = useStableHandler(() => act({ type: "setPriceOpen", open: !priceOpen }));
  const vault = useStableHandler(openVault);
  const warmVault = useStableHandler(warmVaultHistory);
  const calendar = useStableHandler(() => act({ type: "schedule", open: !scheduleOpen }));
  const send = useStableHandler((e?: { timeStamp: number }) => submit(undefined, undefined, e?.timeStamp));
  const sendNext = useStableHandler((e?: { timeStamp: number }) => submit({ next: "advance" }, undefined, e?.timeStamp));
  const clear = useStableHandler(clearDraft);
  const toggleOutbound = useStableHandler(() => outbound.toggle());
  const toggleAa = useStableHandler(onAa);
  const aaOn = draft.mode.toolbar;
  const aa = useMemo(() => (allowRich ? { on: aaOn, onToggle: toggleAa } : null), [allowRich, aaOn, toggleAa]);
  const gifOff = offReason(gifCap);
  const tagOff = offReason(tagCap);
  const quickOff = disabled || blocked;
  const timedBlockedReason = view.timedBlockedReason;
  const gifCount = pickedGifs.length;
  const activeScriptId = scripts.activeScriptId;
  const pinnedScriptId = scripts.pinnedScriptId;

  const emojiSlot = useMemo(() => (
    <EmojiPickerButton onInsert={insertEmoji} disabled={disabled} align="left" triggerClassName={MP.composer.buttonRowButton} messagesPro />
  ), [insertEmoji, disabled]);
  const favouritesSlot = useMemo(() => <EmojiFavouritesButton disabled={disabled} />, [disabled]);
  const quickSlot = useMemo(() => <QuickEmojiRow onInsert={insertEmoji} disabled={quickOff} />, [insertEmoji, quickOff]);
  const aiSlot = useMemo(() => (
    <CopilotPicker key={`${accountId}:${fanId}`} accountId={accountId} fanId={fanId} onPick={pickSuggestion} />
  ), [accountId, fanId, pickSuggestion]);
  const scriptsSlot = useMemo(() => (
    <LazyTemplatePicker
      key={`scripts:${accountId}:${fanId}`}
      accountId={accountId}
      onPick={pickScript}
      onPickSend={pickScriptSend}
      onWarm={warmVault}
      activeScriptId={activeScriptId}
      pinnedScriptId={pinnedScriptId}
      fanId={fanId}
      messagesPro
      slashController={slashController}
    />
  ), [accountId, fanId, pickScript, pickScriptSend, warmVault, activeScriptId, pinnedScriptId, slashController]);
  const timedSlot = useMemo(() => (
    <TimedMessagePopover
      accountId={accountId}
      fanId={fanId}
      canSend={canSendNow}
      blocked={blocked}
      sendBlockedReason={timedBlockedReason}
      gifCount={gifCount}
      disabled={disabled}
      onStart={startTimed}
      onPreset={presetTimed}
    />
  ), [accountId, fanId, canSendNow, blocked, timedBlockedReason, gifCount, disabled, startTimed, presetTimed]);
  const gifSlot = useMemo(() => (
    <GifPickerButton open={gifPickerOpen} onToggle={toggleGif} disabled={disabled} offReason={gifOff} messagesPro />
  ), [gifPickerOpen, toggleGif, disabled, gifOff]);
  const tagSlot = useMemo(() => (
    <TagCreatorsPicker
      accountId={accountId}
      selected={taggedCreators}
      onChange={setTags}
      disabled={disabled}
      offReason={tagOff}
      messagesPro
    />
  ), [accountId, taggedCreators, setTags, disabled, tagOff]);

  const composerApiBoxRef = useRef<ComposerApi>({
    applyTemplate: () => { },
  });
  // Updated through a stable box so onPickTemplate's identity churn does not re-fire the effect below.
  composerApiBoxRef.current.applyTemplate = (t) => onPickTemplate(fillName(t, scriptName));
  useEffect(() => {
    if (!composerApiRef) return;
    composerApiRef.current = composerApiBoxRef.current;
    return () => { composerApiRef.current = null; };
  }, [composerApiRef]);

  return (
    <>
      <div
        data-composer-area
        data-no-swipe
        onDragOver={(e) => {
          if (!uploadDisabled && Array.from(e.dataTransfer?.types ?? []).includes("Files")) e.preventDefault();
        }}
        onDrop={onDropFiles}
        className={cn(MP.composer.root, "shrink-0 border-[var(--inf-rule,var(--color-border))] bg-[var(--inf-pane,var(--color-panel))]")}
      >
        <div className={cn(MP.ours.Composer.notices, "empty:hidden")}>
          {blocked && (
            <div className={cn(MP.ours.Composer.notice, "bg-err/10 border-err/30 text-err")}>
              ⚠ Sending disabled
              {cannotSendReason ? ` — ${cannotSendReason}` : ` — ${site} blocked this chat.`}
            </div>
          )}
          {refusedOffers.map((offer) => (
            <RefusedOfferNotice
              key={offer.id}
              offer={offer}
              here={isOfferHere(offer, accountId, fanId)}
              onRestore={() => restoreOffer(offer)}
              onDismiss={() => dismissOffer(offer)}
            />
          ))}
          {awaySends.filter((s) => s.phase === "failed").map((s) => (
            <AwaySendNotice
              key={s.id}
              send={s}
              here={isAwaySendHere(s, accountId, fanId)}
              onDismiss={() => dispatchAwaySends({ type: "ended", id: s.id })}
            />
          ))}
          {sendToast && (
            <div className={cn(MP.ours.Composer.notice, "flex items-center bg-accent/10 border-accent/30 text-[var(--inf-accent-text,var(--color-accent))]")}>
              <span className="flex-1">{sendToast}</span>
              <button
                type="button"
                onClick={() => setSendToast(null)}
                className="text-fg-dim hover:text-fg"
                title="Dismiss"
              >
                ✕
              </button>
            </div>
          )}
          {view.priceError && (
            <div role="alert" className={cn(MP.ours.Composer.notice, "bg-err/10 border-err/30 text-err")}>
              ⚠ {view.priceError}
            </div>
          )}
          {isOutSendError(outSend) && signal.outSendMatches && (
            <div role="alert" className={cn(MP.ours.Composer.notice, "flex flex-wrap items-center bg-err/10 border-err/30 text-err")}>
              <span className="flex-1">
                {outSend.kind === "failed"
                  ? "Translation failed — nothing sent."
                  : outSend.kind === "detect-failed"
                  ? "Couldn’t detect the fan’s language — nothing sent. Pick a language in the translation strip, or send as written."
                  : `Too long to translate (over ${TRANSLATE_MAX} characters) — nothing sent.`}
              </span>
              {outSend.kind === "failed" && (
                <button type="button" onClick={(e) => submit(outSend.opts, undefined, e.timeStamp)} className="underline hover:text-fg">
                  Retry
                </button>
              )}
              <button type="button" onClick={(e) => submit({ ...outSend.opts, english: true }, undefined, e.timeStamp)} className="underline hover:text-fg">
                {outSend.kind === "detect-failed" ? "Send as written" : "Send in English"}
              </button>
            </div>
          )}
          <ComposerSensitiveWarning channel={draftChannel} compiledWords={compiledWords} translatedChannel={outbound.translatedChannel} />
          <TimedReminderNotice accountId={accountId} fanId={fanId} />
          {outbound.open && (
            <OutboundTranslationStrip t={outbound} onUse={useTranslation} onSend={sendOutboundTranslation} canSend={canSendNow}
              formatted={richOn && richHtml != null} detected={detected}
              accountId={accountId} />
          )}
          {scripts.sourceError && <ScriptSourceError error={scripts.sourceError} onRetry={scripts.sourceRetry} />}
          {scripts.nextSteps.map((nextStep) => {
            const loadedStep = draft.script?.scriptId === nextStep.scriptId && draft.script.scriptStep === nextStep.step;
            return (
              <div
                key={nextStep.key}
                className={cn(MP.ours.Composer.notice, "flex items-center border-accent/40 bg-accent/10 text-[var(--inf-accent-text,var(--color-accent))] select-none")}
              >
                <button
                  type="button"
                  onClick={() => {
                    scripts.inserted(nextStep.scriptId);
                    void onPickScript(nextStep.picked, false, nowMs());
                  }}
                  data-track="script-step"
                  title="Tap to load this step into the composer"
                  className="flex flex-1 min-w-0 items-center text-left cursor-pointer rounded hover:bg-accent/15 focus:outline-none focus:ring-2 focus:ring-accent/50"
                >
                  <span className="font-medium shrink-0">
                    ▶ Next in “{nextStep.scriptId}” · step {nextStep.label}
                  </span>
                  <span className="flex-1 min-w-0 text-fg-dim truncate">
                    {nextStep.title ? <strong className="text-fg mr-1">{nextStep.title}:</strong> : null}
                    {isOfHtml(nextStep.text)
                      ? ofPreviewText(fillNameText(nextStep.text, scriptName, true))
                      : fillNameText(nextStep.text, scriptName)}
                  </span>
                </button>
                {StepAction && SCRIPT_SOURCE?.owns(nextStep.scriptId) && accountId && (
                  <StepAction key={`${accountId}:${fanId}`} accountId={accountId} fanId={fanId}
                    replyAt={fanSpokeLastAt} onDraft={onStepDraft} />
                )}
                <button
                  type="button"
                  data-testid="script-skip"
                  data-track="script-skip"
                  disabled={loadedStep}
                  onClick={() => scripts.skip(nextStep.scriptId, nextStep.step)}
                  className="ml-2 shrink-0 whitespace-nowrap text-fg-dim enabled:hover:text-fg disabled:opacity-50"
                  title={loadedStep ? "Clear the loaded step before skipping" : "Skip this step — send nothing"}
                >
                  Skip
                </button>
                <button
                  type="button"
                  data-testid="script-end"
                  onClick={() => {
                    act({ type: "endScript", scriptId: nextStep.scriptId });
                    scripts.dismiss(nextStep.scriptId);
                  }}
                  className="ml-2 shrink-0 whitespace-nowrap text-fg-dim hover:text-fg"
                  title="End script — stop suggesting next steps"
                >
                  ✕ End script
                </button>
              </div>
            );
          })}
          <TaggedCreatorChips selected={taggedCreators} onChange={setTags} />
          {gifPickerOpen && gifStripMod && (
            <gifStripMod.GifPickerStrip
              accountId={accountId}
              onClose={() => setGifPickerOpen(false)}
              onPick={(gif) => {
                act({ type: "addGif", gif });
                setGifPickerOpen(false);
              }}
            />
          )}
        </div>

        <ComposerButtonRow
          emoji={emojiSlot}
          favourites={favouritesSlot}
          quick={quickSlot}
          ai={aiSlot}
          scripts={scriptsSlot}
          timed={timedSlot}
          ppvOpen={view.ppvRowOpen}
          ppvHeld={view.ppvHeld}
          disabled={disabled}
          onTogglePpv={togglePpv}
          ppvOffReason={mediaOff}
        />

        <ComposerInput
          accountId={accountId}
          fanId={fanId}
          channel={draftChannel}
          handleRef={inputRef}
          outSendDraft={outSendErrorDraft}
          richPlain={draft.rich?.plain ?? null}
          richHtml={richHtml}
          richOn={richOn}
          richToolbar={draft.mode.toolbar}
          richEditorMod={richEditorMod}
          disabled={disabled}
          readOnly={translating}
          placeholder={placeholder}
          onSignal={handleSignal}
          onTextEmpty={handleTextEmpty}
          onRichChange={handleRichChange}
          onKeyDown={handleKeyDown}
          onPaste={handlePaste}
        />

        {quoted && (
          <div className={MP.ours.Composer.reply}>
            <ReplyStrip quoted={quoted} onCancel={cancelQuoted} />
          </div>
        )}
        {view.ppvRowOpen && ppvLoad.failed && (
          <div role="alert" className="flex items-center gap-2 px-3 py-1.5 text-xs text-fg-dim">
            PPV row failed to load
            <button type="button" onClick={ppvLoad.retry} className="text-accent underline">Retry</button>
          </div>
        )}
        {view.ppvRowOpen && ppvSection && (
          <ppvSection.ComposerPpvSection
            price={price}
            onPrice={setPrice}
            lockText={lockedText}
            onLockText={setLockText}
            scheduleOn={scheduleOpen}
            at={scheduleAt}
            onAt={setScheduleAt}
            onClear={clearPpv}
            disabled={disabled}
            lockOffReason={offReason(lockCap)}
            attached={attached}
            previews={view.previews}
            paid={view.paid}
            onStepPreviews={stepPreviews}
            view={ppvView}
            uploads={uploads}
            accountId={accountId}
            reorder={reorder}
            byMedia={fanVaultQ.data?.by_media}
            onRemove={removeVaultAttachment}
            gifs={pickedGifs}
            onRemoveGif={removeGif}
          />
        )}

        <ComposerToolbar
          gif={gifSlot}
          tag={tagSlot}
          vaultOn={attached.length > 0}
          vaultDisabled={uploadDisabled}
          scheduleOn={scheduleOpen}
          canSend={canSendNow}
          sendBlockedReason={view.sendBlockedReason}
          sendLabel={sendLabel}
          sendShort={sendShort}
          inflight={inflight}
          disabled={disabled}
          onUploadFiles={uploads.add}
          onVault={vault}
          onWarmVault={warmVault}
          onCalendar={calendar}
          onSend={send}
          onClear={quoted || signal.hasRaw || uploads.chips.length > 0 || !isEmptyDraft(draft) ? clear : undefined}
          onSendNext={onAdvance ? sendNext : undefined}
          jumpKey={!!afterSend}
          accountId={accountId}
          onToggleOutbound={outbound.available ? toggleOutbound : undefined}
          outboundOpen={outbound.open}
          aa={aa}
          mediaOffReason={mediaOff}
        />
      </div>

      <ComposerVaultHost
        openRef={vaultOpenRef}
        accountId={accountId}
        fanId={fanId}
        attachedRef={attachedRef}
        onConfirm={pickVault}
      />
    </>
  );
});

const ComposerVaultHost = memo(function ComposerVaultHost({
  openRef, accountId, fanId, attachedRef, onConfirm,
}: {
  openRef: React.MutableRefObject<((openedAt: number) => void) | null>;
  accountId: string | null;
  fanId: FanId;
  attachedRef: React.MutableRefObject<VaultMedia[]>;
  onConfirm: (picked: VaultMedia[]) => void;
}) {
  const [openedAt, setOpenedAt] = useState<number | null>(null);
  const open = openedAt != null;
  const vaultPicker = useLazyModule(vaultPickerMod, open);
  const close = useCallback(() => setOpenedAt(null), []);
  useLayoutEffect(() => {
    openRef.current = (at: number) => setOpenedAt(at);
    return () => { openRef.current = null; };
  }, [openRef]);
  const initialSelectedIds = useMemo(
    () => (open ? attachedRef.current.filter(canBeFreePreview).map((m) => m.id) : []),
    [open, openedAt, attachedRef],
  );
  if (!open || !vaultPicker) return null;
  return (
    <vaultPicker.VaultPicker
      open={open}
      openedAt={openedAt}
      onClose={close}
      accountId={accountId}
      fanId={fanId}
      initialSelectedIds={initialSelectedIds}
      onConfirm={onConfirm}
      messagesPro
      sheet={MP.sheet}
    />
  );
});

function RefusedOfferNotice({ offer, here, onRestore, onDismiss }: {
  offer: RefusedOffer; here: boolean; onRestore: () => void; onDismiss: () => void;
}) {
  const what = `${offer.why}: “${offer.text || "(no text)"}”`;
  const verb = offer.kind === "send" ? "Not sent" : "Not scheduled";
  return (
    <div role="alert" className={cn(MP.ours.Composer.notice, "flex items-center bg-err/10 border-err/30 text-err")}>
      <span className="flex-1">
        {here
          ? `⚠ ${verb} — ${what}. Restore replaces your current draft with it.`
          : `⚠ ${verb} in the chat with ${offer.fanName || "another Fan"} — ${what}. Open that chat to restore it.`}
      </span>
      {here && (
        <>
          <button type="button" onClick={onRestore} className="mr-2 underline hover:text-fg">
            Restore
          </button>
          <button type="button" onClick={onDismiss} className="text-fg-dim hover:text-fg" title="Dismiss the refused message">
            ✕
          </button>
        </>
      )}
    </div>
  );
}

function AwaySendNotice({ send, here, onDismiss }: { send: AwaySend; here: boolean; onDismiss: () => void }) {
  return (
    <div role="alert" className={cn(MP.ours.Composer.notice, "flex items-center bg-err/10 border-err/30 text-err")}>
      <span className="flex-1">
        {here
          ? `⚠ Not sent — ${send.why}. Your draft is kept.`
          : `⚠ Not sent to ${send.fanName || "another Fan"} — ${send.why}. The draft is kept in that chat.`}
      </span>
      <button type="button" onClick={onDismiss} className="text-fg-dim hover:text-fg" title="Dismiss">
        ✕
      </button>
    </div>
  );
}

function localFutureForInput(minutes: number): string {
  return toLocalInput(new Date(Date.now() + minutes * 60_000));
}
