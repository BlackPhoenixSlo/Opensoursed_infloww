"use client";

import { useEffect, useId, useState } from "react";
import { Mail } from "lucide-react";

import { TableSkeleton } from "@/components/ui/Skeleton";
import { IfButton, IfModal, ifButtonClass } from "@/components/ui/infloww";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { cn } from "@/lib/utils";

import { offerGate, Player, useOfferRead, type OfferRead } from "./offerVideo";
import { useGoogleLeaks, useWatchLeaks } from "./leakRead";
import { creatorHandle, slug } from "./creatorIdentity";
import { loadedLeaks } from "./leakTable";
import { dayLabel, viewerZone } from "./leakView";
import { RemovalSlider, SiteBadge } from "./RemovalSlider";
import { asPreviewLeak, rankedPreviewLeaks, SLIDER_LIVE, type SlideLeak } from "./removalCompare";
import { MockGone, MockLive } from "./SitePage";
import { buildMock } from "./siteMock";
import {
  foundLine, leadLine, MESSAGE_TEAM, NOT_NOW, POPUP_BODY, POPUP_HELP, popupTitle,
} from "./removalOffer";

const PHONE = "(max-width: 639px)";

function Results({ read }: { read: OfferRead }) {
  const now = new Date();
  const checked = read.last_checked_at && dayLabel(read.last_checked_at, now, viewerZone());
  const found = read.counts && foundLine(read.counts);
  return (
    <section data-section="results" aria-label="Results">
      <p className="text-[20px] text-fg">
        {found ? <><span className="font-semibold">{found[0]}</span>, {found[1]}</> : leadLine(read.offer)}
      </p>
      <p className="mt-2 text-[14px] text-fg-dim">{POPUP_BODY}</p>
      <p className="mt-2 text-[13px] text-muted">{checked ? `Last checked ${checked}` : "Not checked yet"}</p>
    </section>
  );
}

function TopLeak({ creatorId, scopeAccountId, name, handle, seed, found }: {
  creatorId: string; scopeAccountId: string | null; name: string; handle: string; seed: number; found: SlideLeak[];
}) {
  const mock = buildMock({ seed, name, handle, leaks: found });
  const ctx = { accountId: creatorId, scopeAccountId };
  return (
    <section data-section="top-leak" data-mock={mock.site} aria-label="Top Leak, before and after" className="min-w-0">
      <div className="mb-2 flex min-w-0 items-center gap-2">
        <SiteBadge site={mock.host} />
        <span className="shrink-0 text-[14px] font-medium text-fg">Top Leak, before and after</span>
        <span className="ml-auto min-w-0 truncate text-[12px] text-muted">Example · {mock.host}</span>
      </div>
      <RemovalSlider start={SLIDER_LIVE} tall caption={mock.note}
        layers={{ label: mock.host, live: <div aria-hidden="true" className="absolute inset-0"><MockLive mock={mock} ctx={ctx} /></div>,
          removed: <div aria-hidden="true"><MockGone mock={mock} /></div> }} />
    </section>
  );
}

export function StartRemovalPopup({ creatorId, scopeAccountId, name, previews, onClose, onNotNow }: {
  creatorId: string;
  scopeAccountId: string | null;
  previews: boolean;
  name: string;
  onClose: () => void;
  onNotNow: () => void;
}) {
  const popupId = useId();
  const read = useOfferRead(creatorId, scopeAccountId, popupId);
  const { data: watch } = useWatchLeaks(creatorId, scopeAccountId, false);
  const [seed] = useState(Math.random);
  const [verified, setVerified] = useState(false);
  if (!verified && read.isFetchedAfterMount && read.isSuccess) setVerified(true);
  const gate = offerGate({ ...read, verified });
  useEffect(() => {
    if (gate === "refused") onClose();
  }, [gate, onClose]);
  const fresh = gate === "ready" ? read.data : null;
  const top = asPreviewLeak(fresh?.preview_leak);
  const google = useGoogleLeaks(creatorId, scopeAccountId, previews && !!top);
  const handle = slug(creatorHandle(watch?.pages[0]?.identity ?? google.data?.pages[0]?.identity, name));
  const phone = useMediaQuery(PHONE);
  const actions = fresh && (
    <div className="flex w-full flex-col items-start gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <a href={fresh.offer.contact_url} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer"
          className={ifButtonClass("primary", "lg", "max-sm:h-11")}>
          <Mail className="h-4 w-4" aria-hidden />{MESSAGE_TEAM}
        </a>
        <IfButton size="lg" className="max-sm:h-11" onClick={onNotNow}>{NOT_NOW}</IfButton>
      </div>
      <p className="text-[12px] text-muted">{POPUP_HELP}</p>
    </div>
  );
  return (
    <IfModal title={popupTitle(name)} width={880} size="editor" onClose={onClose} footer={phone ? actions ?? undefined : undefined}>
      {fresh && <Player creatorId={creatorId} scopeAccountId={scopeAccountId} video={fresh.video} scenes={fresh.scenes} name={name} handle={handle} report={fresh.report} />}
      <div className={cn("mt-[18px] grid gap-[22px]", top && "md:grid-cols-[1.1fr_1fr]")}>
        {top && <TopLeak creatorId={creatorId} scopeAccountId={scopeAccountId} name={name} handle={handle}
          seed={seed} found={previews ? rankedPreviewLeaks(loadedLeaks(google.data?.pages) ?? []) : []} />}
        <div className="min-w-0">
          {fresh ? <Results read={fresh} />
            : gate === "loading" ? <TableSkeleton rows={3} />
            : gate === "failed" && <p role="alert" className="text-[14px] text-muted">{"Couldn't load this Creator's results."}</p>}
          {!phone && <div className="mt-4">{actions}</div>}
        </div>
      </div>
    </IfModal>
  );
}
