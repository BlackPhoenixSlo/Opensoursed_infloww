import { accountPlatform, canAccount, isPlatform, type Platform } from "@/lib/platformTable";
import type { AccountMeta } from "@/lib/relay";

import { includedTargets } from "./fanOut";
import type { MassForm } from "./massMessageReducer";

type SenderRow = Pick<AccountMeta, "platform" | "live_check">;

export function massSenders<A extends SenderRow>(accounts: readonly A[], platform: Platform): A[] {
  return accounts.filter((a) => accountPlatform(a) === platform && canAccount(a, "mass_message"));
}

export function openPlatform(accounts: readonly SenderRow[], fallback: Platform): Platform {
  if (massSenders(accounts, fallback).length > 0) return fallback;
  const first = accounts.find((a) => isPlatform(accountPlatform(a)) && canAccount(a, "mass_message"));
  const platform = first && accountPlatform(first);
  return isPlatform(platform) ? platform : fallback;
}

export function massSendFrom(
  form: Pick<MassForm, "platform" | "launch" | "allModels" | "accountId" | "results">,
  roster: readonly (SenderRow & Pick<AccountMeta, "id">)[],
  isIncluded: (id: string) => boolean,
  accountMaySend: boolean,
  launchRow: SenderRow | null | undefined,
): string[] {
  if (form.launch !== null && !(launchRow && canAccount(launchRow, "mass_message"))) return [];
  if (!form.allModels) return form.accountId && accountMaySend ? [form.accountId] : [];
  return includedTargets(massSenders(roster, form.platform), isIncluded, form.results).targets;
}
