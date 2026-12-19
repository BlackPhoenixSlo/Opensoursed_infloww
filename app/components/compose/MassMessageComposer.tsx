"use client";


import { useCallback, useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState } from "react";
import { X } from "lucide-react";

import { useUngroupedPlatformAccounts } from "@/hooks/useAccounts";
import { useAccountRow } from "@/hooks/useAccountRow";
import { useAccountPlatform, useCanOrFallback } from "@/hooks/useCan";
import {
  METHOD_CAPABILITY, UNKNOWN_PLATFORM, accountPlatform, can, canMethod, isPlatform, useFallbackPlatform, type LiveCheckMethod,
} from "@/lib/platform";
import { CAPABILITY_HIDDEN_UNRESOLVED, accountPresentation, refusalOf } from "@/lib/capabilityPresentation";
import { onlineRostersLabel, useOnlineRosters } from "@/hooks/useOnlineSubscribers";
import { useAllModelsInclude } from "@/hooks/useAllModelsInclude";
import { useSmartLists } from "@/hooks/useSmartLists";
import { useFunnels } from "@/hooks/useFunnels";
import { useEmployee } from "@/contexts/EmployeeContext";
import { VaultPicker } from "@/components/chat/VaultPicker";
import { EmojiPickerButton } from "@/components/chat/EmojiPickerButton";
import { GifPickerButton, GifPickerStrip } from "@/components/chat/GifPicker";
import { TemplatePicker, type PickedTemplate } from "@/components/chat/TemplatePicker";
import { useFanLists } from "@/components/audience/fanLists";
import { massExcludeListId, validAudienceIds } from "@/components/audience/audienceReducer";
import { useSensitiveHits } from "@/lib/sensitiveWords";
import { isOfHtml, ofPlainText } from "@/lib/ofRichText";
import { SensitiveWordWarning } from "@/components/chat/SensitiveWordWarning";
import { IfModal } from "@/components/ui/infloww";
import { NewMessageHeader, type NewMessageNav } from "@/components/growth/NewMessageHeader";

import { AccountPicker } from "./AccountPicker";
import { AudiencePanel } from "./AudiencePanel";
import { FanOutResults, FanOutStatus } from "./FanOutResults";
import { IncludeModelsChips } from "./IncludeModelsChips";
import { massSendFrom, massSenders, openPlatform } from "./massSenders";
import { fanOutLocked } from "./fanOut";
import { type ComposeTextBoxHandle } from "./ComposeTextBox";
import { MessageCard } from "./MessageCard";
import { FunnelFollowupCard } from "./FunnelFollowupCard";
import { SchedulingCard } from "./SchedulingCard";
import { massFiltersApply } from "./massSendGate";
import { useMassSend } from "./useMassSend";
import {
  useMassComposerSettings, useSaveMassComposerSettings, type StandardMassSettings,
} from "./useMassComposerSettings";
import { isAudienceSeed, useTouched } from "./useTouched";
import {
  canSaveMassSettings, confirmPrompt, effectivePrice, extractMassSettings, fieldAction, gifNote, initMassForm,
  massMessageReducer, validateMass,
  type MassAction, type MassCtx, type MassField, type MassForm, type MassPreset,
} from "./massMessageReducer";
import { ifConfirm } from "@/components/ui/ifConfirm";

interface MassMessageComposerProps {
  onClose: () => void;
  preset?: MassPreset;
  forcedAccountId?: string;
  labelExtras?: boolean;
  nav?: NewMessageNav;
}

const isMassSeed = (a: MassAction, s: MassForm) =>
  isAudienceSeed(a, s) || a.type === "applySavedSettings" || (a.type === "field" && a.k === "gifPickerOpen");

function useIdsKey(key: string): string[] {
  return useMemo(() => (key ? key.split("\n") : []), [key]);
}

export function MassMessageComposer({
  onClose,
  preset,
  forcedAccountId,
  labelExtras = false,
  nav,
}: MassMessageComposerProps) {
  const online = !!preset?.onlineOnly;
  const platformAccounts = useUngroupedPlatformAccounts();
  const fallbackPlatform = useFallbackPlatform();
  const launchPlatform = useAccountPlatform(forcedAccountId);
  const launchRow = useAccountRow(forcedAccountId);
  const launch = forcedAccountId ? launchPlatform ?? UNKNOWN_PLATFORM : null;
  const include = useAllModelsInclude();
  // No explicit employeeId attributes the send to the Automation system employee (id=2); X-Employee-Id is opt-in per call.
  const { current: currentEmployee } = useEmployee();
  const [form, rawDispatch] = useReducer(massMessageReducer, null, () => {
    const platform = isPlatform(launchPlatform) ? launchPlatform
      : forcedAccountId || online ? fallbackPlatform : openPlatform(platformAccounts, fallbackPlatform);
    return initMassForm(forcedAccountId ?? null, platform, launch, preset);
  });
  const { touched, dispatch } = useTouched(form, rawDispatch, isMassSeed);
  useEffect(() => {
    rawDispatch({ type: "launchPlatform", platform: launch });
  }, [launch]);
  const activeAccounts = useMemo(() => massSenders(platformAccounts, form.platform), [platformAccounts, form.platform]);
  const {
    allModels, accountId, text, attached, price, previewCount, lockedText, schedule, funnelId, progress, results,
    gifFailures, taggedCreators, pickedGifs, gifPickerOpen,
  } = form;
  const locked = fanOutLocked(form);
  const set = useCallback(
    <K extends MassField>(k: K) => (v: MassForm[K]) => dispatch(fieldAction(k, v)),
    [dispatch],
  );
  // Stable per roster: AccountPicker's auto-seed effect depends on it.
  const setAccountId = useCallback((id: string) => {
    const a = platformAccounts.find((x) => x.id === id);
    const platform = a ? accountPlatform(a) : undefined;
    dispatch({ type: "setAccount", id, platform: isPlatform(platform) ? platform : undefined });
  }, [dispatch, platformAccounts]);
  // Funnel steps run server-side per replying fan after the opener; inert on the live OF-queue path.
  const funnelsQ = useFunnels();
  const [pickerOpen, setPickerOpen] = useState(false);
  const textRef = useRef<ComposeTextBoxHandle | null>(null);
  const allowRich = useCanOrFallback(allModels ? activeAccounts[0]?.id : accountId, "rich_text");

  const { customLists, ...listsQ } = useFanLists(accountId);

  // A forced or saved Creator outside the sender list (expired session) still sends, unless her own row can't mass message.
  const accountMaySend = useCanOrFallback(accountId, "mass_message");
  const accountRow = useAccountRow(accountId);
  const nativeMass = can(form.platform, "mass_message");
  const granted = (method: LiveCheckMethod) => can(form.platform, METHOD_CAPABILITY[method]) || canMethod(accountRow, method);
  const scheduleGap = granted("schedule_mass_message") ? null
    : accountRow ? accountPresentation(accountRow, "scheduled_mass") : CAPABILITY_HIDDEN_UNRESOLVED;
  const scheduleBlocked = scheduleGap && refusalOf(scheduleGap);

  const smartListsQ = useSmartLists(allModels ? null : accountId);
  const smartLists = smartListsQ.data ?? [];
  const settingsQ = useMassComposerSettings<StandardMassSettings>(allModels ? null : accountId, "standard");
  const saveSettings = useSaveMassComposerSettings<StandardMassSettings>("standard");
  const resetSaveSettings = saveSettings.reset;
  useEffect(() => {
    resetSaveSettings();
  }, [accountId, allModels, resetSaveSettings]);
  const onNavAccount = nav?.onAccount;
  useEffect(() => {
    onNavAccount?.(allModels ? null : accountId);
  }, [accountId, allModels, onNavAccount]);

  // Saved per-model settings win on open; otherwise the standing MASSDMEXCLUDE list is pre-selected into exclude.
  const ofLists = can(accountRow ? accountPlatform(accountRow) : form.platform, "mass_message");
  const savedSettings = !settingsQ.isFetching && !settingsQ.isError ? settingsQ.data?.settings : undefined;
  const savedDepsFailed = !!savedSettings && (
    (((savedSettings.smartInclude?.length ?? 0) > 0 || (savedSettings.smartExclude?.length ?? 0) > 0)
      && smartListsQ.isError && !smartListsQ.data && !smartListsQ.isFetching)
    || (savedSettings.funnelId != null && funnelsQ.isError && !funnelsQ.data && !funnelsQ.isFetching)
  );
  useEffect(() => {
    if (allModels || !accountId || form.seededFor === accountId) return;
    if (settingsQ.isFetching || settingsQ.isError || settingsQ.data === undefined) return;
    if (accountRow === undefined || listsQ.isFetching || (ofLists && !listsQ.data)) return;
    if (savedSettings) {
      if (smartListsQ.isLoading || smartListsQ.isFetching || funnelsQ.isLoading || funnelsQ.isFetching) return;
      if (savedDepsFailed) return;
      rawDispatch({
        type: "applySavedSettings",
        accountId,
        settings: savedSettings,
        preserveOnlineOnly: online,
        valid: {
          listIds: validAudienceIds(ofLists ? customLists : []),
          smartListIds: new Set(smartLists.map((l) => l.id)),
          funnelIds: new Set((funnelsQ.data ?? []).map((f) => f.id)),
        },
      });
      return;
    }
    rawDispatch({ type: "seedExclude", accountId, listId: ofLists ? massExcludeListId(listsQ.data ?? []) : null });
  }, [
    accountId, accountRow, allModels, customLists, form.seededFor, funnelsQ.data, funnelsQ.isFetching,
    funnelsQ.isLoading, listsQ.data, listsQ.isFetching, ofLists, online, savedDepsFailed, savedSettings,
    settingsQ.data, settingsQ.isError, settingsQ.isFetching, smartLists, smartListsQ.isFetching, smartListsQ.isLoading,
  ]);

  // All-models broadcasts force free + unlocked text; per-employee, a typed price > 0 is the sole paid signal.
  const priceToSend = effectivePrice(form);

  const sendFrom = massSendFrom(
    { ...form, launch }, platformAccounts, include.isIncluded, accountMaySend, launchRow,
  );
  const onlineTargets = useIdsKey(form.onlineOnly && massFiltersApply(form) ? sendFrom.join("\n") : "");
  const now = Date.now();
  const onlineLabel = onlineRostersLabel(useOnlineRosters(onlineTargets, now), now);

  const sensitiveHits = useSensitiveHits(isOfHtml(text) ? ofPlainText(text) : text, allModels ? null : accountId);

  const unseeded = !allModels && !!accountId && form.seededFor !== accountId;
  const ctx: MassCtx = {
    broadcastCount: sendFrom.length,
    sensitive: sensitiveHits.length > 0,
    sendNow: granted("send_mass_message"),
    schedule: granted("schedule_mass_message"),
    lists: !unseeded ? "ready"
      : ofLists && !listsQ.data && !listsQ.isFetching ? "failed"
      : accountRow === undefined || listsQ.isFetching || (ofLists && !listsQ.data) ? "loading"
      : "ready",
    settings: !unseeded ? "ready" : (settingsQ.isError || savedDepsFailed) ? "failed" : "loading",
  };
  const invalid = validateMass(form, ctx);
  const saveInvalid = canSaveMassSettings(form, ctx);

  const latestSend = useRef({ targets: sendFrom, platform: form.platform });
  useLayoutEffect(() => {
    latestSend.current = { targets: sendFrom, platform: form.platform };
  }, [sendFrom, form.platform]);

  const send = useMassSend({
    dispatch: rawDispatch, employeeId: currentEmployee?.id,
    onClose,
    isEligible: (id, platform) => latestSend.current.platform === platform && latestSend.current.targets.includes(id),
  });

  const publishing = useRef(false);
  const saving = saveSettings.isPending;

  function unchangedTargets(): string[] | null {
    const current = latestSend.current;
    if (current.platform !== form.platform) return null;
    if (current.targets.length !== sendFrom.length || !sendFrom.every((id) => current.targets.includes(id))) return null;
    return current.targets;
  }

  async function onSaveSettings() {
    if (saveInvalid || !accountId || saveSettings.isPending || send.isPending) return;
    await saveSettings.mutateAsync({ accountId, settings: extractMassSettings(form) }).catch(() => {});
  }

  async function submit() {
    if (publishing.current) return;
    publishing.current = true;
    try {
      if (!await ifConfirm(confirmPrompt(form, sendFrom.length))) return;
      const targets = unchangedTargets();
      if (!targets) return;
      await send.mutateAsync({ targets, form, refusal: invalid }).catch(() => {});
    } finally {
      publishing.current = false;
    }
  }

  function close() {
    if (!send.isPending && !saving) onClose();
  }

  function onEmoji(em: string) {
    if (textRef.current) textRef.current.insert(em);
    else dispatch({ type: "appendText", v: em });
  }

  function onPickTemplate(t: PickedTemplate) {
    dispatch({ type: "pickTemplate", t, rich: allowRich });
    setTimeout(() => textRef.current?.focus(), 0);
  }

  const isScheduled = !!schedule;

  return (
    <>
      <IfModal
        label="New message"
        width={1200}
        size="editor"
        onClose={close}
        keyboard={!touched}
        header={(
          <NewMessageHeader
            type="standard" nav={nav} onClose={onClose} accountId={accountId} touched={touched}
            sent={locked || !!gifFailures} busy={send.isPending || saving}
            extra={(
              <FanOutStatus
                progress={progress} verb="Sending" invalid={invalid}
                error={send.error?.message ?? saveSettings.error?.message ?? null} results={results}
              />
            )}
            save={{
              label: "Save Draft",
              onClick: () => void onSaveSettings(),
              disabled: saveInvalid !== null || send.isPending || saving,
              disabledReason: saveInvalid ?? undefined,
              pending: saving,
              pendingLabel: "Saving…",
            }}
            publish={{
              label: "Publish",
              onClick: () => void submit(),
              disabled: invalid !== null || saving,
              disabledReason: invalid ?? undefined,
              pending: send.isPending,
              pendingLabel: isScheduled ? "Scheduling…" : "Broadcasting…",
            }}
          />
        )}
      >
        <div className="space-y-4">
          {!nativeMass ? (
            <AccountPicker accounts={activeAccounts} value={accountId} onChange={setAccountId} />
          ) : (
            <IncludeModelsChips
              noun="broadcast" accounts={activeAccounts} allModels={allModels} locked={locked} include={include}
              onAllModels={(on) => dispatch({ type: "setAllModels", on })}
              accountId={accountId} onAccount={setAccountId}
            />
          )}

          <AudiencePanel
            locked={locked}
            form={form}
            dispatch={dispatch}
            customLists={customLists}
            listsLoading={listsQ.isLoading}
            smartLists={smartLists}
            onlineLabel={onlineLabel}
            labelExtras={labelExtras}
          />

          <SchedulingCard
            disabled={locked}
            scope={allModels ? "all-models" : accountId}
            value={schedule}
            onChange={set("schedule")}
            blocked={scheduleBlocked ?? undefined}
            showPicker={!scheduleBlocked || !!schedule || (scheduleGap?.mode === "grey" && scheduleGap.kind === "lacks")}
            canUnsend={massFiltersApply(form)}
            unsendAfterHours={form.unsendAfterHours}
            onUnsendAfterHours={set("unsendAfterHours")}
            labelExtras={labelExtras}
          />

          <MessageCard
            accountId={accountId}
            text={text}
            onText={set("text")}
            textRef={textRef}
            rich={allowRich && form.mode.rich}
            toolbar={form.mode.toolbar}
            onAa={allowRich ? () => dispatch({ type: "aa" }) : undefined}
            onEmoji={onEmoji}
            disabled={locked}
            labelExtras={labelExtras}
            tools={<>
              <EmojiPickerButton align="left" onInsert={onEmoji} />
              <GifPickerButton
                open={gifPickerOpen}
                onToggle={() => set("gifPickerOpen")(!gifPickerOpen)}
              />
              <TemplatePicker
                accountId={accountId}
                onPick={onPickTemplate}
                hideImageTemplates
              />
            </>}
            below={<>
              <SensitiveWordWarning hits={sensitiveHits} />
              {gifPickerOpen && (
                <GifPickerStrip
                  accountId={accountId}
                  onClose={() => set("gifPickerOpen")(false)}
                  onPick={(gif) => dispatch({ type: "addGif", gif })}
                />
              )}
              {pickedGifs.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 rounded-md border border-border p-2">
                  <span className="mr-1 text-[12px] text-fg-dim">GIFs</span>
                  {pickedGifs.map((g) => (
                    <div key={g.id} className="relative w-14 h-14 rounded-md overflow-hidden border border-border bg-bg-elev-1">
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img src={g.thumbUrl} alt={g.title || "GIF"} className="w-full h-full object-cover" />
                      <button
                        type="button"
                        onClick={() => dispatch({ type: "removeGif", id: g.id })}
                        className="absolute top-0.5 right-0.5 w-6 h-6 md:w-4 md:h-4 rounded-full bg-black/70 text-white grid place-items-center opacity-80 hover:opacity-100"
                        aria-label="Remove GIF"
                        title="Remove GIF"
                      >
                        <X className="h-3 w-3" aria-hidden />
                      </button>
                    </div>
                  ))}
                  <span className="ml-auto text-[12px] text-muted">
                    {gifNote(form)}
                  </span>
                </div>
              )}
            </>}
            paid={allModels ? undefined : {
              attached, onAttached: set("attached"), onOpenVaultPicker: () => setPickerOpen(true),
              price, onPrice: set("price"), numericPrice: priceToSend,
              previewCount, onPreviewCount: set("previewCount"), lockedText, onLockedText: set("lockedText"),
            }}
            tags={allModels ? undefined : { selected: taggedCreators, onChange: set("taggedCreators") }}
          />

          <FunnelFollowupCard
            funnels={funnelsQ.data ?? []}
            loading={funnelsQ.isLoading}
            value={funnelId}
            onChange={set("funnelId")}
            disabled={locked}
            labelExtras={labelExtras}
          />

          {gifFailures && (
            <div role="alert" className="space-y-1 rounded-md border border-border p-3 text-[12px]">
              <div className="text-[14px] font-medium">
                Broadcast sent — {gifFailures.length} of {pickedGifs.length - 1} extra GIF
                send{pickedGifs.length === 2 ? "" : "s"} failed
              </div>
              {gifFailures.map((g) => (
                <div key={g.id} className="text-err">GIF {g.title || g.id} — {g.error}</div>
              ))}
            </div>
          )}

          {results && (
            <FanOutResults
              results={results} noun="broadcast" locked={locked} busy={send.isPending}
              onStartOver={() => dispatch({ type: "discardResults" })}
            />
          )}
        </div>
      </IfModal>

      <VaultPicker
        open={pickerOpen}
        onClose={() => setPickerOpen(false)}
        accountId={accountId}
        fanId={null}
        initialSelectedIds={attached.map((m) => m.id)}
        onConfirm={(p) => {
          set("attached")(p);
          setPickerOpen(false);
        }}
      />
    </>
  );
}
