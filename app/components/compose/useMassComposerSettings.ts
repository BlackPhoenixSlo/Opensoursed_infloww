import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { pushNotice } from "@/lib/notices";
import { relay } from "@/lib/relay";

import type { StandardFilterSettings } from "./massMessageReducer";

export type MassComposerKind = "standard" | "priority";

export interface PriorityMassSettings {
  includes: string[];
  excludes: string[];
}

export type StandardMassSettings = PriorityMassSettings & {
  smartInclude: number[];
  smartExclude: number[];
} & StandardFilterSettings;

export interface MassComposerSettingsResp<T> {
  account_id: string;
  kind: MassComposerKind;
  settings: T | null;
  updated_at: string | null;
}

export const SETTINGS_SAVED_NOTICE = "Settings saved — next time you open this for this Creator, they will load automatically";
export const SETTINGS_FAILED = "Couldn't load the Creator's saved settings — reopen to retry";
export const SETTINGS_LOADING = "Loading the Creator's saved settings…";

export const massComposerSettingsKey = (accountId: string | null, kind: MassComposerKind) =>
  ["mass-composer-settings", accountId ?? "", kind] as const;

export function useMassComposerSettings<T>(accountId: string | null, kind: MassComposerKind) {
  return useQuery<MassComposerSettingsResp<T>>({
    queryKey: massComposerSettingsKey(accountId, kind),
    enabled: !!accountId,
    queryFn: () =>
      relay.get<MassComposerSettingsResp<T>>(
        `/admin/mass-composer-settings?account_id=${encodeURIComponent(accountId!)}&kind=${kind}`,
      ),
  });
}

export function useSaveMassComposerSettings<T>(kind: MassComposerKind) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ accountId, settings }: { accountId: string; settings: T }) =>
      relay.put<MassComposerSettingsResp<T>>(
        `/admin/mass-composer-settings?account_id=${encodeURIComponent(accountId)}`,
        { kind, settings },
      ),
    onSuccess: (resp, vars) => {
      qc.setQueryData(massComposerSettingsKey(vars.accountId, kind), resp);
      pushNotice({ id: `mass-settings-saved:${Date.now()}`, label: "Settings saved", text: SETTINGS_SAVED_NOTICE });
    },
  });
}
