"use client";

import { useState, type ReactNode } from "react";
import { Search } from "lucide-react";

import { CheckRow, ListColumn, SYSTEM_AUDIENCES, type FanList } from "@/components/audience/fanLists";
import { IfCard } from "@/components/ui/infloww";
import type { SmartList } from "@/hooks/useSmartLists";

export interface SmartAudience {
  lists: SmartList[];
  include: ReadonlySet<number>;
  exclude: ReadonlySet<number>;
  onToggleInclude: (id: number) => void;
  onToggleExclude: (id: number) => void;
}

const matches = (name: string, q: string) => name.toLowerCase().includes(q.trim().toLowerCase());

export function SendToCard({
  customLists, listsLoading, includes, excludes, onToggleInclude, onToggleExclude,
  showLists = true, systemExcludes = true, smart, includeExtra, excludeExtra, disabled,
}: {
  customLists: FanList[];
  listsLoading: boolean;
  includes: Set<string>;
  excludes: Set<string>;
  onToggleInclude: (id: string) => void;
  onToggleExclude: (id: string) => void;
  showLists?: boolean;
  systemExcludes?: boolean;
  smart?: SmartAudience;
  includeExtra?: ReactNode;
  excludeExtra?: ReactNode;
  disabled?: boolean;
}) {
  return (
    <IfCard title="Send to" collapsible disabled={disabled}>
      <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Column title="Include" extra={includeExtra}>
          {(q) => (
            <>
              {SYSTEM_AUDIENCES.filter((a) => matches(a.label, q)).map((a) => (
                <CheckRow key={a.id} checked={includes.has(a.id)} onChange={() => onToggleInclude(a.id)} label={a.label} />
              ))}
              {showLists && (
                <CustomRows lists={customLists} loading={listsLoading} q={q} selected={includes} onToggle={onToggleInclude} />
              )}
              {smart && <SmartRows lists={smart.lists} q={q} selected={smart.include} onToggle={smart.onToggleInclude} />}
            </>
          )}
        </Column>
        <Column title="Exclude" top={excludeExtra}>
          {(q) => (
            <>
              {systemExcludes && SYSTEM_AUDIENCES.filter((a) => matches(a.label, q)).map((a) => (
                <CheckRow key={a.id} checked={excludes.has(a.id)} onChange={() => onToggleExclude(a.id)} label={a.label} />
              ))}
              {showLists && (
                <CustomRows lists={customLists} loading={listsLoading} q={q} selected={excludes} onToggle={onToggleExclude} />
              )}
              {smart && <SmartRows lists={smart.lists} q={q} selected={smart.exclude} onToggle={smart.onToggleExclude} />}
            </>
          )}
        </Column>
      </div>
    </IfCard>
  );
}

function Column({ title, top, extra, children }: {
  title: string;
  top?: ReactNode;
  extra?: ReactNode;
  children: (q: string) => ReactNode;
}) {
  const [q, setQ] = useState("");
  return (
    <div role="group" aria-label={title} className="rounded-md border border-border">
      <div className="border-b border-border px-3 py-2 text-[14px] font-medium text-fg">{title}</div>
      <div className="space-y-2 p-3">
        {top}
        <div className="flex items-center rounded border border-border">
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="input search text"
            aria-label={`Search ${title}`}
            className="h-8 min-w-0 flex-1 bg-transparent px-2 text-[14px] text-fg outline-none max-md:text-base" />
          <Search aria-hidden className="mx-2 h-4 w-4 text-fg-dim" />
        </div>
        <div className="flex max-h-72 flex-col overflow-y-auto pr-1">{children(q)}</div>
        {extra}
      </div>
    </div>
  );
}

function CustomRows({ lists, loading, q, selected, onToggle }: {
  lists: FanList[];
  loading: boolean;
  q: string;
  selected: Set<string>;
  onToggle: (id: string) => void;
}) {
  if (loading || lists.length === 0) {
    return <ListColumn lists={lists} loading={loading} selected={selected} onToggle={onToggle} emptyLabel="No custom lists." />;
  }
  return (
    <>
      {lists.filter((l) => matches(l.name || `List #${l.id}`, q)).map((l) => {
        const id = String(l.id);
        return (
          <CheckRow key={id} checked={selected.has(id)} onChange={() => onToggle(id)}
            label={l.name || `List #${id}`} sub={`${l.usersCount ?? 0} fans in the list`} />
        );
      })}
    </>
  );
}

function SmartRows({ lists, q, selected, onToggle }: {
  lists: SmartList[];
  q: string;
  selected: ReadonlySet<number>;
  onToggle: (id: number) => void;
}) {
  return (
    <>
      {lists.filter((l) => matches(l.name, q)).map((l) => (
        <CheckRow key={`smart-${l.id}`} checked={selected.has(l.id)} onChange={() => onToggle(l.id)}
          label={l.name} sub="Smart List" />
      ))}
    </>
  );
}
