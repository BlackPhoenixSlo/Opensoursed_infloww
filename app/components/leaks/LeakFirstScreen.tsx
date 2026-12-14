"use client";

import { useState } from "react";

import { IfCard } from "@/components/ui/infloww";

import { Favicon } from "./LeakSerpPanels";
import { topSites, type NumberLine } from "./leakHero";
import type { Leak } from "./leakView";
import { RemovalCta } from "./RemovalArea";
import type { Removal, RemovalOffer } from "./removalOffer";

export function NumberLineView({ line }: { line: NumberLine }) {
  return (
    <p data-number-line className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-1 text-[14px] text-fg-dim">
      <span className="text-[32px] font-semibold leading-none text-fg tabular-nums">{line.total}</span>
      <span>{line.total === "1" ? "leak link" : "leak links"}</span>
      {line.spread && <span data-spread title="Numbered pages of one gallery count once; a site's own search pages are left out">{line.spread}</span>}
      {line.fresh && (
        <span data-fresh title="First found today" className="self-center rounded-full bg-err px-2 py-0.5 text-[12px] font-semibold text-white">
          {line.fresh}
        </span>
      )}
      {line.live !== null && <span>· <span className="font-medium text-fg tabular-nums">{line.live}</span> live now</span>}
    </p>
  );
}

function TopSites({ leaks, more }: { leaks: Leak[]; more: boolean }) {
  const { top, sites } = topSites(leaks);
  if (!top.length) return null;
  const max = top[0].n;
  return (
    <IfCard aria-label="Top sites" title="Top sites" className="min-w-0 max-md:px-4"
      extra={<span className="text-[13px] text-muted">{more ? "Leaks in loaded results" : "Leaks per site"} · top {top.length} of {sites}{more ? "+" : ""}</span>}>
      <ol className="mt-3 flex flex-col gap-2.5">
        {top.map((s) => (
          <li key={s.site} data-site={s.site} className="grid grid-cols-[minmax(0,1fr)_minmax(64px,40%)_2rem] items-center gap-3 text-[14px] text-fg">
            <span className="flex min-w-0 items-center gap-2"><Favicon site={s.site} /><span className="truncate">{s.site}</span></span>
            <span aria-hidden="true" className="h-2 overflow-hidden rounded-full bg-bg-elev-2">
              <span className="block h-full rounded-full bg-err/70" style={{ width: `${(s.n / max) * 100}%` }} />
            </span>
            <span className="text-right tabular-nums">{s.n}</span>
          </li>
        ))}
      </ol>
    </IfCard>
  );
}

export function LeakHero({ creatorId, scopeAccountId, name, previews, removal, offer, leaks, more }: {
  creatorId: string;
  scopeAccountId: string | null;
  name: string;
  previews: boolean;
  removal: Removal | null;
  offer: RemovalOffer | null;
  leaks: Leak[] | null;
  more: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div data-hero className="grid min-w-0 gap-4">
      <RemovalCta creatorId={creatorId} scopeAccountId={scopeAccountId} name={name} removal={removal} offer={offer} previews={previews}
        open={open} onOpen={setOpen} />
      <TopSites leaks={leaks ?? []} more={more} />
    </div>
  );
}
