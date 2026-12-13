"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useState } from "react";

import { errText } from "@/lib/errText";
import { pushNotice } from "@/lib/notices";
import { relay, RelayError } from "@/lib/relay";

export type WeekStart = "monday" | "sunday";

export function browserTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

export interface ClockEvent {
  clock_event_id: number;
  employee_id: number | null;
  account_id: string | null;
  shift_id: number | null;
  in_utc: string;
  out_utc: string | null;
  close_reason: "manual" | "auto" | "owner_edit" | null;
}

export interface MyShiftsAccount {
  account_id: string;
  display_name: string;
  time_tracking_enabled: boolean;
  clock_in_reminder: boolean;
}

export interface MyShiftOccurrence {
  shift_id: number;
  occurrence_start: string;
  occurrence_end: string;
  tz: string;
  account_id: string;
}

export interface MyShifts {
  accounts: MyShiftsAccount[];
  occurrences: MyShiftOccurrence[];
  open_clocks: ClockEvent[];
  reminder: MyShiftOccurrence | null;
}

export const MY_SHIFTS_KEY = ["shifts", "me"] as const;
export const SHIFTS_POLL_MS = 60_000;
export const SHIFTS_IDLE_POLL_MS = 5 * 60_000;

export function useMyShifts(enabled = true) {
  return useQuery<MyShifts>({
    queryKey: MY_SHIFTS_KEY,
    queryFn: () => relay.get<MyShifts>("/admin/shifts/me"),
    enabled,
    // eslint-disable-next-line local/no-fixed-polling -- reminder is time-driven; idle still sees shifts assigned or clocks opened elsewhere
    refetchInterval: (q) => {
      const d = q.state.data;
      if (!d) return false;
      return d.accounts.some((a) => a.clock_in_reminder) || d.open_clocks.length > 0 || d.occurrences.length > 0
        ? SHIFTS_POLL_MS
        : SHIFTS_IDLE_POLL_MS;
    },
    refetchOnWindowFocus: (q) => (q.state.data?.open_clocks.length ? false : "always"),
  });
}

export const clockIn = (account_id?: string) =>
  relay.post<ClockEvent>("/admin/shifts/clock-in", account_id ? { account_id } : {});
export const clockOut = (clock_event_id: number) =>
  relay.post<ClockEvent>("/admin/shifts/clock-out", { clock_event_id });

export interface ClockStatus {
  can_clock: boolean;
  reason: null | "time_tracking_off" | "role_not_enabled" | "inactive" | "pick_creator";
  open: ClockEvent | null;
  last_closed: { clock_event_id: number; out_utc: string; close_reason: ClockEvent["close_reason"] } | null;
  auto_clock_out_minutes: number;
  server_now: string;
}

export const CLOCK_STATUS_KEY = ["shifts", "clock-status"] as const;

export function useClockStatus(enabled: boolean) {
  return useQuery<ClockStatus>({
    queryKey: CLOCK_STATUS_KEY,
    queryFn: () => relay.get<ClockStatus>("/admin/shifts/clock-status"),
    enabled,
    // eslint-disable-next-line local/no-fixed-polling -- the read sweeps overdue events; idle still sees a clock opened elsewhere before auto clock out
    refetchInterval: (q) => {
      const d = q.state.data;
      if (!d) return false;
      return d.open ? SHIFTS_POLL_MS : Math.min(SHIFTS_IDLE_POLL_MS, (d.auto_clock_out_minutes * 60_000) / 2);
    },
    refetchOnWindowFocus: (q) => (q.state.data?.open ? false : "always"),
  });
}

export const clockHeartbeat = () => relay.post<ClockStatus>("/admin/shifts/clock-heartbeat");

export const CLOCK_TEXT = {
  confirmIn: "Confirm clock in?",
  confirmOut: "Confirm clock out?",
  inOk: "Clock in successful",
  outOk: "Clock out successful",
  alreadyIn: "You are already clocked in",
  alreadyOut: "You are already clocked out",
  inactivity: "You have been clocked out due to inactivity",
  connectionLost: "You have been clocked out as your internet connection was lost.",
} as const;

export function clockAction(
  status: ClockStatus | undefined, only?: "in",
): { kind: "out"; clockEventId: number } | { kind: "pick" } | { kind: "in" } {
  if (status?.open && only !== "in") return { kind: "out", clockEventId: status.open.clock_event_id };
  if (status?.reason === "pick_creator") return { kind: "pick" };
  return { kind: "in" };
}

function clockError(e: unknown, already: string): string {
  if (e instanceof RelayError && e.status === 409 && !refusalReason(e)) return already;
  return errText(e);
}

function refusalReason(e: RelayError): string | null {
  const detail = (e.body as { detail?: unknown } | null)?.detail;
  const error = detail && typeof detail === "object" ? (detail as { error?: unknown }).error : null;
  return typeof error === "string" ? error : null;
}

let clockWrites = 0;

export function useClock(enabled = true) {
  const queryClient = useQueryClient();
  const status = useClockStatus(enabled);
  const [busy, setBusy] = useState(false);
  const [picking, setPicking] = useState(false);

  const run = useCallback(async (write: () => Promise<unknown>, ok: string, already: string) => {
    setBusy(true);
    try {
      await write();
      pushNotice({ id: `clock:${ok}:${++clockWrites}`, text: ok, label: "Time tracking" });
    } catch (e) {
      const text = clockError(e, already);
      pushNotice({ id: `clock:error:${text}`, text, label: "Time tracking" });
    } finally {
      setBusy(false);
      await queryClient.invalidateQueries({ queryKey: ["shifts"] });
    }
  }, [queryClient]);
  const clockInNow = useCallback(
    (account_id?: string) => run(() => clockIn(account_id), CLOCK_TEXT.inOk, CLOCK_TEXT.alreadyIn), [run]);
  const clockOutNow = useCallback(
    (id: number) => run(() => clockOut(id), CLOCK_TEXT.outOk, CLOCK_TEXT.alreadyOut), [run]);
  const act = useCallback((only?: "in") => {
    const now = queryClient.getQueryData<ClockStatus>(CLOCK_STATUS_KEY);
    const a = clockAction(now, only);
    switch (a.kind) {
      case "out": return clockOutNow(a.clockEventId);
      case "pick": return setPicking(true);
      case "in": return clockInNow();
    }
  }, [queryClient, clockInNow, clockOutNow]);
  const data = status.data;

  return {
    status,
    busy,
    visible: !!data && (data.can_clock || !!data.open),
    label: data?.open ? "Clock out" : "Clock in",
    picks: clockAction(data).kind === "pick",
    act,
    picking,
    closePicker: () => setPicking(false),
    clockInNow,
    clockOutNow,
  };
}
