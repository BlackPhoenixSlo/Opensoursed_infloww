"use client";

import { type InfiniteData, useMutation, useQueryClient } from "@tanstack/react-query";
import { Mail, ShieldCheck } from "lucide-react";

import { IfButton, IfCard } from "@/components/ui/infloww";
import { relay } from "@/lib/relay";
import { cn } from "@/lib/utils";

import { afterWatchWrite, leakKeys } from "./leakKeys";
import {
  ACTIVE_BODY, ACTIVE_TITLE, canOffer, CONTACT_CTA, CONTACT_HELP, hiddenUntil, INACTIVE_BODY, inactiveTitle, NOTICES_NEVER, REMOVAL_STARTING,
  trackTiles, type Removal, type RemovalOffer,
} from "./removalOffer";
import { dayLabel, viewerZone, when, withSnooze, type LeakRemovalPage } from "./leakView";
import { StartRemovalPopup } from "./StartRemovalPopup";

const SPAN = "col-start-2 max-md:col-span-2 max-md:col-start-1";

export function RemovalCta({ creatorId, scopeAccountId, name, removal, offer, previews = false, open, onOpen, className }: {
  creatorId: string;
  scopeAccountId: string | null;
  name: string;
  removal: Removal | null;
  offer: RemovalOffer | null;
  previews?: boolean;
  open: boolean;
  onOpen: (open: boolean) => void;
  className?: string;
}) {
  const qc = useQueryClient();
  const snooze = useMutation({
    mutationFn: () => relay.post<{ offer_snoozed_until: string }>(
      `/admin/leaks/watches/${creatorId}/offer-snooze`, { snoozed: true }, { accountId: scopeAccountId }),
    onSuccess: async ({ offer_snoozed_until }) => {
      const watchKey = leakKeys.watch(creatorId, scopeAccountId);
      qc.removeQueries({ queryKey: leakKeys.offer(creatorId, scopeAccountId) });
      await qc.cancelQueries({ queryKey: watchKey });
      qc.setQueryData<InfiniteData<LeakRemovalPage>>(
        watchKey, (data) => data && {
          ...data,
          pages: data.pages.map((page) => withSnooze(page, offer_snoozed_until)),
        },
      );
      return afterWatchWrite(qc, creatorId);
    },
  });
  if (!removal || removal.view === "hidden") return null;
  const until = removal.offer_snoozed_until;
  const offered = canOffer(removal, offer) ? offer : null;
  if (!until && !offered && !snooze.error) return null;
  const now = new Date();
  return (
    <div className={className}>
      {until ? (
        <p role="status" className="text-[14px] text-muted">{hiddenUntil(dayLabel(until, now, viewerZone()) ?? until)}</p>
      ) : offered && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <IfButton variant="primary" size="lg" aria-haspopup="dialog" className="max-md:h-10 max-md:w-full" onClick={() => onOpen(true)}>
            <Mail className="h-4 w-4" aria-hidden />{CONTACT_CTA}
          </IfButton>
          <span className="text-[12px] text-muted">{CONTACT_HELP}</span>
        </div>
      )}
      {snooze.error && <p role="alert" className="mt-1 text-[14px] text-err">{snooze.error.message}</p>}
      {open && offered && (
        <StartRemovalPopup creatorId={creatorId} scopeAccountId={scopeAccountId} name={name} offer={offered} previews={previews}
          onClose={() => onOpen(false)} onNotNow={() => { onOpen(false); snooze.mutate(); }} />
      )}
    </div>
  );
}

export function RemovalArea({ name, removal }: { name: string; removal: Removal | null }) {
  if (!removal || removal.view === "hidden") return null;
  const now = new Date();
  const tz = viewerZone();
  const updated = removal.notices_updated_at && when(removal.notices_updated_at, now, tz);
  const active = removal.view === "track";
  const title = active ? ACTIVE_TITLE : removal.view === "starting" ? REMOVAL_STARTING : inactiveTitle(name);
  const body = active ? ACTIVE_BODY : removal.view === "starting" ? null : INACTIVE_BODY;
  const tiles = trackTiles(removal.counts);
  return (
    <IfCard aria-label="Removal" className="mt-4 min-w-0 max-md:px-4">
      <div className="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] items-start gap-x-3.5 gap-y-1 max-md:items-center max-md:gap-x-3 max-md:gap-y-1.5">
        <span className="row-span-3 grid h-9 w-9 shrink-0 place-items-center rounded-[8px] bg-accent/10 text-accent max-md:row-span-1 max-md:h-8 max-md:w-8">
          <ShieldCheck className="h-[18px] w-[18px]" aria-hidden />
        </span>
        <h3 className="flex items-center gap-2 text-[16px] font-medium text-fg">
          {active && <span aria-hidden className="h-2 w-2 shrink-0 rounded-full bg-ok" />}
          {title}
        </h3>
        {body && <p className={cn(SPAN, "text-[14px] text-fg-dim")}>{body}</p>}
        {tiles.length > 0 && (
          <dl aria-label="Removal counts" className={cn(SPAN, "mt-2 grid grid-cols-2 gap-2.5 sm:grid-cols-4")}>
            {tiles.map(([label, n]) => (
              <div key={label} className="flex flex-col-reverse rounded-[8px] bg-bg-elev-2 px-3 py-2.5">
                <dt className="text-[12px] text-fg-dim">{label}</dt>
                <dd className="text-[20px] font-medium text-fg tabular-nums">{n}</dd>
              </div>
            ))}
          </dl>
        )}
        {removal.view !== "offer" && <p className={cn(SPAN, "mt-1 text-[13px] text-muted")}>{updated ? `Notices updated ${updated}` : NOTICES_NEVER}</p>}
      </div>
    </IfCard>
  );
}
