"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useMemo, type ReactNode } from "react";

import { IfSegmented } from "@/components/ui/infloww";
import type { IfOption } from "@/components/ui/ifSelect";
import { Badge } from "@/components/ui/primitives";
import { TZ } from "@/hooks/useScheduledMessages";
import { useIsDesktop } from "@/hooks/useIsDesktop";
import { withCreator } from "@/lib/creatorHref";
import { FANVUE_BASE } from "@/lib/fanvueManagerRoute";
import { fanvueQuery, refusalOf, toCents, useFanvueReads, type SchedulesResp } from "@/lib/fanvueReads";
import { fmtPrice } from "@/lib/format";
import { useManagerControl, type ManagerControl } from "@/lib/useManagerControl";
import { cn } from "@/lib/utils";

import { ControlButton } from "./ControlButton";
import { useFanvueCreator } from "./fanvueCreator";
import { localDay } from "./fanvueDays";
import { useCreator } from "./FanvueGenericPages";
import { fanvueListView, mergeFrames, type ListAction } from "./fanvueListView";
import {
  buildQueueQuery, byDay, dayQuery, monthGrid, monthOf, queueEntries, queueFromSearch, queueInitial, queuePartial, queueToSearch, readQueueMass, shiftMonth,
  type QueueEntry, type QueueFilter, type QueueMass, type QueueQuery, type QueueView,
} from "./queueView";
import { ReadFrame } from "./ReadFrame";

const FILTERS: IfOption<QueueFilter>[] = [
  { value: "all", label: "All" },
  { value: "posts", label: "Posts" },
  { value: "messages", label: "Messages" },
];
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

const monthLabel = (month: string) =>
  new Date(`${month}-01T00:00:00Z`).toLocaleDateString("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
const dayLabel = (day: string) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric", year: "numeric", timeZone: "UTC" });
const timeLabel = (iso: string) => new Date(iso).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
const KIND = { post: "Post", message: "Message" } as const;

type QueueData = [SchedulesResp, QueueMass?];

function useQueueReads(query: QueueQuery | null) {
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const mass = query?.massMessages;
  const schedules = useQuery({
    ...fanvueQuery(reads, accountId, "schedules", query?.schedules),
    enabled: !!accountId && !!query,
  });
  const needsFallback = !!mass && !!schedules.data && !schedules.data.massQueue;
  const fallback = useQuery({
    ...fanvueQuery(reads, accountId, "massMessages"),
    queryKey: ["fanvue-manager", accountId, "massMessages", mass],
    enabled: !!accountId && needsFallback,
    queryFn: () => readQueueMass((p) => reads.massMessages(p), mass!),
  });
  const frame = mergeFrames<SchedulesResp | QueueMass>(!query ? [] : needsFallback ? [schedules, fallback] : [schedules]);
  const data: QueueData | undefined = schedules.data && frame.data
    ? [schedules.data, mass ? schedules.data.massQueue ?? fallback.data : undefined] : undefined;
  return { frame: { ...frame, data }, refusal: refusalOf(frame.error) };
}

const massOf = (d: QueueData) => d[1]?.list ?? [];

function useQueueView(): [QueueView, (a: ListAction<QueueView>) => void] {
  const router = useRouter();
  const pathname = usePathname() ?? "";
  const search = useSearchParams()?.toString() ?? "";
  const today = localDay();
  const view = useMemo(() => queueFromSearch(search, today), [search, today]);
  const dispatch = (a: ListAction<QueueView>) => {
    const next = fanvueListView(view, a);
    if (next !== view) router.replace(`${pathname}?${queueToSearch(next, search)}`, { scroll: false });
  };
  return [view, dispatch];
}

export function FanvueQueue() {
  const [view, dispatch] = useQueueView();
  const query = buildQueueQuery(view, TZ);
  const { frame, refusal } = useQueueReads(query);
  const month = monthOf(view);
  const nav = useManagerControl("/queue#month", { refusal });
  const filter = useManagerControl("/queue#filter", { refusal });
  const desktop = useIsDesktop();
  const go = (n: number) => dispatch({ type: "reset", to: queueInitial(shiftMonth(month, n), view.filter) });
  return (
    <div className="flex flex-col gap-4 p-4 lg:p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        {nav && (
          <div className="relative flex items-center gap-2">
            <MonthButton c={nav} label="Previous month" onClick={() => go(-1)}><ChevronLeft className="size-4" /></MonthButton>
            <h2 className="min-w-[140px] text-center text-[16px] font-medium text-fg">{monthLabel(month)}</h2>
            <MonthButton c={nav} label="Next month" onClick={() => go(1)}><ChevronRight className="size-4" /></MonthButton>
            {nav.note}
          </div>
        )}
        {filter && (
          <div className="relative">
            <IfSegmented aria-label="Show" options={FILTERS} value={view.filter} optionProps={filter.props}
              onChange={(f) => !filter.greyed && dispatch({ type: "setFilter", filter: f })} />
            {filter.note}
          </div>
        )}
      </div>
      <ReadFrame query={frame} failed="Couldn't load the queue.">
        {(d) => {
          const entries = queueEntries(d[0].list, massOf(d), view.filter, view.range!);
          return (
            <>
              {queuePartial(d[0], d[1]) && <Partial />}
              {desktop ? <MonthGrid month={month} entries={entries} /> : <DayList month={month} entries={entries} />}
            </>
          );
        }}
      </ReadFrame>
    </div>
  );
}

function Partial() {
  return <p className="text-[14px] text-fg-dim">Fanvue has more scheduled items than could be loaded, so some may be missing.</p>;
}

function MonthButton({ c, label, onClick, children }: { c: ManagerControl; label: string; onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" aria-label={label} onClick={onClick}
      className="inline-flex size-8 items-center justify-center rounded-md border border-border text-fg-dim hover:text-fg aria-disabled:opacity-50"
      {...c.props}>
      {children}
    </button>
  );
}

function useDayHref() {
  const creator = useCreator();
  return (day: string) => withCreator(`${FANVUE_BASE}/queue/${day}`, creator);
}

function MonthGrid({ month, entries }: { month: string; entries: QueueEntry[] }) {
  const cal = useManagerControl("/queue#calendar");
  const href = useDayHref();
  const days = byDay(entries);
  const today = localDay();
  if (!cal) return null;
  return (
    <div className="relative">
      {entries.length === 0 && <p className="mb-2 text-[14px] text-fg-dim">Nothing scheduled in {monthLabel(month)}.</p>}
      <div className="grid grid-cols-7 overflow-hidden rounded-[12px] border border-border bg-bg-elev-1">
        {WEEKDAYS.map((w) => <div key={w} className="border-b border-border px-2 py-1.5 text-[12px] text-fg-dim">{w}</div>)}
        {monthGrid(month).flat().map(({ day, inMonth }, i) => {
          if (!day) return <div key={`blank-${i}`} aria-hidden className="min-h-24 border-b border-r border-border" />;
          const items = days.get(day) ?? [];
          return (
            <Link key={day} href={href(day)} aria-label={`${dayLabel(day)}, ${items.length} scheduled`}
              className={cn("flex min-h-24 flex-col gap-1 border-b border-r border-border p-1.5 hover:bg-bg-elev-2", !inMonth && "opacity-50")}
              {...cal.props}>
              <span className={cn("text-[12px]", day === today ? "font-semibold text-accent" : "text-fg-dim")}>{Number(day.slice(8))}</span>
              {items.slice(0, 3).map((e) => (
                <span key={e.key} className="truncate rounded bg-bg-elev-2 px-1 text-[12px] text-fg">
                  {timeLabel(e.at)} {KIND[e.kind]}
                </span>
              ))}
              {items.length > 3 && <span className="text-[12px] text-fg-dim">+{items.length - 3} more</span>}
            </Link>
          );
        })}
      </div>
      {cal.note}
    </div>
  );
}

function DayList({ month, entries }: { month: string; entries: QueueEntry[] }) {
  const cal = useManagerControl("/queue#calendar");
  const href = useDayHref();
  if (!cal) return null;
  const days = [...byDay(entries)];
  if (days.length === 0) return <p className="text-[14px] text-fg-dim">Nothing scheduled in {monthLabel(month)}.</p>;
  return (
    <div className="relative">
      <ul className="flex flex-col gap-3">
        {days.map(([day, items]) => (
          <li key={day}>
            <Link href={href(day)} className="flex flex-col gap-2 rounded-[12px] bg-bg-elev-1 p-3" {...cal.props}>
              <span className="text-[14px] font-medium text-fg">{dayLabel(day)}</span>
              {items.map((e) => <EntryLine key={e.key} e={e} />)}
            </Link>
          </li>
        ))}
      </ul>
      {cal.note}
    </div>
  );
}

function EntryLine({ e }: { e: QueueEntry }) {
  return (
    <span className="flex min-w-0 items-center gap-2 text-[14px]">
      <span className="shrink-0 tabular-nums text-fg-dim">{timeLabel(e.at)}</span>
      <Badge color={e.kind === "post" ? "info" : "muted"}>{KIND[e.kind]}</Badge>
      <span className="min-w-0 truncate text-fg">{e.text || "No text"}</span>
    </span>
  );
}

export function FanvueQueueDay() {
  const day = (usePathname() ?? "").split("/").pop() ?? "";
  const query = dayQuery(day, TZ);
  const { frame } = useQueueReads(query);
  const today = localDay();
  const now = Date.now();
  const back = useManagerControl("nav#/queue");
  const creator = useCreator();
  const when = day < today ? "Went out" : day > today ? "Scheduled" : "Today";
  return (
    <div className="flex flex-col gap-4 p-4 lg:p-6">
      {back && !back.greyed && (
        <Link href={withCreator(`${FANVUE_BASE}/queue?month=${day.slice(0, 7)}`, creator)}
          className="text-[13px] text-accent hover:text-accent-hover" {...back.props}>
          ← Queue
        </Link>
      )}
      <div className="flex flex-wrap items-baseline gap-2">
        <h2 className="text-[16px] font-medium text-fg">{dayLabel(day)}</h2>
        <span className="text-[14px] text-fg-dim">{when}</span>
      </div>
      {frame.data && queuePartial(frame.data[0], frame.data[1]) && <Partial />}
      <ReadFrame query={frame} isEmpty={(d) => entriesOf(d, day).length === 0} empty="Nothing scheduled on this day." failed="Couldn't load this day.">
        {(d) => (
          <ul className="flex flex-col gap-3">
            {entriesOf(d, day).map((e) => {
              const out = new Date(e.at).getTime() <= now;
              return (
                <li key={e.key} className="flex flex-col gap-2 rounded-[12px] bg-bg-elev-1 p-4 lg:flex-row lg:items-center lg:justify-between">
                  <div className="flex min-w-0 flex-col gap-1">
                    <div className="flex flex-wrap items-center gap-2 text-[14px]">
                      <span className="tabular-nums text-fg-dim">{timeLabel(e.at)}</span>
                      <Badge color={e.kind === "post" ? "info" : "muted"}>{KIND[e.kind]}</Badge>
                      <Badge color={out ? "ok" : "warn"}>{out ? "Went out" : "Scheduled"}</Badge>
                    </div>
                    <p className="break-words text-[14px] text-fg">{e.text || "No text"}</p>
                    <p className="text-[12px] text-fg-dim">
                      {e.mediaCount} media{e.price ? ` · ${fmtPrice(toCents(e.price))}` : ""}
                    </p>
                  </div>
                  <div className="flex shrink-0 gap-2">
                    <ControlButton id="/queue/{isoDay}#edit">Edit</ControlButton>
                    <ControlButton id="/queue/{isoDay}#delete">Delete</ControlButton>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </ReadFrame>
    </div>
  );
}

const entriesOf = (d: QueueData, day: string) => queueEntries(d[0].list, massOf(d), "all", { from: day, to: day });
