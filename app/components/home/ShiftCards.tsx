"use client";


import { useEffect, useState, type ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";

import { useChatter } from "@/contexts/ChatterContext";
import { useUser } from "@/contexts/UserContext";
import LazyClockDialog from "@/components/shifts/LazyClockDialog";
import { AccountAvatarPicture } from "@/components/ui/AccountAvatarPicture";
import { EmptyState, IfButton, IfCard } from "@/components/ui/infloww";
import { useWeekStart } from "@/lib/appliedSettings";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import {
  addDays, SHIFTS_POLL_MS, useClock, useMyShifts, weekStartOf,
  useShiftWeek, type MyShiftOccurrence,
} from "@/lib/shifts";
import { cn } from "@/lib/utils";

import { groupOccurrences } from "./scheduleSlots";

const BUTTON =
  "text-xs px-3 py-1.5 rounded-lg bg-bg-elev-1 hover:bg-bg-elev-2 border border-border disabled:opacity-50";
const OFF = "Time tracking is off";

function Card({ title, tip, after, className, scrollable = false, children }: {
  title: string; tip?: string; after?: ReactNode; className?: string; scrollable?: boolean; children: ReactNode;
}) {
  return (
    <IfCard aria-label={title} title={<>{title}{after}</>} info={tip} className={cn("min-w-0", className)}>
      <div role={scrollable ? "group" : undefined} aria-label={scrollable ? `${title} list` : undefined}
        tabIndex={scrollable ? 0 : undefined}
        className={cn("mt-4 space-y-3", scrollable && "min-h-0 overflow-y-auto overscroll-contain pr-2")}>{children}</div>
    </IfCard>
  );
}

function loadGate(q: UseQueryResult<unknown>, what: string): ReactNode {
  if (q.isPending) return <p className="text-sm text-fg-dim">{`Loading ${what}…`}</p>;
  if (q.isError) {
    return (
      <p className="text-sm text-err flex flex-wrap items-center gap-2">
        {`Couldn't load ${what}: ${q.error.message}`}
        <button type="button" className={BUTTON} onClick={() => void q.refetch()}>Retry</button>
      </p>
    );
  }
  return null;
}

function TimeTrackingOff() {
  return (
    <p title={EXTRA_LABEL} className="text-[12px] text-muted">
      <span>{OFF}</span>
    </p>
  );
}

function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), SHIFTS_POLL_MS);
    return () => window.clearInterval(id);
  }, []);
  return now;
}

function elapsed(iso: string, now: number): string {
  const minutes = Math.max(0, Math.floor((now - new Date(iso).getTime()) / 60_000));
  return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m`;
}

const SHIFT_FMT_OPTS = {
  shiftDate: { weekday: "long", month: "short", day: "numeric", year: "numeric" },
  shiftTime: { hour: "2-digit", minute: "2-digit", hour12: true },
  scheduleDate: { weekday: "long", day: "numeric", month: "numeric", year: "numeric" },
  scheduleTime: { hour: "2-digit", minute: "2-digit", hourCycle: "h23" },
} as const satisfies Record<string, Intl.DateTimeFormatOptions>;
type ShiftFmtKind = keyof typeof SHIFT_FMT_OPTS;
const shiftFmtCache = new Map<string, Intl.DateTimeFormat>();

function shiftFmt(kind: ShiftFmtKind, tz: string): Intl.DateTimeFormat {
  const key = `${kind}:${tz}`;
  let fmt = shiftFmtCache.get(key);
  if (!fmt) {
    if (shiftFmtCache.size >= 32) shiftFmtCache.clear();
    fmt = new Intl.DateTimeFormat("en-US", { ...SHIFT_FMT_OPTS[kind], timeZone: tz || undefined });
    shiftFmtCache.set(key, fmt);
  }
  return fmt;
}

function partsIn(iso: string, tz: string, kind: ShiftFmtKind): Record<string, string> {
  const out: Record<string, string> = {};
  for (const p of shiftFmt(kind, tz).formatToParts(new Date(iso))) out[p.type] = p.value;
  return out;
}

function shiftDate(iso: string, tz: string): string {
  const p = partsIn(iso, tz, "shiftDate");
  return `${p.weekday}, ${p.month}. ${p.day}, ${p.year}`;
}

function shiftTime(iso: string, tz: string): string {
  const p = partsIn(iso, tz, "shiftTime");
  return `${p.hour}:${p.minute} ${p.dayPeriod}`;
}

type PillState = "before" | "now" | "after";
const PILL: Record<PillState, string> = {
  before: "bg-fg-dim/10 text-fg",
  now: "bg-ok/10 text-ok",
  after: "bg-err/10 text-err",
};

function NoData() {
  return <EmptyState className="py-8 md:pt-[225px] md:pb-0" />;
}

function MyShiftsFrame({ children, owner = false }: { children: ReactNode; owner?: boolean }) {
  return (
    <Card
      title={owner ? "Scheduled shifts" : "My shifts"}
      tip={owner ? "Shifts assigned to your employees during this period" : "Your scheduled shifts during this period"}
      className="flex max-h-[720px] flex-col md:absolute md:inset-0"
      scrollable
    >
      {children}
    </Card>
  );
}

export function MyShiftsCard({ from, to, ready = true }: { from?: string; to?: string; ready?: boolean }) {
  const { user } = useUser();
  const { chatter } = useChatter();
  if (user) return <OwnerScheduledShifts from={from} to={to} ready={ready} />;
  if (chatter) return <ChatterMyShifts />;
  return null;
}

function OwnerScheduledShifts({ from, to, ready }: { from?: string; to?: string; ready: boolean }) {
  const weekStart = weekStartOf(new Date(), useWeekStart());
  const q = useShiftWeek({ weekStart: from ? new Date(from) : weekStart,
    weekEnd: to ? new Date(Date.parse(to) + 1) : addDays(weekStart, 7) }, ready);
  const now = useNow();
  const rows = groupOccurrences(q.data?.occurrences ?? []);
  return (
    <MyShiftsFrame owner>
      {loadGate(q, "scheduled shifts") ?? (rows.length === 0 ? <NoData /> : (
        <ul className="divide-y divide-border/40">
          {rows.map((o) => {
            const state: PillState = now > Date.parse(o.occurrence_end) ? "before"
              : now >= Date.parse(o.occurrence_start) ? "now" : "after";
            return <li key={o.key} className="py-4 first:pt-0">
              <span data-date className="block text-[12px] mb-2">{scheduleDate(o.occurrence_start, o.tz)}</span>
              <span data-time data-state={state} className={cn("inline-block rounded px-1.5 py-1 text-[12px] leading-4", PILL[state])}>
                {`${scheduleTime(o.occurrence_start, o.tz)}-${scheduleTime(o.occurrence_end, o.tz)}`}
              </span>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {o.employees.map((e) => <span key={e.id} data-avatar title={e.display_name} aria-label={e.display_name}
                  className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-accent/15 text-[10px] font-medium text-accent-fg">
                  {e.display_name.split(/\s+/).map((p) => p[0]).slice(0, 2).join("")}
                </span>)}
              </div>
            </li>;
          })}
        </ul>
      ))}
    </MyShiftsFrame>
  );
}

function scheduleDate(iso: string, tz: string) {
  const p = partsIn(iso, tz, "scheduleDate");
  return `${p.weekday}, ${p.day}.${p.month}.${p.year}`;
}

function scheduleTime(iso: string, tz: string) {
  const p = partsIn(iso, tz, "scheduleTime");
  return `${p.hour}:${p.minute}`;
}

function ShiftRow({ o, now, creator }: { o: MyShiftOccurrence; now: number; creator: string }) {
  const start = new Date(o.occurrence_start).getTime();
  const end = new Date(o.occurrence_end).getTime();
  const state: PillState = now > end ? "before" : now >= start ? "now" : "after";
  return (
    <li className="py-4 border-b border-border/40 last:border-0">
      <span data-date className="block text-[12px] mb-2">{shiftDate(o.occurrence_start, o.tz)}</span>
      <span data-time data-state={state} className={cn("inline-block text-[12px] px-2 py-0.5 rounded", PILL[state])}>
        {`${shiftTime(o.occurrence_start, o.tz)}–${shiftTime(o.occurrence_end, o.tz)}`}
      </span>
      <div className="flex">
        <span data-avatar title={creator} className="w-7 h-7 mt-2 mr-1.5 rounded-full overflow-hidden shrink-0">
          <AccountAvatarPicture account={{ id: o.account_id, nickname: creator }} letters={1} initialClassName="text-[10px]" />
        </span>
      </div>
    </li>
  );
}

function WeekGroup({ label, list, now, creator }: {
  label: string;
  list: MyShiftOccurrence[];
  now: number;
  creator: (id: string | null) => string;
}) {
  if (list.length === 0) return null;
  return (
    <div role="group" aria-label={label}>
      <h3 title={EXTRA_LABEL} className="text-xs font-semibold text-fg-dim">{label}</h3>
      <ul>
        {list.map((o) => (
          <ShiftRow key={`${o.shift_id}:${o.occurrence_start}:${o.account_id}`} o={o} now={now} creator={creator(o.account_id)} />
        ))}
      </ul>
    </div>
  );
}

function ChatterMyShifts() {
  const q = useMyShifts();
  const now = useNow();
  const nextWeekStart = addDays(weekStartOf(new Date(now), useWeekStart()), 7);
  const clock = useClock();
  const data = q.data;
  const open = clock.status.data?.open;
  const creator = (id: string | null) =>
    data?.accounts.find((a) => a.account_id === id)?.display_name ?? id ?? "a Creator";
  const occurrences = data?.occurrences ?? [];
  const thisWeek = occurrences.filter((o) => new Date(o.occurrence_start) < nextWeekStart);
  const nextWeek = occurrences.filter((o) => new Date(o.occurrence_start) >= nextWeekStart);

  let body = loadGate(q, "your shifts");
  if (!body && data) {
    const on = data.accounts.some((a) => a.time_tracking_enabled);
    body = (
      <>
        {occurrences.length === 0 ? (
          <NoData />
        ) : (
          <>
            <WeekGroup label="This week" list={thisWeek} now={now} creator={creator} />
            <WeekGroup label="Next week" list={nextWeek} now={now} creator={creator} />
          </>
        )}
        <div title={EXTRA_LABEL} className="pt-6 space-y-3">
          {!on ? <TimeTrackingOff /> : (
            <>
              {open && (
                <p className="text-sm font-medium">
                  {`Clocked in${open.account_id ? ` on ${creator(open.account_id)}` : ""} · ${elapsed(open.in_utc, now)}`}
                </p>
              )}
              {clock.visible && (
                <div className="flex justify-end">
                  <IfButton disabled={clock.busy} onClick={() => void clock.act()}>{clock.label}</IfButton>
                </div>
              )}
            </>
          )}
        </div>
      </>
    );
  }
  return (
    <MyShiftsFrame>
      {body}
      {clock.picking && <LazyClockDialog onClose={clock.closePicker} />}
    </MyShiftsFrame>
  );
}
