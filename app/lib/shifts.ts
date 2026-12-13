"use client";


import { useQuery, useQueryClient } from "@tanstack/react-query";

import { relay, RelayError } from "@/lib/relay";
import type { Subtotal } from "@/lib/format";
import { addRecordSales, addTimesheetSales, cellShiftSales, type CellShiftSales, type ShiftEventWire } from "@/lib/shiftCellSales";
import {
  CLOCK_STATUS_KEY, CLOCK_TEXT, MY_SHIFTS_KEY, SHIFTS_POLL_MS, clockAction, useClock, useMyShifts,
  type ClockEvent, type ClockStatus, type MyShiftOccurrence, type MyShifts, type MyShiftsAccount, type WeekStart,
} from "./shiftsClock";
import {
  clockRecordsPath, shiftWeekPath, timesheetPath,
  type ShiftWeekFilter, type TimesheetGroup,
} from "./shiftsTime";

export { CLOCK_STATUS_KEY, CLOCK_TEXT, MY_SHIFTS_KEY, SHIFTS_POLL_MS, clockAction, useClock, useMyShifts };
export type { ClockEvent, ClockStatus, MyShiftOccurrence, MyShifts, MyShiftsAccount, WeekStart };
export {
  addDays, calcMinutes, clockRecordsPath, convertSeconds, dayMonth, fmtHours,
  fmtShiftTime, fromZonedInput, gmtOffset, hhmm, MONTHS, occurrenceLabel, pad, shiftWeekPath, timesheetPath,
  toZonedInput, weekRangeLabel, weekStartOf, WEEKDAYS, zonedParts, zonedWeek,
} from "./shiftsTime";
export type { ShiftWeekFilter, TimesheetGroup, ZonedDay } from "./shiftsTime";

export interface ShiftEmployee { id: number; display_name: string }
export interface ShiftCreator { id: string; display_name: string }

export interface ShiftOccurrence {
  shift_id: number;
  occurrence_start: string;
  occurrence_end: string;
  start_utc: string;
  end_utc: string;
  tz: string;
  repeat_days: number[] | null;
  repeat_until: string | null;
  employees: ShiftEmployee[];
  accounts: ShiftCreator[];
}

export interface ShiftWeek { occurrences: ShiftOccurrence[] }

export function useShiftWeek(filter: ShiftWeekFilter, enabled: boolean) {
  const path = shiftWeekPath(filter);
  return useQuery<ShiftWeek>({
    queryKey: ["shifts", "week", path],
    queryFn: () => relay.get<ShiftWeek>(path),
    enabled,
    staleTime: 30_000,
    refetchOnWindowFocus: false,
  });
}

export interface TimesheetRow {
  key: string;
  display_name: string;
  scheduled_shifts: number;
  shifts_worked: number;
  scheduled_minutes: number;
  worked_minutes: number;
  recorded_earnings_cents: number;
  subtotals?: Subtotal[];
  open_now: boolean;
  employee_id: number | null;
  group_name: string | null;
}

export const RECORDED_EARNINGS_TIP =
  "Infloww calls this Total Earnings. Earnings already credited during worked time; not payroll.";

export function timesheetRefetchMs(from: Date, to: Date, now: number): number | false {
  return from.getTime() <= now && now < to.getTime() ? SHIFTS_POLL_MS : false;
}

export function useTimesheet(from: Date, to: Date, group: TimesheetGroup, enabled: boolean) {
  const qc = useQueryClient();
  const path = timesheetPath(from, to, group);
  return useQuery<{ rows: TimesheetRow[]; cellSales: CellShiftSales }>({
    queryKey: ["shifts", "timesheet", path],
    queryFn: async () => {
      const res = await relay.get<{ rows: TimesheetRow[]; events?: ShiftEventWire[] }>(path);
      const cellSales = await cellShiftSales(res.events ?? [], { from, to }, qc.getQueryData<{ cellSales: CellShiftSales }>(["shifts", "timesheet", path])?.cellSales);
      return { rows: addTimesheetSales(res.rows, cellSales.shares, group), cellSales };
    },
    enabled,
    staleTime: 30_000,
    // eslint-disable-next-line local/no-fixed-polling -- open-shift worked minutes grow with time, not on an event
    refetchInterval: () => timesheetRefetchMs(from, to, Date.now()),
    refetchOnWindowFocus: false,
  });
}

export interface ShiftInput {
  start_utc: string;
  end_utc: string;
  tz: string;
  repeat_days: number[] | null;
  repeat_until: string | null;
  employee_ids: number[];
  account_ids: string[];
  replace?: boolean;
  grant_access?: boolean;
}

export interface ShiftGrantable {
  employee_id: number;
  employee_name: string;
  account_id: string;
  account_name: string;
}

export function shiftGrantable(e: unknown): ShiftGrantable[] | null {
  if (!(e instanceof RelayError) || e.status !== 422) return null;
  const g = e.body && typeof e.body === "object" && "grantable" in e.body ? e.body.grantable : null;
  return Array.isArray(g) && g.length > 0 ? (g as ShiftGrantable[]) : null;
}

export interface CommonPeriod { start: string; end: string }

export interface Shift {
  shift_id: number;
  start_utc: string;
  end_utc: string;
  tz: string;
  repeat_days: number[] | null;
  repeat_until: string | null;
  status: "scheduled" | "cancelled";
  employees: ShiftEmployee[];
  accounts: ShiftCreator[];
}

export interface ShiftClash {
  shift_id: number | null;
  occurrence_start: string;
  account_id: string;
}

export function shiftClashes(e: unknown): ShiftClash[] | null {
  if (!(e instanceof RelayError) || e.status !== 409) return null;
  const clashes = e.body && typeof e.body === "object" && "clashes" in e.body ? e.body.clashes : null;
  if (!Array.isArray(clashes) || clashes.length === 0) return null;
  return clashes.every((c) =>
    c && typeof c === "object" && typeof c.occurrence_start === "string" && typeof c.account_id === "string"
    && (c.shift_id === null || typeof c.shift_id === "number"),
  ) ? clashes : null;
}

export const createShift = (body: ShiftInput) => relay.post<Shift>("/admin/shifts", body);
export type ShiftScope = "this" | "following" | "all";
export interface ShiftScopeAt { scope: ShiftScope; occurrence_start: string }

export const editShift = (id: number, body: ShiftInput, at?: ShiftScopeAt) =>
  relay.patch<Shift>(`/admin/shifts/${id}`, { ...body, ...at });
export const cancelShift = (id: number, at?: ShiftScopeAt) => relay.post<Shift>(`/admin/shifts/${id}/cancel`, at);

export const EMPLOYEE_COLOURS = [
  "#FF7875", "#FFC069", "#D3F261", "#69B1FF", "#FF9C6E", "#5CDBD3",
  "#95DE64", "#85A5FF", "#FFF566", "#B37FEB", "#FFD666", "#FF85C0",
];

export function employeeColours(occurrences: ShiftOccurrence[]): (employeeId: number) => string {
  const seen = new Map<number, string>();
  for (const o of occurrences) {
    for (const e of o.employees) {
      if (!seen.has(e.id)) seen.set(e.id, EMPLOYEE_COLOURS[seen.size % EMPLOYEE_COLOURS.length]);
    }
  }
  return (id) => seen.get(id) ?? EMPLOYEE_COLOURS[0];
}


export interface ClockedInRow {
  clock_event_id: number;
  employee: ShiftEmployee | null;
  account: ShiftCreator | null;
  in_utc: string;
  shift_id: number | null;
  shift: { shift_id: number; occurrence_start: string; occurrence_end: string; accounts: ShiftCreator[] } | null;
}

export interface ClockedIn {
  time_tracking_enabled: boolean;
  clocked_in: ClockedInRow[];
}

export function useClockedIn(enabled: boolean) {
  return useQuery<ClockedIn>({
    queryKey: ["shifts", "clocked-in"],
    queryFn: () => relay.get<ClockedIn>("/admin/shifts/clocked-in"),
    enabled,
    // eslint-disable-next-line local/no-fixed-polling -- other chatters' clock events have no SSE event (TODO verify)
    refetchInterval: SHIFTS_POLL_MS,
    refetchOnWindowFocus: false,
  });
}


export interface ClockRecord extends ClockEvent {
  minutes: number | null;
  edited: boolean;
}

export function useClockRecords(employeeId: number, from: Date, to: Date, enabled: boolean) {
  const path = clockRecordsPath(employeeId, from, to);
  return useQuery<{ clock_events: ClockRecord[] }>({
    queryKey: ["shifts", "clock-events", path],
    queryFn: () => relay.get<{ clock_events: ClockRecord[] }>(path),
    enabled,
    refetchOnWindowFocus: false,
  });
}

export interface ClockEdit { in_utc?: string; out_utc?: string }

export const editClockEvent = (id: number, body: ClockEdit) =>
  relay.patch<ClockEvent>(`/admin/shifts/clock-events/${id}`, body);

export const deleteClockEvent = (id: number) => relay.delete<{ deleted: number }>(`/admin/shifts/clock-events/${id}`);


export interface ShiftRecord extends ClockRecord {
  sales: number;
  sales_cents: number;
  subtotals?: Subtotal[];
}

export function useShiftRecords(from: Date, to: Date, enabled: boolean) {
  const qc = useQueryClient();
  const path = `/admin/shifts/records?${new URLSearchParams({ from: from.toISOString(), to: to.toISOString() })}`;
  return useQuery<{ records: ShiftRecord[]; cellSales: CellShiftSales }>({
    queryKey: ["shifts", "records", path],
    queryFn: async () => {
      const res = await relay.get<{ records: ShiftRecord[] }>(path);
      const cellSales = await cellShiftSales(res.records, undefined, qc.getQueryData<{ cellSales: CellShiftSales }>(["shifts", "records", path])?.cellSales);
      return { records: addRecordSales(res.records, cellSales.shares), cellSales };
    },
    enabled,
    staleTime: 30_000,
    refetchOnWindowFocus: false,
  });
}
