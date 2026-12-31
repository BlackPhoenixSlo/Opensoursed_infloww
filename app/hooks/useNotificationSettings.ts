"use client";


import { useMemo } from "react";

import {
  readFreshNotifSettings,
  useStoredNotifSettings,
  writeNotifSettings,
  type AlertKind,
  type NotifSettings,
  type NotifTypeKey,
  type ProKey,
  type SoundPref,
} from "@/lib/notifSettings";
import type { Platform } from "@/lib/platform";

type Patch = Partial<NotifSettings>;

function update(patch: Patch | ((stored: NotifSettings) => Patch)) {
  const stored = readFreshNotifSettings();
  writeNotifSettings({ ...stored, ...(typeof patch === "function" ? patch(stored) : patch) });
}

const setToast = (key: NotifTypeKey, on: boolean) => update((s) => ({ toast: { ...s.toast, [key]: on } }));
const setBubble = (key: NotifTypeKey, on: boolean) => update((s) => ({ bubble: { ...s.bubble, [key]: on } }));
const setPro = (key: ProKey, on: boolean) => update((s) => ({ pro: { ...s.pro, [key]: on } }));
const setPlatform = (p: Platform, on: boolean) => update((s) => ({ platforms: { ...s.platforms, [p]: on } }));
const setSound = (kind: AlertKind, pref: Partial<SoundPref>) =>
  update((s) => ({ sounds: { ...s.sounds, [kind]: { ...s.sounds[kind], ...pref } } }));

export function useNotificationSettings() {
  const [settings] = useStoredNotifSettings();
  return useMemo(() => ({ settings, update, setToast, setBubble, setPro, setPlatform, setSound }), [settings]);
}
