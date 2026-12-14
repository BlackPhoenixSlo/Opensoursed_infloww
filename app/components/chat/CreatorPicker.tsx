"use client";

import { useState } from "react";
import { ChevronDown, MessageCircleMore, Reply, Search } from "lucide-react";

import { CreatorPlatformBadge } from "@/components/shell/PlatformBadge";
import { AccountAvatarPicture } from "@/components/ui/AccountAvatarPicture";
import { useLiveMark } from "@/hooks/useDataAge";
import { useModelGroups } from "@/lib/modelGroups";
import { MP } from "@/lib/messagesPro";
import type { AccountMeta } from "@/lib/relay";
import { cn } from "@/lib/utils";
import { creatorListRows, MarkDot, type CreatorListRow } from "./CreatorList";

const L = MP.ours.CreatorList;
const nameOf = (a: AccountMeta) => a.nickname || a.id;

export function CreatorPicker({ rows, top, menuProps, onPick }: {
  rows: CreatorListRow[];
  top: number;
  menuProps: { id: string };
  onPick: (accountId: string) => void;
}) {
  const groups = useModelGroups()?.groups ?? [];
  const [query, setQuery] = useState("");
  const [groupId, setGroupId] = useState("");
  const group = groups.find((g) => g.id === groupId);
  const shown = creatorListRows(rows, query, group?.accountIds);
  return (
    <section
      {...menuProps}
      aria-label="Creator picker"
      style={{ top }}
      className="fixed inset-x-0 bottom-0 z-50 flex flex-col overflow-y-auto bg-[var(--inf-window,var(--color-bg))]"
    >
      <div className={cn(L.body, "w-full mx-auto my-auto flex flex-col")}>
        <div className={cn(L.head, "flex flex-wrap items-center")}>
          <h2 className={cn(L.title, "mr-auto text-fg/90")}>My Creator list</h2>
          {groups.length > 0 && (
            <label className={cn(L.field, L.select, "relative flex items-center border-fg-dim/40 text-fg-dim focus-within:border-accent")}>
              <select
                value={groupId}
                onChange={(e) => setGroupId(e.target.value)}
                aria-label="Select groups"
                className="min-w-0 flex-1 appearance-none bg-transparent text-fg/85 outline-none"
              >
                <option value="">Select groups</option>
                {groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
              </select>
              <ChevronDown aria-hidden className="pointer-events-none size-4 flex-none" />
            </label>
          )}
          <label className={cn(L.field, L.search, "flex items-center border-fg-dim/40 text-fg-dim focus-within:border-accent")}>
            <input
              autoFocus
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search by Creator name"
              aria-label="Search by Creator name"
              className="min-w-0 flex-1 bg-transparent text-fg outline-none placeholder:text-fg-dim"
            />
            <Search aria-hidden className="size-4 flex-none" />
          </label>
        </div>
        {shown.length === 0 ? (
          <p className="text-fg-dim">{query.trim() ? `No Creator matches “${query.trim()}”` : "No Creator in this group"}</p>
        ) : (
          <div className={cn(L.grid, "grid")}>
            {shown.map((r) => (
              <CreatorCard key={r.account.id} row={r} onPick={() => onPick(r.account.id)} />
            ))}
          </div>
        )}
        <p className={cn(L.hint, "text-center bg-fg-dim/20 text-fg/85")}>Click on a Creator to start messaging</p>
      </div>
    </section>
  );
}

function CreatorCard({ row, onPick }: { row: CreatorListRow; onPick: () => void }) {
  const { account, opened, circle, amber } = row;
  const mark = useLiveMark(account);
  return (
    <button
      type="button"
      onClick={onPick}
      title={mark?.title}
      className={cn(L.card, "relative flex items-center overflow-hidden text-left border-fg-dim/35 bg-bg-elev-1 hover:border-accent")}
    >
      <span aria-hidden className="relative flex flex-none">
        <span className={cn(L.avatar, "overflow-hidden flex-none")}>
          <AccountAvatarPicture account={account} letters={2} initialClassName="" sizePx={26} />
        </span>
        {mark && <MarkDot mark={mark} />}
      </span>
      <span className={cn(L.text, "flex min-w-0 flex-col")}>
        <span className="flex min-w-0 items-center gap-1.5">
          <span className={cn(L.name, "min-w-0 truncate text-fg/90")}>{nameOf(account)}</span>
          <CreatorPlatformBadge account={account} always />
        </span>
        {(circle?.kind === "count" || amber?.kind === "count") && (
          <span className={cn(L.pills, "flex items-center")}>
            {circle?.kind === "count" && <>{" "}<span className={cn(L.pill, "inline-flex items-center bg-err/80 text-white")}>
              <MessageCircleMore aria-hidden className={L.pillIcon} />{circle.text} <span className="sr-only">unread</span>
            </span></>}
            {amber?.kind === "count" && <>{" "}<span data-badge="owe" className={cn(L.pill, "inline-flex items-center bg-warn text-neutral-950")}>
              <Reply aria-hidden className={L.pillIcon} />{amber.text} <span className="sr-only">awaiting reply</span>
            </span></>}
          </span>
        )}
      </span>
      {opened && <>{" "}<span className={cn(L.opened, "absolute bg-accent text-white")}>Opened</span></>}
      {mark && <>{" "}<span className="sr-only">{mark.srText}</span></>}
    </button>
  );
}
