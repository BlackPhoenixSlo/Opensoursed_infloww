"use client";


import { useCallback, useMemo } from "react";
import { keepPreviousData, skipToken, useQuery } from "@tanstack/react-query";

import { cellMode } from "@/lib/cellFlag";
import { cellIsDown, loadCellMap } from "@/lib/cellMap";
import { relay } from "@/lib/relay";
import { useScope } from "@/contexts/ScopeContext";
import { usePrincipalId } from "@/hooks/useEmployeeKey";
import { zoneOffsetNow } from "@/lib/creatorClock";
import { browserTimeZone, type WeekStart } from "@/lib/shiftsClock";

export type FeatureFlag = "fansly_manager" | "fanvue_manager" | "leak_tracker" | "privacy_manager";
export type FeatureFlags = Record<FeatureFlag, boolean>;

export interface AppliedSettings {
  /** `null` zones mean "use the browser's". `hide_trial_popup`: Settings › Preferences "Disable free trial popup". */
  preferences: { tz: string | null; report_tz: string | null; week_start: WeekStart; hide_trial_popup?: boolean };
  messaging: {
    ai_translation: boolean; manual_only?: boolean; translate_on_send?: boolean; ppv_levels?: boolean; default_fan_note?: string;
    fan_note_ai_labels?: Record<string, string>;
  };
  permissions: {
    enforced: boolean; pages: string[] | null; scope: "all" | "self"; opt_in?: string[]; denied_actions?: string[];
    denied_cards?: string[];
  };
  flags: Omit<FeatureFlags, "fanvue_manager"> & { fanvue_manager?: boolean };
  vault?: { fresh_filter?: boolean };
  scripts?: { sequences_only?: boolean };
  sales_archive?: boolean;
  login_devices?: boolean;
  reports?: { creator_cols: string[] | null; spenders_pct?: boolean };
}

export const APPLIED_SETTINGS_KEY = ["applied-settings"] as const;

export function appliedQuery(principalId: string, accountId: string | null) {
  return {
        // principal in the key: a stale tab of the previous login must never write into this login's settings
    queryKey: [...APPLIED_SETTINGS_KEY, principalId, accountId],
    queryFn: () => cellMode() && !accountId
      ? loadCellMap().then((m) => relay.get<AppliedSettings>("/admin/settings/applied", { cellId: m.control }))
      : relay.get<AppliedSettings>("/admin/settings/applied", { accountId }),
    staleTime: 60_000,
    refetchOnWindowFocus: false,
    placeholderData: keepPreviousData,
  };
}

const IDLE_CONTROL_KEY = ["applied-settings-control-idle"] as const;

function controlAppliedQuery(principalId: string, accountId: string) {
  return {
    queryKey: [...APPLIED_SETTINGS_KEY, principalId, "control", accountId],
    queryFn: () => loadCellMap().then((m) =>
      relay.get<AppliedSettings>(`/admin/settings/applied?scope_account=${encodeURIComponent(accountId)}`, { cellId: m.control })),
    staleTime: 60_000,
    refetchOnWindowFocus: false,
    placeholderData: undefined,
  };
}

export function useAppliedSettings() {
  const principalId = usePrincipalId();
  const { accountId } = useScope();
  const controlRead = cellMode() && accountId !== null;
  const baseQuery = appliedQuery(principalId, accountId);
  const q = useQuery<AppliedSettings>({
    ...baseQuery,
    placeholderData: controlRead ? undefined : baseQuery.placeholderData,
  });
  const control = useQuery<AppliedSettings>({
    ...(controlRead
      ? controlAppliedQuery(principalId, accountId)
      : { queryKey: IDLE_CONTROL_KEY, queryFn: skipToken }),
    placeholderData: undefined,
    enabled: controlRead,
    subscribed: controlRead,
  });
  const leak = controlRead ? control.data?.flags?.leak_tracker : undefined;
  const leakTrackerPending = controlRead && control.isPending;
  const qData = controlRead ? q.data : undefined;
  const data = useMemo(
    () => (qData && leak !== undefined && leak !== qData.flags?.leak_tracker
      ? { ...qData, flags: { ...qData.flags, leak_tracker: leak } }
      : qData),
    [qData, leak],
  );
  return useMemo(() => {
    if (!controlRead) return { ...q, leakTrackerPending: false };
    if (!q.data && q.isError && cellIsDown(q.error) && control.data) {
      return { ...control, refetch: q.refetch, leakTrackerPending: false };
    }
    if (!q.data || !data || data === q.data) return { ...q, leakTrackerPending };
    return { ...q, data, leakTrackerPending };
  }, [controlRead, q, data, control, leakTrackerPending]);
}

export function useAppliedSettingsAfterMount(enabled: boolean): { settings?: AppliedSettings; failed: boolean; retry: () => void; key: string } {
  const { accountId } = useScope();
  const query = appliedQuery(usePrincipalId(), accountId);
    // a restored snapshot counts fresh for 60 s and another tab may have re-saved a stale one, so decisions need this mount's own read
  const q = useQuery<AppliedSettings>({ ...query, staleTime: 0, enabled });
  const answered = !q.isError && q.isFetchedAfterMount && !q.isPlaceholderData;
  const { refetch } = q;
  const retry = useCallback(() => void refetch(), [refetch]);
  return { settings: answered ? q.data : undefined, failed: q.isError, retry, key: JSON.stringify(query.queryKey) };
}

export function useTranslationAllowed(accountId: string | null): boolean | undefined {
  return useQuery<AppliedSettings>(appliedQuery(usePrincipalId(), accountId)).data?.messaging?.ai_translation;
}

export function useTranslationGate(accountId: string | null): { auto: boolean; manual: boolean } {
  const q = useQuery<AppliedSettings>(appliedQuery(usePrincipalId(), accountId));
  if (q.isPlaceholderData) return { auto: false, manual: false };
  const auto = q.data?.messaging?.ai_translation === true;
  return { auto, manual: auto || q.data?.messaging?.manual_only === true };
}

export function useTranslateOnSend(accountId: string | null): boolean {
  return useQuery<AppliedSettings>({
    ...appliedQuery(usePrincipalId(), accountId),
    placeholderData: undefined,
    refetchOnMount: false,
  }).data?.messaging?.translate_on_send === true;
}

export function useVaultFreshFilter(accountId: string | null): boolean {
  return useQuery<AppliedSettings>({ ...appliedQuery(usePrincipalId(), accountId), placeholderData: undefined }).data?.vault?.fresh_filter === true;
}

export function usePpvLevels(accountId: string | null): boolean {
  return useQuery<AppliedSettings>(appliedQuery(usePrincipalId(), accountId)).data?.messaging?.ppv_levels === true;
}

export const DEFAULT_FAN_NOTE = "Recent:\nIntr:\nJob:\nRel:\nKinks:";

export function useDefaultFanNote(accountId: string | null): { template: string; aiLabels: Record<string, string> } | undefined {
  const data = useQuery<AppliedSettings>({ ...appliedQuery(usePrincipalId(), accountId), placeholderData: undefined }).data;
  return data && {
    template: data.messaging?.default_fan_note || DEFAULT_FAN_NOTE,
    aiLabels: data.messaging?.fan_note_ai_labels ?? {},
  };
}

export function useScriptsSequencesOnly(accountId: string | null): boolean {
  return useQuery<AppliedSettings>(appliedQuery(usePrincipalId(), accountId)).data?.scripts?.sequences_only === true;
}

export function useLeftCreatorSalesEnabled(): boolean {
  return useQuery<AppliedSettings>(appliedQuery(usePrincipalId(), null)).data?.sales_archive === true;
}

export function useLoginDevices(): boolean {
  return useQuery<AppliedSettings>(appliedQuery(usePrincipalId(), null)).data?.login_devices === true;
}

export function useReportTimeZone(accountId: string | null): string | null {
  return useQuery<AppliedSettings>(appliedQuery(usePrincipalId(), accountId)).data?.preferences?.report_tz ?? null;
}

export function useAgencyTimeZone(): string {
  const stored = useAppliedSettings().data?.preferences?.tz;
  return stored && zoneOffsetNow(stored) ? stored : browserTimeZone();
}

export function useWeekStart(): WeekStart {
  return useAppliedSettings().data?.preferences?.week_start ?? "monday";
}
