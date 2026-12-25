"use client";

import { createContext, useContext, useSyncExternalStore } from "react";

import {
  DEFAULT_PLATFORM, PLATFORM_KEY, PLATFORM_NAME, parsePlatform as parse, platformRow, type AccountPlatform, type Platform,
} from "@/lib/platformTable";

export * from "@/lib/platformTable";

export const copyPlatformName = (p: AccountPlatform | null | undefined): string =>
  platformRow(p)?.label ?? PLATFORM_NAME.onlyfans;

export const shortPlatformName = (p: AccountPlatform): string =>
  p === "onlyfans" ? "OF" : platformRow(p)?.label ?? "the platform";

export const aOrAn = (name: string): string => (/^[aeiou]/i.test(name) ? `an ${name}` : `a ${name}`);

const listeners = new Set<() => void>();
const changeListeners = new Set<(p: Platform) => void>();
let current: Platform | null = null;
let storageHooked = false;

function read(): Platform {
  if (current === null) {
    try {
      current = parse(window.localStorage.getItem(PLATFORM_KEY));
    } catch {
      current = DEFAULT_PLATFORM;
    }
  }
  return current;
}

function apply(p: Platform): void {
  current = p;
  for (const fn of listeners) fn();
  for (const fn of changeListeners) fn(p);
}

function hookStorage(): void {
  if (storageHooked || typeof window === "undefined") return;
  storageHooked = true;
  window.addEventListener("storage", (e) => {
    if (e.key !== PLATFORM_KEY) return;
    const p = parse(e.newValue);
    if (p !== read()) apply(p);
  });
}

function subscribe(fn: () => void): () => void {
  hookStorage();
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export const getPlatform = (): Platform => read();

export function setPlatform(p: Platform): void {
  if (read() === p) return;
  try {
    window.localStorage.setItem(PLATFORM_KEY, p);
  } catch { /* private mode: the choice lasts this page */ }
  apply(p);
}

export function onPlatformChange(fn: (p: Platform) => void): () => void {
  hookStorage();
  changeListeners.add(fn);
  return () => {
    changeListeners.delete(fn);
  };
}

/** Server render and hydration read OnlyFans. */
export function usePlatform(): Platform {
  return useSyncExternalStore(subscribe, read, () => DEFAULT_PLATFORM);
}

export const AllPlatformsContext = createContext(false);

export function useFallbackPlatform(): Platform {
  const all = useContext(AllPlatformsContext);
  const sidebar = usePlatform();
  return all && platformRow(sidebar).combined ? DEFAULT_PLATFORM : sidebar;
}

export function resetPlatformForTests(): void {
  current = null;
}
