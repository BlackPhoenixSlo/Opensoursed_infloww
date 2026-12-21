"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import type { ReactNode } from "react";

import { EmptyState, IfCard } from "@/components/ui/infloww";
import { withCreator } from "@/lib/creatorHref";
import { controlReason, fanvueControl } from "@/lib/fanvueControls";
import { hubChildren, inventoryRow, landsOn, pathOf, type InventoryKey, type InventoryRow } from "@/lib/fanvueManagerRoute";
import { useManagerControl } from "@/lib/useManagerControl";

export const useCreator = () => useSearchParams()?.get("creator") ?? null;

export function FanvueGreyed({ pattern }: { pattern: InventoryKey }) {
  const st = fanvueControl(`nav#${pattern}`);
  const lead = st.status === "greyed" && st.kind === "lacks" ? "Fanvue's API doesn't offer this page." : "This page isn't wired yet.";
  return (
    <EmptyState
      kind="data"
      className="mt-24 px-6"
      text={lead}
      data-testid="fanvue-greyed"
      data-oi-reason={controlReason(st) ?? undefined}
      help={st.status === "greyed" && st.why && (
        <p data-testid="fanvue-greyed-why" className="mt-1 max-w-md text-[13px] text-fg-dim">{st.why}</p>
      )}
    />
  );
}

function HubItem({ row }: { row: InventoryRow }) {
  const c = useManagerControl(`nav#${row.pattern}`);
  if (!c) return null;
  const line = "flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2.5 text-left text-[14px]";
  if (c.greyed) {
    return (
      <li className="relative flex flex-col">
        <button type="button" className={`${line} cursor-not-allowed text-fg-dim max-sm:flex-col max-sm:items-start max-sm:gap-0.5`} {...c.props}>
          <span className="text-fg">{row.title}</span>
          <span className="text-[12px] sm:truncate">{c.text}</span>
        </button>
        {c.note}
      </li>
    );
  }
  if (!landsOn(row.pattern)) {
    return (
      <li className={`${line} text-fg-dim`}>
        <span>{row.title}</span>
        <span className="text-[12px]">Coming soon</span>
      </li>
    );
  }
  return (
    <li>
      <InventoryLink pattern={row.pattern} className={`${line} text-fg hover:bg-bg-elev-2`}>
        <span>{row.title}</span>
        <span className="text-[12px] text-accent">Open</span>
      </InventoryLink>
    </li>
  );
}

export function FanvueHub({ pattern }: { pattern: InventoryKey }) {
  return (
    <IfCard className="m-6 max-lg:m-4">
      <ul data-testid="fanvue-hub" className="flex flex-col">
        {hubChildren(pattern).map((row) => <HubItem key={row.pattern} row={row} />)}
      </ul>
    </IfCard>
  );
}

export function InventoryLink({ pattern, className, children }: { pattern: InventoryKey; className?: string; children: ReactNode }) {
  const creator = useCreator();
  const c = useManagerControl(`nav#${pattern}`);
  const row = inventoryRow(pattern);
  if (!c || !row || c.greyed) return null;
  return <Link href={withCreator(pathOf(row), creator)} className={className} {...c.props}>{children}</Link>;
}

export function HubBackLink({ hub }: { hub: InventoryKey }) {
  return (
    <InventoryLink pattern={hub} className="px-6 pt-3 text-[13px] text-accent hover:text-accent-hover max-lg:px-4">
      ← {inventoryRow(hub)?.title}
    </InventoryLink>
  );
}
