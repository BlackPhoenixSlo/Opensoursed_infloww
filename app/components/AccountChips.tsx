"use client";


import { IfNativeSelect } from "@/components/ui/ifControls";
import { cn } from "@/lib/utils";
import { useAccounts, useActiveAccounts } from "@/hooks/useAccounts";
import type { AccountMeta } from "@/lib/relay";

export function AccountChips({
  accountId,
  onChange,
  className,
  accounts: given,
}: {
  accountId: string | null;
  onChange: (id: string) => void;
  className?: string;
  accounts?: AccountMeta[];
}) {
  const active = useActiveAccounts();
  const accounts = given ?? active;
  // Keep the picker when the selected model dropped out of the list (session lost): a lone remaining option must stay pickable.
  const stranded = accountId !== null && !accounts.some((a) => a.id === accountId);
  const all = useAccounts().data?.accounts;
  const strandedMeta = stranded ? all?.find((a) => a.id === accountId) : undefined;
  const options = strandedMeta ? [strandedMeta, ...accounts] : accounts;
  if (options.length === 0) return null;
  return (
    <IfNativeSelect
      aria-label="Creator"
      value={accountId ?? ""}
      onChange={(e) => onChange(e.target.value)}
      className={cn("w-auto max-w-[14rem]", className)}
    >
      {options.map((a) => (
        <option key={a.id} value={a.id}>
          {a.nickname || a.id}
        </option>
      ))}
    </IfNativeSelect>
  );
}
