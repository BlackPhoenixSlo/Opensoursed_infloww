"use client";

import { ExternalLink, Folder } from "lucide-react";

import { IF_TABLE } from "@/components/ui/infloww";
import { cn } from "@/lib/utils";

import { Pill } from "./LeakList";
import { siteParts } from "./leakTable";
import { firstSeen, type Leak } from "./leakView";

export function LeakMegaList({ name, leaks, now, tz }: { name: string; leaks: Leak[]; now: Date; tz: string }) {
  if (!leaks.length) return <p className="mt-3 py-6 text-[14px] text-muted">No Mega packs found yet.</p>;
  return (
    <>
      <p className="py-3.5 text-[14px] text-muted">Mega packs with {name}&apos;s content. Each link opens the page with the Mega button.</p>
      <ul aria-label={`${name} Mega`} className="-mx-6 max-md:-mx-4">
        {leaks.map((l) => {
          const { host, path } = siteParts(l.url, l.leak_site);
          return (
            <li key={l.leak_id} data-leak={l.leak_id}
              className={cn(IF_TABLE.row, "flex items-center gap-3 px-6 py-3 last:border-b-0 max-md:flex-wrap max-md:px-4")}>
              <Folder aria-hidden="true" className="h-4 w-4 shrink-0 text-fg-dim" />
              <a href={l.url} target="_blank" rel="noreferrer noopener" title={l.url}
                className="flex min-w-0 flex-1 flex-col leading-tight text-fg hover:text-accent">
                <span className="inline-flex items-center gap-1.5 truncate">{l.title || host}<ExternalLink aria-hidden="true" className="h-3.5 w-3.5 shrink-0" /></span>
                <span className="truncate text-[12px] text-muted">{host}{path}</span>
              </a>
              <Pill pill={l.pill} />
              <span className="whitespace-nowrap text-[12px] text-muted">{firstSeen(l.first_seen_at, now, tz)}</span>
            </li>
          );
        })}
      </ul>
    </>
  );
}
