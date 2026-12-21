"use client";

import { useQuery } from "@tanstack/react-query";
import { useReducer, useState } from "react";

import { EmptyState, IfButton, IfModal, IfRangePicker, IfSegmented } from "@/components/ui/infloww";
import type { IfOption } from "@/components/ui/ifSelect";
import { fanvueQuery, refusalOf, useFanvueReads, type FanvueTrackingLink } from "@/lib/fanvueReads";
import { fmtPrice } from "@/lib/format";
import { useManagerControl } from "@/lib/useManagerControl";

import { ControlButton } from "./ControlButton";
import { useFanvueCreator } from "./fanvueCreator";
import { fanvueListView, rangeRefusal, rangeValid } from "./fanvueListView";
import { ReadFrame } from "./ReadFrame";
import { conversion, earnedTotal, selectLinks, TRACK_INITIAL, type TrackSort, type TrackView } from "./trackingLinksView";

const SORTS: IfOption<TrackSort>[] = [
  { value: "newest", label: "Newest" },
  { value: "clicks", label: "Clicks" },
  { value: "subscribers", label: "Subscribers" },
  { value: "earnings", label: "Earnings" },
];

const UNAVAILABLE = "Fanvue didn't send tracking links for this creator, so they can't be shown here.";

const dayLabel = (iso: string | null) =>
  iso ? new Date(iso).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" }) : "No date";
const pct = (r: number | null) => (r === null ? "—" : `${(r * 100).toFixed(1)}%`);
const count = (n: number) => n.toLocaleString("en-US");

export function FanvueTrackingLinks() {
  const [view, dispatch] = useReducer(fanvueListView<TrackView>, TRACK_INITIAL);
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const q = useQuery({ ...fanvueQuery(reads, accountId, "trackingLinks"), enabled: !!accountId && rangeValid(view.range) });
  const refusal = refusalOf(q.error);
  const sort = useManagerControl("/tracking-links#sort", { refusal });
  const range = useManagerControl("/tracking-links#range", { refusal });
  const list = useManagerControl("/tracking-links#list", { refusal });
  const refused = rangeRefusal(view.range);
  return (
    <div className="flex flex-col gap-4 p-4 lg:p-6">
      <div className="flex flex-wrap items-center gap-3">
        {range && (
          <span className="relative inline-flex max-lg:w-full">
            {range.greyed ? (
              <button type="button" className="h-8 rounded-md border border-border px-3 text-[14px] text-fg-dim opacity-60" {...range.props}>
                Date range
              </button>
            ) : (
              <IfRangePicker from={view.range?.from} to={view.range?.to} className="max-lg:w-full" control="/tracking-links#range"
                onChange={(r) => dispatch({ type: "setRange", range: r.from || r.to ? r : null })} />
            )}
            {range.note}
          </span>
        )}
        {sort && (
          <div className="relative max-w-full">
            <IfSegmented aria-label="Sort" options={SORTS} value={view.sort} optionProps={sort.props} className="max-w-full flex-wrap [&>button]:max-sm:px-2.5"
              onChange={(v) => !sort.greyed && dispatch({ type: "setSort", sort: v })} />
            {sort.note}
          </div>
        )}
        <div className="lg:ml-auto">
          <ControlButton id="/tracking-links#create" variant="primary">Create link</ControlButton>
        </div>
      </div>
      {refused ? (
        <p role="alert" className="text-[14px] text-fg-dim">{refused}</p>
      ) : list && (
        <section aria-label="Tracking links" className="relative flex flex-col gap-3" {...list.props}>
          <ReadFrame query={q} isEmpty={(d) => d.of_available && d.links.length === 0} empty="No tracking links yet."
            failed="Couldn't load tracking links.">
            {(d) => (d.of_available ? <LinkList links={d.links} view={view} /> : <Unavailable refetch={() => void q.refetch()} />)}
          </ReadFrame>
          {list.note}
        </section>
      )}
    </div>
  );
}

function LinkList({ links, view }: { links: FanvueTrackingLink[]; view: TrackView }) {
  const [picked, setPicked] = useState<FanvueTrackingLink | null>(null);
  const details = useManagerControl("/tracking-links#details");
  const shown = selectLinks(links, view);
  const clicks = shown.reduce((s, l) => s + l.clicks, 0);
  const subs = shown.reduce((s, l) => s + l.subscribers, 0);
  const earned = earnedTotal(shown);
  return (
    <>
      <p className="text-[14px] text-fg-dim">
        {shown.length} shown · {count(clicks)} clicks · {count(subs)} subscribers · {fmtPrice(earned)} earned
      </p>
      {shown.length === 0 ? (
        <p className="text-[14px] text-fg-dim">No tracking links match these filters.</p>
      ) : (
        <ul className="flex flex-col gap-3">
          {shown.map((l) => (
            <li key={l.id ?? l.name} className="flex flex-col gap-3 rounded-[12px] bg-bg-elev-1 p-4 lg:flex-row lg:items-center lg:justify-between">
              <div className="flex min-w-0 flex-col gap-1">
                <p className="break-words text-[14px] font-medium text-fg">{l.name}</p>
                <p className="text-[12px] text-fg-dim">Created {dayLabel(l.created_at)}</p>
              </div>
              <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-[12px] sm:grid-cols-4 lg:shrink-0">
                <Stat label="Clicks" value={count(l.clicks)} />
                <Stat label="Subscribers" value={count(l.subscribers)} />
                <Stat label="Conversion" value={pct(conversion(l))} />
                <Stat label="Earnings" value={fmtPrice(l.earnings_cents)} />
              </dl>
              <div className="flex shrink-0 gap-2">
                {details && (
                  <span className="relative inline-flex">
                    <IfButton aria-haspopup="dialog" aria-label={`Details: ${l.name}`} onClick={() => setPicked(l)} {...details.props}>
                      Details
                    </IfButton>
                    {details.note}
                  </span>
                )}
                <ControlButton id="/tracking-links#edit" aria-label={`Edit: ${l.name}`}>Edit</ControlButton>
              </div>
            </li>
          ))}
        </ul>
      )}
      {picked && details && <LinkDetails link={picked} onClose={() => setPicked(null)} />}
    </>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col">
      <dt className="text-fg-dim">{label}</dt>
      <dd className="text-[14px] text-fg">{value}</dd>
    </div>
  );
}

function Unavailable({ refetch }: { refetch: () => void }) {
  const retry = useManagerControl("shell#retry");
  return (
    <EmptyState size="sm" text={UNAVAILABLE} action={retry && (
      <span className="relative inline-flex">
        <IfButton variant="primary" onClick={refetch} {...retry.props}>Retry</IfButton>
        {retry.note}
      </span>
    )} />
  );
}

function LinkDetails({ link, onClose }: { link: FanvueTrackingLink; onClose: () => void }) {
  const perSub = link.subscribers > 0 && link.earnings_cents != null ? link.earnings_cents / link.subscribers : null;
  return (
    <IfModal title={link.name} closable={false} keyboard onClose={onClose}
      footer={<IfButton onClick={onClose} data-oi-control="/tracking-links#details">Close</IfButton>}>
      <dl className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="flex flex-col sm:col-span-2">
          <dt className="text-[12px] text-fg-dim">Link</dt>
          <dd className="break-all text-fg">{link.url ?? "No link"}</dd>
        </div>
        <Stat label="Created" value={dayLabel(link.created_at)} />
        <Stat label="Clicks" value={count(link.clicks)} />
        <Stat label="Subscribers" value={count(link.subscribers)} />
        <Stat label="Conversion" value={pct(conversion(link))} />
        <Stat label="Earnings" value={fmtPrice(link.earnings_cents)} />
        <Stat label="Earnings per subscriber" value={fmtPrice(perSub)} />
      </dl>
    </IfModal>
  );
}
