"use client";

import { useEffect, useSyncExternalStore } from "react";

import type { FanId } from "@/lib/fanId";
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

const reminders = new Map<string, Reminder>();
const timers = new Map<string, number>();
const listeners = new Set<() => void>();

function publish() {
  for (const fn of listeners) fn();
}

function subscribe(fn: () => void) {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

export function reminderKey(accountId: string | null, fanId: FanId | null): string | null {
  return accountId && fanId != null ? `chatterly:timed-reminder:${accountId}:${fanId}` : null;
}

function fire(key: string, fireAt: number) {
  timers.delete(key);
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
    return;
  }
  reminders.set(key, { fireAt, due: false });
  timers.set(key, window.setTimeout(() => fire(key, fireAt), left));
  publish();
}

export function startReminder(key: string, minutes: number) {
  const fireAt = Date.now() + minutes * 60_000;
  try { window.localStorage.setItem(key, String(fireAt)); } catch { }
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
  let fireAt = 0;
  try { fireAt = Number(window.localStorage.getItem(key)); } catch { }
  if (fireAt > 0) arm(key, fireAt);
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
