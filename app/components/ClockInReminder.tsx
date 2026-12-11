"use client";

import { useEffect } from "react";

import LazyClockDialog from "@/components/shifts/LazyClockDialog";
import { useAccessChangeNotices } from "@/hooks/useAccessChangeNotices";
import { useClock, useMyShifts } from "@/lib/shiftsClock";
import { TOAST_TTL_MS, pushToast } from "./toastStore";

const REMINDED_KEY = "chatterly:shift-reminders:v1";
const MAX_REMINDED = 200;

// Persisted so a reload does not repeat a reminder; keys carry the chatter id so shared browsers each get theirs.
function claimReminder(key: string): boolean {
  let seen: string[] = [];
  try {
    const raw = JSON.parse(window.localStorage.getItem(REMINDED_KEY) ?? "[]");
    if (Array.isArray(raw)) seen = raw.filter((k): k is string => typeof k === "string");
  } catch { }
  if (seen.includes(key)) return false;
  try {
    window.localStorage.setItem(REMINDED_KEY, JSON.stringify([...seen, key].slice(-MAX_REMINDED)));
  } catch { }
  return true;
}

// Ignores the notification Settings toggles, the bell badge and history; the agency's clock_in_reminder is its only switch.
export function ClockInReminder({ chatterId }: { chatterId: string | null }) {
  useAccessChangeNotices();
  const me = useMyShifts(!!chatterId);
  const clock = useClock(!!chatterId);
  const act = clock.act;
  const reminder = me.data?.reminder ?? null;
  const accounts = me.data?.accounts;

  useEffect(() => {
    if (!reminder || !chatterId) return;
    const key = `${chatterId}:${reminder.shift_id}:${reminder.occurrence_start}`;
    if (!claimReminder(key)) return;
    const creator = accounts?.find((a) => a.account_id === reminder.account_id)?.display_name
      ?? reminder.account_id;
    pushToast({
      id: `shift-reminder:${key}`,
      accountId: reminder.account_id,
      typeKey: null,
      rawType: "Shift reminder",
      user: null,
      text: `Your shift on ${creator} has started.`,
      createdAt: Date.now(),
      bubble: false,
      href: null,
      expiresAt: Date.now() + TOAST_TTL_MS,
      action: { label: "Clock in", run: () => void act("in") },
    });
  }, [reminder, accounts, chatterId, act]);

  return clock.picking ? <LazyClockDialog onClose={clock.closePicker} /> : null;
}
