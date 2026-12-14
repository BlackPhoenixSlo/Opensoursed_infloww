import type { FanvueMassMessage, FanvueQueueItem, MassQueueResp, PageParams, SchedulesParams } from "@/lib/fanvueReads";

import { localDay } from "./fanvueDays";
import { isDay, rangeValid, type ListRange, type ListView } from "./fanvueListView";

export const QUEUE_FILTERS = ["all", "posts", "messages"] as const;
export type QueueFilter = (typeof QUEUE_FILTERS)[number];
export type QueueView = ListView<null, QueueFilter, "oldest">;

export const QUEUE_LIMIT = 50;
export const QUEUE_MASS_PAGES = 5;

export const isMonth = (s: string): boolean => /^\d{4}-\d{2}$/.test(s) && isDay(`${s}-01`);
const pad = (n: number) => String(n).padStart(2, "0");

export function monthRange(month: string): ListRange {
  const [y, m] = month.split("-").map(Number);
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
  return { from: `${month}-01`, to: `${month}-${pad(last)}` };
}

export function shiftMonth(month: string, n: number): string {
  const [y, m] = month.split("-").map(Number);
  const d = new Date(Date.UTC(y, m - 1 + n, 1));
  const out = `${String(d.getUTCFullYear()).padStart(4, "0")}-${pad(d.getUTCMonth() + 1)}`;
  return isMonth(out) ? out : month;
}

export const monthOf = (v: QueueView): string => (v.range ?? monthRange("1970-01")).from.slice(0, 7);

export function queueInitial(month: string, filter: QueueFilter = "all"): QueueView {
  return { tab: null, filter, search: "", sort: "oldest", range: monthRange(month), cursor: null };
}

export function queueFromSearch(search: string, today: string): QueueView {
  const q = new URLSearchParams(search);
  const month = q.get("month");
  const filter = q.get("filter");
  return queueInitial(
    month && isMonth(month) ? month : today.slice(0, 7),
    (QUEUE_FILTERS as readonly (string | null)[]).includes(filter) ? (filter as QueueFilter) : "all",
  );
}

export function queueToSearch(v: QueueView, keep = ""): string {
  const q = new URLSearchParams(keep);
  q.set("month", monthOf(v));
  if (v.filter === "all") q.delete("filter");
  else q.set("filter", v.filter);
  return q.toString();
}

export type MassPaging = { limit: number; maxPages: number };
export type QueueQuery = { schedules: SchedulesParams; massMessages: MassPaging | null };

export function buildQueueQuery(v: QueueView, timeZone: string): QueueQuery | null {
  if (!v.range || !rangeValid(v.range)) return null;
  return {
    schedules: { publish_date: v.range.from, publish_date_end: v.range.to, time_zone: timeZone, limit: QUEUE_LIMIT,
      mass_limit: QUEUE_LIMIT * QUEUE_MASS_PAGES },
    massMessages: v.filter === "posts" ? null : { limit: QUEUE_LIMIT, maxPages: QUEUE_MASS_PAGES },
  };
}

const dayOf = (iso: string) => localDay(new Date(iso));

export function massPaging(p: MassPaging, got: MassQueueResp[]): { next: PageParams | null; partial: boolean } {
  if (got.length === 0) return { next: { limit: p.limit, offset: 0 }, partial: false };
  const last = got.at(-1)!;
  if (!last.hasMore || last.list.some((m) => !m.scheduledDate)) return { next: null, partial: false };
  if (got.length >= p.maxPages) return { next: null, partial: true };
  return { next: { limit: p.limit, offset: got.length * p.limit }, partial: false };
}

export type QueueMass = { list: FanvueMassMessage[]; partial: boolean };

export const queuePartial = (schedules: { hasMore?: boolean }, mass?: QueueMass): boolean => !!schedules.hasMore || !!mass?.partial;

export async function readQueueMass(read: (p: PageParams) => Promise<MassQueueResp>, p: MassPaging): Promise<QueueMass> {
  const got: MassQueueResp[] = [];
  for (;;) {
    const { next, partial } = massPaging(p, got);
    if (!next) return { list: got.flatMap((g) => g.list), partial };
    got.push(await read(next));
  }
}

export function dayQuery(day: string, timeZone: string): QueueQuery | null {
  return isDay(day) ? buildQueueQuery({ ...queueInitial(day.slice(0, 7)), range: { from: day, to: day } }, timeZone) : null;
}

export type QueueEntry = {
  key: string;
  kind: "post" | "message";
  at: string;
  day: string;
  text: string;
  mediaCount: number;
  price?: number;
};

export function queueEntries(
  schedules: FanvueQueueItem[], mass: FanvueMassMessage[], filter: QueueFilter, range: ListRange,
): QueueEntry[] {
  const seen = new Set<string>();
  const out: QueueEntry[] = [];
  for (const s of schedules) {
    const kind = s.type === "post" ? "post" : s.type === "chat" ? "message" : null;
    const at = s.publishDateTime || s.entity?.scheduledAt || s.createdDateTime;
    if (!kind || !at) continue;
    if (s.entity?.id != null) seen.add(String(s.entity.id));
    out.push({
      key: `s-${s.id ?? s.entity?.id ?? at}`, kind, at, day: dayOf(at),
      text: s.entity?.text || s.entity?.description || "", mediaCount: s.entity?.mediaCount ?? 0,
    });
  }
  for (const m of mass) {
    if (seen.has(m.id) || !m.scheduledDate) continue;
    out.push({
      key: `m-${m.id}`, kind: "message", at: m.scheduledDate, day: dayOf(m.scheduledDate),
      text: m.text ?? "", mediaCount: m.mediaCount ?? 0, price: m.price || undefined,
    });
  }
  return out
    .filter((e) => e.day >= range.from && e.day <= range.to)
    .filter((e) => filter === "all" || (filter === "posts" ? e.kind === "post" : e.kind === "message"))
    .sort((a, b) => a.at.localeCompare(b.at));
}

export function byDay(entries: QueueEntry[]): Map<string, QueueEntry[]> {
  const out = new Map<string, QueueEntry[]>();
  for (const e of entries) out.set(e.day, [...(out.get(e.day) ?? []), e]);
  return out;
}

export type GridDay = { day: string | null; inMonth: boolean };

export function monthGrid(month: string): GridDay[][] {
  const { from, to } = monthRange(month);
  const first = new Date(`${from}T00:00:00Z`);
  const end = Date.parse(`${to}T00:00:00Z`);
  const cur = new Date(first);
  cur.setUTCDate(1 - ((first.getUTCDay() + 6) % 7));
  const weeks: GridDay[][] = [];
  while (weeks.length === 0 || cur.getTime() <= end) {
    const week: GridDay[] = [];
    for (let i = 0; i < 7; i++) {
      const iso = cur.toISOString().slice(0, 10);
      week.push(isDay(iso) ? { day: iso, inMonth: iso.startsWith(month) } : { day: null, inMonth: false });
      cur.setUTCDate(cur.getUTCDate() + 1);
    }
    weeks.push(week);
  }
  return weeks;
}
