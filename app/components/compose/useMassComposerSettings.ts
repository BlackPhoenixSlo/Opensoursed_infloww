import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { pushNotice } from "@/lib/notices";
import { relay } from "@/lib/relay";

export type MassComposerKind = "standard" | "priority";

export interface PriorityMassSettings {
  includes: string[];
  excludes: string[];
}

export interface StandardMassSettings extends PriorityMassSettings {
  smartInclude: number[];
  smartExclude: number[];
  onlineOnly: boolean;
  unreadLimit: string;
  recentChatHours: string;
  recentChatLimit: string;
  recentSentOn: boolean;
  recentSentDays: string;
  excludeRepliedHours: string;
  excludeInboundHours: string;
  unsendAfterHours: string;
  minTotalSpent: string;
  minTipped: string;
  subscribedOverMonths: string;
  expiredOverDays: string;
  funnelId: number | null;
}

export interface MassComposerSettingsResp<T> {
  account_id: string;
  kind: MassComposerKind;
  settings: T | null;
  updated_at: string | null;
}

export const SETTINGS_SAVED_NOTICE = "Settings saved — next time you open this for this Creator, they will load automatically";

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
