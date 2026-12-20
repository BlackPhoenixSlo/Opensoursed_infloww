"use client";


import type { ReactNode } from "react";

import { AllModelsPill, CreatorColumn, type AllPick } from "@/components/of-manager/CreatorColumn";
import { AccountAvatarPicture } from "@/components/ui/AccountAvatarPicture";
import { IfCreatorSelect } from "@/components/ui/infloww";
import { usePageCreator } from "@/contexts/PageCreatorContext";
import type { AccountMeta, WatcherAccount } from "@/lib/relay";
import { cn } from "@/lib/utils";

export type CreatorPick = {
  accounts: AccountMeta[];
  value: string | null;
  onChange: (accountId: string) => void;
  all?: Omit<AllPick, "on">;
  phoneChips?: boolean;
  watchers?: WatcherAccount[];
  notes?: Record<string, string>;
  chips?: Record<string, string>;
  badges?: Record<string, CreatorBadge>;
};

export type CreatorBadge = { count: number; label: string; dot?: "info" | "pink" };

function CreatorChips({ accounts, value, onChange, all, badges, chips }: Pick<CreatorPick, "accounts" | "value" | "onChange" | "all" | "badges" | "chips">) {
  return (
    <div role="group" aria-label="Creators" className="flex gap-2 overflow-x-auto px-4 py-2 [scrollbar-width:none]">
      {all && <AllModelsPill label="All creators" on={value === null} pick={all.pick} className="h-9" testId="creator-chip-all" />}
      {accounts.map((a) => {
        const name = a.nickname || a.id;
        const b = badges?.[a.id];
        const on = value === a.id;
        return (
          <button key={a.id} type="button" onClick={() => onChange(a.id)} aria-current={on || undefined} aria-label={[name, b?.label, chips?.[a.id]].filter(Boolean).join(", ")}
            data-testid="creator-chip"
            className={cn("inline-flex h-9 shrink-0 items-center gap-1.5 rounded-full pl-1 pr-3 text-[14px]",
              on ? "bg-accent/25 text-fg" : "bg-bg-elev-2 text-fg")}>
            <span className="block h-7 w-7 shrink-0 overflow-hidden rounded-full">
              <AccountAvatarPicture account={a} letters={1} initialClassName="text-xs font-semibold" sizePx={28} />
            </span>
            {name.trim().split(/\s+/)[0] || name}
            {b && b.count > 0 && (
              <span className="rounded-full bg-[#FF7C71] px-1.5 text-[11px] font-medium leading-4 text-white tabular-nums">{b.count}</span>
            )}
            {b?.dot && <span aria-hidden className={cn("h-2 w-2 rounded-full", b.dot === "pink" ? "bg-pink" : "bg-info")} />}
            {chips?.[a.id] && <span data-testid="of-creator-chip" className="shrink-0 rounded-full border border-border px-1.5 text-[10px] text-fg-dim">{chips[a.id]}</span>}
          </button>
        );
      })}
    </div>
  );
}

function HeaderSelect({ creators, className }: { creators: CreatorPick; className?: string }) {
  const { accounts, value, onChange, all, watchers, chips } = creators;
  usePageCreator(value ?? (all ? null : undefined));
  if (accounts.length === 0) return null;
  return (
    <IfCreatorSelect
      accounts={accounts}
      value={value}
      onChange={onChange}
      onAll={all?.pick}
      watchers={watchers}
      chips={chips}
      className={cn("w-[200px]", className)}
    />
  );
}

export function CreatorRail({ creators, top = "48px", mode = "rail", className, children }: {
  creators: CreatorPick;
  top?: string;
  mode?: "rail" | "header-select";
  className?: string;
  children?: ReactNode;
}) {
  const { accounts, value, onChange, all, phoneChips, watchers, notes, chips, badges } = creators;
  if (mode === "header-select") return <HeaderSelect creators={creators} className={className} />;
  return (
    <div className="flex min-h-0 min-w-0 flex-1 md:flex-initial md:h-[calc(var(--vvh)-var(--shell-top))]" style={{ ["--shell-top" as string]: `calc(var(--chrome-top) + ${top})` }}>
      <CreatorColumn
        accounts={accounts}
        value={value}
        onChange={onChange}
        all={all && { ...all, on: value === null }}
        headerMenu
        watchers={watchers}
        notes={notes}
        chips={chips}
        className="md:flex w-[200px] border-r border-border"
      />
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        {accounts.length > 0 && phoneChips && (
          <div className="border-b border-border md:hidden">
            <CreatorChips accounts={accounts} value={value} onChange={onChange} all={all} badges={badges} chips={chips} />
          </div>
        )}
        {accounts.length > 0 && !phoneChips && (
          <div className="border-b border-border px-4 py-2 md:hidden">
            <IfCreatorSelect accounts={accounts} value={value} onChange={onChange} onAll={all?.pick} watchers={watchers} chips={chips} />
          </div>
        )}
        <div className={cn("min-h-0 min-w-0 flex-1 md:overflow-y-auto", className)}>{children}</div>
      </div>
    </div>
  );
}
