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
  variant = "chips",
}: {
  accountId: string | null;
  onChange: (id: string) => void;
  className?: string;
  accounts?: AccountMeta[];
  variant?: "chips" | "select";
}) {
  const active = useActiveAccounts();
  const accounts = given ?? active;
  // Keep the picker when the selected model dropped out of the list (session lost): a lone remaining option must stay pickable.
  const stranded = accountId !== null && !accounts.some((a) => a.id === accountId);
  const all = useAccounts().data?.accounts;
  if (variant === "select") {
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
  if (accounts.length === 0 || (accounts.length <= 1 && !stranded)) return null;
  return (
    <div className={cn("flex items-center gap-1.5 flex-wrap", className)}>
      <span className="text-[10px] uppercase tracking-wide text-fg-dim mr-1">Account</span>
      {accounts.map((a) => {
        const picked = accountId === a.id;
        return (
          <button
            key={a.id}
            type="button"
            aria-pressed={picked}
            onClick={() => onChange(a.id)}
            className={cn(
              "px-2.5 py-1 rounded-full text-xs border transition-colors",
              picked
                ? "bg-accent text-white border-accent"
                : "bg-bg-elev-1 text-fg-dim border-border hover:text-fg hover:border-fg-dim",
            )}
          >
            {a.nickname || a.id}
          </button>
        );
      })}
    </div>
  );
}
