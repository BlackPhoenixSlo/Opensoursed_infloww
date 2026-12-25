import type { ReactNode } from "react";

import type { UncountedEntry } from "@/hooks/useStats";

type Entries = readonly (UncountedEntry | undefined)[];

export const nothingCounted = (entries: Entries, cents: number): boolean =>
  cents === 0 && entries.some((e) => e && (e.state === "not_read_yet" || (e.events ?? 0) > 0));

export function UncountedSales({ entries, cents, brief, children }: {
  entries: Entries; cents: number; brief?: boolean; children?: ReactNode;
}) {
  const none = nothingCounted(entries, cents);
  const seen = entries.reduce((a, e) => a + (e?.events ?? 0), 0);
  const line = seen > 0 ? `${seen} ${none ? "" : "more "}recent ${seen === 1 ? "sale" : "sales"} seen, amount not known yet`
    : none ? "Recent sales not checked yet" : null;
  return (
    <>
      {none ? <span className="whitespace-normal text-[length:min(1em,20px)] leading-tight">Not counted yet</span> : children}
      {line && !brief && (
        <span data-uncounted className="block whitespace-normal text-[12px] font-normal leading-[17px] tracking-normal text-fg-dim">{line}</span>
      )}
    </>
  );
}
