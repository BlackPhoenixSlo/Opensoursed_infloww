"use client";

import { useEffect, useSyncExternalStore } from "react";

import { trimStoragePrefix } from "@/lib/boundedStoragePrefix";
import type { FanId } from "@/lib/fanId";
import { registerIdentityReset } from "@/lib/identityReset";
import { enqueueIdlePreload } from "@/lib/idlePreload";
import { lazyModule } from "@/lib/lazyModule";
import { loadNoClick, noClickWarmTask } from "@/lib/noClickModule";
import { readNotifSettings } from "@/lib/notifSettings";

const osNotifyMod = lazyModule(() => import("@/lib/osNotify"));
const alertSoundsMod = lazyModule(() => import("@/lib/alertSounds"));

export interface Reminder {
  fireAt: number;
  due: boolean;
}

const REMINDER_PREFIX = "chatterly:timed-reminder:";
export const TIMED_REMINDER_CAP = 100;
const reminders = new Map<string, Reminder>();
const timers = new Map<string, number>();
const listeners = new Set<() => void>();

export function reminderCount(): number {
  return reminders.size;
}

function resetReminders(): void {
  if (typeof window !== "undefined") {
    for (const id of timers.values()) window.clearTimeout(id);
  }
  timers.clear();
  reminders.clear();
  publish();
}

registerIdentityReset(resetReminders);

function evictReminderOverflow(keepKey: string): void {
  while (reminders.size > TIMED_REMINDER_CAP) {
    let victim: string | undefined;
    for (const [k, r] of reminders) {
      if (k === keepKey || !r.due) continue;
      victim = k;
      break;
    }
    if (!victim) break;
    if (typeof window !== "undefined") window.clearTimeout(timers.get(victim));
    timers.delete(victim);
    reminders.delete(victim);
  }
}

function publish() {
  for (const fn of listeners) fn();
}

function subscribe(fn: () => void) {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

export function reminderKey(accountId: string | null, fanId: FanId | null): string | null {
  return accountId && fanId != null ? `${REMINDER_PREFIX}${accountId}:${fanId}` : null;
}

function parseStoredReminder(raw: string | null): Reminder | null {
  if (!raw) return null;
  if (raw.endsWith(":due")) {
    const fireAt = Number(raw.slice(0, -4));
    return Number.isFinite(fireAt) && fireAt > 0 ? { fireAt, due: true } : null;
  }
  const fireAt = Number(raw);
  return Number.isFinite(fireAt) && fireAt > 0 ? { fireAt, due: false } : null;
}

function fire(key: string, fireAt: number) {
  timers.delete(key);
  try {
    if (typeof window !== "undefined") {
      const stored = parseStoredReminder(window.localStorage.getItem(key));
      if (stored && !stored.due && stored.fireAt !== fireAt) {
        arm(key, stored.fireAt);
        return;
      }
      if (stored) {
        window.localStorage.setItem(key, `${fireAt}:due`);
      }
    }
  } catch { }
  reminders.set(key, { fireAt, due: true });
  publish();
  const settings = readNotifSettings();
  if (settings.osPing && !document.hasFocus()) {
    void loadNoClick(osNotifyMod, "os_notify")
      .then((m) => m?.osNotify({ id: key, title: "Timed reminder", body: "Time's up" }))
      .catch(() => {});
  }
  if (settings.sounds.reminder.on) {
    void loadNoClick(alertSoundsMod, "alert_sounds")
      .then((m) => m?.playAlertOnce(key, settings.sounds.reminder.sound))
      .catch(() => {});
  }
}

function arm(key: string, fireAt: number) {
  window.clearTimeout(timers.get(key));
  const left = fireAt - Date.now();
  if (left <= 0) {
    fire(key, fireAt);
    evictReminderOverflow(key);
    return;
  }
  reminders.set(key, { fireAt, due: false });
  timers.set(key, window.setTimeout(() => fire(key, fireAt), left));
  evictReminderOverflow(key);
  publish();
}

export function startReminder(key: string, minutes: number) {
  const now = Date.now();
  const fireAt = now + minutes * 60_000;
  try {
    window.localStorage.setItem(key, String(fireAt));
    trimStoragePrefix(REMINDER_PREFIX, key, TIMED_REMINDER_CAP, window.localStorage, {
      canEvict: (k, storage) => {
        const parsed = parseStoredReminder(storage.getItem(k));
        return !parsed || parsed.due;
      },
    });
  } catch { }
  arm(key, fireAt);
}

export function clearReminder(key: string) {
  window.clearTimeout(timers.get(key));
  timers.delete(key);
  reminders.delete(key);
  try { window.localStorage.removeItem(key); } catch { }
  publish();
}

function restoreReminder(key: string) {
  if (reminders.has(key)) return;
  let parsed: Reminder | null = null;
  try { parsed = parseStoredReminder(window.localStorage.getItem(key)); } catch { }
  if (!parsed) return;
  if (parsed.due) {
    reminders.set(key, parsed);
    evictReminderOverflow(key);
    publish();
    return;
  }
  arm(key, parsed.fireAt);
}

export function useReminder(key: string | null): Reminder | undefined {
  useEffect(() => { if (key) restoreReminder(key); }, [key]);
  useEffect(() => enqueueIdlePreload([
    noClickWarmTask(osNotifyMod, "os_notify"),
    noClickWarmTask(alertSoundsMod, "alert_sounds"),
  ]), []);
  return useSyncExternalStore(
    subscribe,
    () => (key ? reminders.get(key) : undefined),
    () => undefined,
  );
}
