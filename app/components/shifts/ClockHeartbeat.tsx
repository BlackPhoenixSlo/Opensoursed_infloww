"use client";

import { useQueryClient, type UseQueryResult } from "@tanstack/react-query";
import { useCallback, useEffect, useRef } from "react";

import { useChatter } from "@/contexts/ChatterContext";
import { useUser } from "@/contexts/UserContext";
import { onUserInput } from "@/lib/idle";
import { pushNotice } from "@/lib/notices";
import { RelayError, isGatewayDown } from "@/lib/relay";
import {
  CLOCK_STATUS_KEY, CLOCK_TEXT, clockHeartbeat, useClock, type ClockEvent, type ClockStatus,
} from "@/lib/shiftsClock";

const ACTIVITY = ["pointermove", "pointerdown", "keydown", "wheel"] as const;

const RETRY_MS = 5_000;

const networkFailed = (e: unknown) =>
  !(e instanceof RelayError) || (typeof navigator !== "undefined" && navigator.onLine === false);

export function useClockHeartbeat(open: ClockEvent | null, minutes: number, onLost: (eventId: number) => void) {
  const queryClient = useQueryClient();
  const openId = open?.clock_event_id ?? null;
  const lost = useRef(onLost);
  useEffect(() => { lost.current = onLost; });
  useEffect(() => {
    if (openId === null) return;
    const period = minutes <= 3 ? 30_000 : 60_000;
    let last = Date.now();
    let timer: number | null = null;
    const stop = () => {
      if (timer === null) return;
      window.clearTimeout(timer);
      timer = null;
    };
    const fire = () => {
      stop();
      last = Date.now();
      clockHeartbeat().then(
        (status) => queryClient.setQueryData<ClockStatus>(CLOCK_STATUS_KEY, status),
        (e) => {
          if (networkFailed(e)) lost.current(openId);
          else if (!isGatewayDown(e)) return;
          last = Date.now() - period + RETRY_MS;
          if (timer === null) return;
          stop();
          mark();
        },
      );
    };
    const mark = () => {
      if (timer !== null) return;
      const wait = Math.min(last + period - Date.now(), period);
      if (wait <= 0) fire();
      else timer = window.setTimeout(fire, wait);
    };
    const offInput = onUserInput(mark, ACTIVITY);
    return () => {
      stop();
      offInput();
    };
  }, [minutes, openId, queryClient]);
}

export const serverSkew = (query: UseQueryResult<ClockStatus>) =>
  query.data ? Date.parse(query.data.server_now) - query.dataUpdatedAt : 0;

function useAutoClockOutNotice(query: UseQueryResult<ClockStatus>) {
  const seenOpen = useRef(new Set<number>());
  const announced = useRef(new Set<number>());
  const lost = useRef<{ id: number; at: number } | null>(null);
  const status = query.data;
  const openId = status?.open?.clock_event_id ?? null;
  const skew = serverSkew(query);
  const markLost = useCallback((id: number) => {
    // first failure counts: later ones in a long outage come after the close
    if (lost.current?.id !== id) lost.current = { id, at: Date.now() + skew };
  }, [skew]);

  useEffect(() => {
    if (query.error && openId !== null && networkFailed(query.error)) markLost(openId);
  }, [query.error, query.errorUpdateCount, openId, markLost]);
  useEffect(() => {
    if (!status) return;
    if (status.open) seenOpen.current.add(status.open.clock_event_id);
    const last = status.last_closed;
    if (!status.open && last?.close_reason === "auto" && seenOpen.current.has(last.clock_event_id)
        && !announced.current.has(last.clock_event_id)) {
      announced.current.add(last.clock_event_id);
      const failed = lost.current;
      const cut = failed?.id === last.clock_event_id && failed.at <= Date.parse(last.out_utc);
      const text = cut ? CLOCK_TEXT.connectionLost : CLOCK_TEXT.inactivity;
      pushNotice({ id: `clock:auto:${last.clock_event_id}`, text, label: "Time tracking" });
    }
    lost.current = null;
  }, [status, query.dataUpdatedAt]);

  return markLost;
}

export function useClockSession() {
  const { user } = useUser();
  const { chatter } = useChatter();
  const clock = useClock(!!user || !!chatter);
  const status = clock.status.data;
  const onLost = useAutoClockOutNotice(clock.status);
  useClockHeartbeat(status?.open ?? null, status?.auto_clock_out_minutes ?? 0, onLost);
  return clock;
}

export function ClockHeartbeat() {
  useClockSession();
  return null;
}
