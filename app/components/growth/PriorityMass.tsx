"use client";


import { useEffect, useMemo, useReducer, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleAlert } from "lucide-react";

import { AccountPicker } from "@/components/compose/AccountPicker";
import { FanOutResults, FanOutStatus } from "@/components/compose/FanOutResults";
import { IncludeModelsChips } from "@/components/compose/IncludeModelsChips";
import { includedTargets } from "@/components/compose/fanOut";
import { massSenders } from "@/components/compose/massSenders";
import { LISTS_FAILED, LISTS_LOADING } from "@/components/audience/fanLists";
import { type MassPreset } from "@/components/compose/massMessageReducer";
import {
  SETTINGS_FAILED, SETTINGS_LOADING, useMassComposerSettings, useSaveMassComposerSettings, type PriorityMassSettings,
} from "@/components/compose/useMassComposerSettings";
import { ifConfirm } from "@/components/ui/ifConfirm";
import { useUngroupedPlatformAccounts } from "@/hooks/useAccounts";
import { useAllModelsInclude } from "@/hooks/useAllModelsInclude";
import { DEFAULT_PLATFORM } from "@/lib/platformTable";
import { MessageCard } from "@/components/compose/MessageCard";
import { isAudienceSeed, useTouched } from "@/components/compose/useTouched";
import { massExcludeListId, validAudienceIds } from "@/components/audience/audienceReducer";
import { readAllFanLists, useFanLists, type ListsResp } from "@/components/audience/fanLists";
import { SendToCard } from "@/components/compose/SendToCard";
import { SensitiveWordWarning } from "@/components/chat/SensitiveWordWarning";
import { VaultPicker } from "@/components/chat/VaultPicker";
import { IfButton, IfHelp, IfModal } from "@/components/ui/infloww";
import { NewMessageHeader, type NewMessageNav } from "./NewMessageHeader";
import { relay } from "@/lib/relay";
import { useSensitiveHits } from "@/lib/sensitiveWords";
import { fmtPrice } from "@/lib/format";
import {
  allModelsError, buildPayload, canSavePrioritySettings, extractPrioritySettings, initPriorityMass, launchError,
  numericPrice as priceOf, PRIORITY_LIMITS, priorityLocked, priorityMassReducer,
  type PriorityMassAction, type PriorityMassState, type PrioritySaveCtx,
} from "./priorityMassForm";
import { priorityFanOutRound } from "./priorityFanOut";

const ROUTE = "/admin/priority-mass/runs";
const PUBLISH_KEY = ["priority-mass-publish"];

export interface PriorityMassRun {
  id: number;
  account_id: string;
  status: "resolving" | "running" | "done" | "cancelled" | "error";
  text: string;
  media_count: number;
  price: number;
  created_at: string;
  completed_at: string | null;
  last_error: string | null;
  resolved: number | null;
  excluded: number | null;
  capped: number | null;
  total: number;
  counts: Partial<Record<"pending" | "claimed" | "sent" | "skipped" | "failed" | "unknown", number>>;
  stalled: boolean;
}

interface RunsResp { runs: PriorityMassRun[]; max_recipients: number; hourly_rate: number }

const runsKey = (accountId: string | null) => ["priority-mass-runs", accountId ?? ""];
const runsQuery = (accountId: string | null) => ({
  queryKey: runsKey(accountId),
  enabled: !!accountId,
  queryFn: () => relay.get<RunsResp>(`${ROUTE}?account_id=${encodeURIComponent(accountId!)}`),
});

export function paceLine(hourly: number = PRIORITY_LIMITS.hourlyRate, max: number = PRIORITY_LIMITS.maxRecipients): string {
  return `One direct message per fan, in their priority inbox: up to about ${hourly} fans an hour, at most ${max.toLocaleString("en-US")} fans.`;
}

export function PriorityBanner({ max = PRIORITY_LIMITS.maxRecipients, hourly = PRIORITY_LIMITS.hourlyRate }: {
  max?: number;
  hourly?: number;
}) {
  const n = max.toLocaleString("en-US");
  return (
    <div role="note" className="flex items-start gap-3 rounded-md border border-warn/40 bg-warn/10 px-4 py-3 text-[14px] text-fg">
      <CircleAlert aria-hidden className="mt-0.5 h-5 w-5 shrink-0 text-warn" />
      <ul className="list-disc space-y-1 pl-4">
        <li>Each priority mass message can be sent to a maximum of {n} fans. If there are more than {n} fans on your list, only {n} fans will receive the message.</li>
        <li>Up to {hourly.toLocaleString("en-US")} messages an hour can be sent to priority inboxes of fans from each Creator.</li>
      </ul>
    </div>
  );
}

const isPrioritySeed = (a: PriorityMassAction, s: PriorityMassState) =>
  isAudienceSeed(a, s) || a.type === "applySavedSettings";

export function PriorityMassComposer({ open, onClose, initialAccountId = null, nav, preset }: {
  open: boolean;
  onClose: () => void;
  initialAccountId?: string | null;
  nav?: NewMessageNav;
  preset?: Pick<MassPreset, "allModels">;
}) {
  const qc = useQueryClient();
  const [form, rawDispatch] = useReducer(priorityMassReducer, null, () => initPriorityMass(initialAccountId, preset));
  const { touched, dispatch } = useTouched(form, rawDispatch, isPrioritySeed);
  const { accountId, includes, excludes, text, attached, price, previewCount, lockedText, allModels, progress, results } = form;
  const platformAccounts = useUngroupedPlatformAccounts();
  const senders = useMemo(() => massSenders(platformAccounts, DEFAULT_PLATFORM), [platformAccounts]);
  const include = useAllModelsInclude();
  const { targets } = includedTargets(senders, include.isIncluded, results);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { customLists, isLoading, data: lists, isFetching } = useFanLists(accountId);
  const sensitiveHits = useSensitiveHits(text, accountId);
  const numericPrice = priceOf(form);
  const limits = useQuery({ ...runsQuery(accountId), enabled: open && !!accountId }).data;
  const settingsQ = useMassComposerSettings<PriorityMassSettings>(open && !allModels ? accountId : null, "priority");
  const saveSettings = useSaveMassComposerSettings<PriorityMassSettings>("priority");
  const resetSaveSettings = saveSettings.reset;
  useEffect(() => {
    resetSaveSettings();
  }, [accountId, allModels, resetSaveSettings]);
  const onNavAccount = nav?.onAccount;
  useEffect(() => {
    if (open) onNavAccount?.(allModels ? null : accountId);
  }, [accountId, allModels, onNavAccount, open]);

  useEffect(() => {
    if (!open || allModels || !accountId || form.seededFor === accountId) return;
    if (settingsQ.isFetching || settingsQ.isError || settingsQ.data === undefined) return;
    if (!lists || isFetching) return;
    const saved = settingsQ.data?.settings;
    if (saved) {
      rawDispatch({
        type: "applySavedSettings",
        accountId,
        settings: saved,
        validListIds: validAudienceIds(customLists),
      });
      return;
    }
    rawDispatch({ type: "seedExclude", accountId, listId: massExcludeListId(lists) });
  }, [
    accountId, allModels, customLists, form.seededFor, isFetching, lists, open,
    settingsQ.data, settingsQ.isError, settingsQ.isFetching,
  ]);

  // Send waits for that seed, so a run never goes out before MASSDMEXCLUDE is excluded.
  const seeded = allModels || !accountId || form.seededFor === accountId;
  // Read failed: Send stays shut, a missing exclusion would reach excluded fans.
  const listsFailed = !allModels && !!accountId && !lists && !isFetching;
  const settingsFailed = !allModels && !!accountId && settingsQ.isError;

  const send = useMutation({
    mutationKey: PUBLISH_KEY,
    mutationFn: async (): Promise<boolean> => {
      if (allModels) {
        const round = await priorityFanOutRound(form, targets, {
          runs: (aid) => qc.fetchQuery({ ...runsQuery(aid), staleTime: 0 }),
          lists: (aid) => readAllFanLists((p) => relay.get<ListsResp>(p, { accountId: aid })),
          post: (aid, body) => relay.post<PriorityMassRun>(ROUTE, body, { cellAccountId: aid }),
          confirm: ifConfirm,
          dispatch: rawDispatch,
        });
        round?.filter((r) => r.ok).forEach((r) => qc.invalidateQueries({ queryKey: runsKey(r.accountId) }));
        return !!round?.every((r) => r.ok);
      }
      await relay.post<PriorityMassRun>(ROUTE, buildPayload(form), { cellAccountId: accountId });
      qc.invalidateQueries({ queryKey: runsKey(accountId) });
      return true;
    },
    onSuccess: (done) => { if (done) onClose(); },
    onError: (e) => setError((e as Error).message),
  });

  function launch() {
    if (qc.isMutating({ mutationKey: PUBLISH_KEY }) > 0) return;
    const why = allModels
      ? allModelsError(form, sensitiveHits.length > 0, targets.length)
      : launchError(form, sensitiveHits.length > 0);
    setError(why);
    if (!why) send.mutate();
  }

  if (!open) return null;
  const busy = send.isPending;
  const saving = saveSettings.isPending;
  const sent = priorityLocked(form);
  const locked = sent || busy;
  const close = () => { if (!busy && !saving) onClose(); };
  const saveCtx: PrioritySaveCtx = {
    lists: seeded ? "ready" : listsFailed ? "failed" : (!lists || isFetching) ? "loading" : "ready",
    settings: seeded ? "ready" : settingsFailed ? "failed" : "loading",
  };
  const saveReason = canSavePrioritySettings(form, saveCtx) ?? undefined;
  const publishDisabledReason = !seeded
    ? (settingsFailed ? SETTINGS_FAILED : listsFailed ? LISTS_FAILED : (!lists || isFetching) ? LISTS_LOADING : SETTINGS_LOADING)
    : undefined;
  async function onSaveSettings() {
    if (saveReason || !accountId || saving || busy || sent) return;
    await saveSettings.mutateAsync({ accountId, settings: extractPrioritySettings(form) }).catch(() => {});
  }
  return (
    <>
      <IfModal
        label="New message"
        width={1200}
        size="editor"
        onClose={close}
        // Escape never drops a touched draft; × still closes.
        keyboard={!touched}
        header={(
          <NewMessageHeader
            type="priority" nav={nav} onClose={onClose} accountId={accountId} touched={touched} sent={sent} busy={busy || saving}
            error={error ?? saveSettings.error?.message ?? (settingsFailed ? SETTINGS_FAILED : null)}
            extra={allModels && <FanOutStatus progress={progress} verb="Starting" invalid={null} error={null} results={results} />}
            save={{
              label: "Save Draft",
              onClick: () => void onSaveSettings(),
              disabled: Boolean(saveReason) || busy || saving || sent,
              disabledReason: saveReason,
              pending: saving,
              pendingLabel: "Saving…",
            }}
            publish={{
              label: "Publish",
              onClick: launch,
              disabled: !seeded || saving,
              disabledReason: publishDisabledReason,
              pending: busy,
              pendingLabel: "Starting…",
            }}
          />
        )}
      >
        <div className="space-y-4">
          <PriorityBanner max={limits?.max_recipients} hourly={limits?.hourly_rate} />
          <IncludeModelsChips
            noun="broadcast" accounts={senders} allModels={allModels} locked={locked} include={include}
            onAllModels={(on) => dispatch({ type: "setAllModels", on })}
            accountId={accountId} onAccount={(id) => dispatch({ type: "setAccount", id })}
          />
          <div className="space-y-1">
            <SendToCard
              customLists={customLists}
              showLists={!allModels}
              listsLoading={isLoading}
              includes={includes}
              excludes={excludes}
              onToggleInclude={(id) => dispatch({ type: "toggleInclude", id })}
              onToggleExclude={(id) => dispatch({ type: "toggleExclude", id })}
              disabled={locked}
            />
            <IfHelp>
              Skipped: fans messaged in the last 6 hours, fans who wrote in the last 2 hours, and your exclusion lists.
            </IfHelp>
          </div>
          <MessageCard
            accountId={accountId}
            text={text}
            onText={(v) => dispatch({ type: "setText", text: v })}
            maxLength={2000}
            below={<SensitiveWordWarning hits={sensitiveHits} />}
            paid={allModels ? undefined : {
              attached, onAttached: (m) => dispatch({ type: "setAttached", attached: m }),
              onOpenVaultPicker: () => setPickerOpen(true),
              price, onPrice: (v) => dispatch({ type: "setPrice", price: v }), numericPrice,
              previewCount, onPreviewCount: (n) => dispatch({ type: "setPreviewCount", n }),
              lockedText, onLockedText: (on) => dispatch({ type: "setLockedText", on }),
            }}
          />
          {results && (
            <FanOutResults
              results={results} noun="priority message" locked={locked} busy={busy}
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
        onConfirm={(p) => { dispatch({ type: "setAttached", attached: p }); setPickerOpen(false); }}
      />
    </>
  );
}

const STATUS_LABEL: Record<PriorityMassRun["status"], string> = {
  resolving: "Reading the audience",
  running: "Sending",
  done: "Done",
  cancelled: "Cancelled",
  error: "Stopped",
};

export function PriorityMassRuns() {
  const qc = useQueryClient();
  const [accountId, setAccountId] = useState<string | null>(null);
  const q = useQuery({
    ...runsQuery(accountId),
    // eslint-disable-next-line local/no-fixed-polling -- run progress is worker-written, no SSE event (TODO verify: poll only while a run is live)
    refetchInterval: 30_000,
  });
  const act = useMutation({
    mutationFn: ({ id, verb, accountId }: { id: number; verb: "cancel" | "resume"; accountId: string }) =>
      relay.post<PriorityMassRun>(`${ROUTE}/${id}/${verb}`, undefined, { cellAccountId: accountId }),
    onSettled: () => qc.invalidateQueries({ queryKey: runsKey(accountId) }),
  });
  const runs = q.data?.runs ?? [];
  return (
    <div className="space-y-3 pt-4">
      <p className="text-xs text-fg-dim">{paceLine(q.data?.hourly_rate, q.data?.max_recipients)}</p>
      <div className="max-w-sm"><AccountPicker value={accountId} onChange={setAccountId} /></div>
      {act.error && <div role="alert" className="text-xs text-err">{(act.error as Error).message}</div>}
      {q.isLoading ? (
        <div className="text-xs text-fg-dim">Loading…</div>
      ) : runs.length === 0 ? (
        <div className="text-xs text-fg-dim">No priority mass messages yet.</div>
      ) : (
        <ul className="space-y-2">
          {runs.map((r) => {
            const sent = r.counts.sent ?? 0;
            const live = r.status === "resolving" || r.status === "running";
            const notSent = (r.counts.skipped ?? 0) + (r.counts.failed ?? 0) + (r.counts.unknown ?? 0);
            return (
              <li key={r.id} className="border border-border rounded-md p-3 text-sm space-y-1">
                <div className="flex items-center gap-2">
                  <span className="font-medium">{STATUS_LABEL[r.status]}</span>
                  <span className="text-xs text-fg-dim">{new Date(r.created_at).toLocaleString()}</span>
                  <span className="ml-auto flex gap-2">
                    {live && r.stalled && (
                      <IfButton disabled={act.isPending}
                        onClick={() => act.mutate({ id: r.id, verb: "resume", accountId: r.account_id })}>Resume</IfButton>
                    )}
                    {live && (
                      <IfButton disabled={act.isPending}
                        onClick={() => act.mutate({ id: r.id, verb: "cancel", accountId: r.account_id })}>Cancel</IfButton>
                    )}
                  </span>
                </div>
                <div className="truncate text-fg-dim">
                  {r.text || "(media only)"}
                  {r.media_count > 0 && ` · ${r.media_count} media`}
                  {r.price > 0 && ` · ${fmtPrice(Math.round(r.price * 100))}`}
                </div>
                <div className="text-xs">
                  {r.status === "resolving"
                    ? "Reading the audience from OnlyFans…"
                    : `${sent.toLocaleString("en-US")} of ${r.total.toLocaleString("en-US")} sent`
                      + (notSent ? ` · ${notSent.toLocaleString("en-US")} not sent` : "")
                      + (r.excluded ? ` · ${r.excluded.toLocaleString("en-US")} excluded` : "")
                      + (r.capped ? ` · ${r.capped.toLocaleString("en-US")} over the cap` : "")}
                </div>
                {r.last_error && <div className="text-xs text-err">{r.last_error}</div>}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
