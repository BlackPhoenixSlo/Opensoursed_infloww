import { accountPlatform, canAccount, type Platform } from "@/lib/platform";
import type { AccountMeta } from "@/lib/relay";

import { includedTargets } from "./fanOut";
import type { MassForm } from "./massMessageReducer";

type SenderRow = Pick<AccountMeta, "platform" | "live_check">;

export function massSenders<A extends SenderRow>(accounts: readonly A[], platform: Platform): A[] {
  return accounts.filter((a) => accountPlatform(a) === platform && canAccount(a, "mass_message"));
}

export function massSendFrom(
  form: Pick<MassForm, "platform" | "launch" | "allModels" | "accountId" | "results">,
  roster: readonly (SenderRow & Pick<AccountMeta, "id">)[],
  isIncluded: (id: string) => boolean,
  accountMaySend: boolean,
  launchRow: SenderRow | null,
): string[] {
  if (form.launch !== null && !(launchRow && canAccount(launchRow, "mass_message"))) return [];
  if (!form.allModels) return form.accountId && accountMaySend ? [form.accountId] : [];
  return includedTargets(massSenders(roster, form.platform), isIncluded, form.results).targets;
}
