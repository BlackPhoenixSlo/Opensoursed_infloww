"use client";


import { useSyncExternalStore } from "react";

import { readStored, subscribeToStorage } from "@/lib/storageSync";

export type Theme = "dark" | "light";

const STORAGE_KEY = "chatterly:theme";

const asTheme = (v: string | null): Theme => (v === "light" ? "light" : "dark");
const readTheme = () => asTheme(document.documentElement.getAttribute("data-theme"));
const readers = new Set<() => void>();
const notify = () => { for (const onChange of [...readers]) onChange(); };
const onOtherWindow = subscribeToStorage(STORAGE_KEY, STORAGE_KEY);
let observer: MutationObserver | null = null;
let offStorage: (() => void) | null = null;

function showTheme(next: Theme) {
  document.documentElement.setAttribute("data-theme", next);
  observer?.takeRecords();
  notify();
}

function setTheme(next: Theme) {
  try { window.localStorage.setItem(STORAGE_KEY, next); } catch { }
  showTheme(next);
}

const toggle = () => setTheme(readTheme() === "dark" ? "light" : "dark");

function subscribe(onChange: () => void) {
  if (readers.size === 0) {
    observer = new MutationObserver(notify);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    offStorage = onOtherWindow(() => showTheme(asTheme(readStored(STORAGE_KEY))));
  }
  readers.add(onChange);
  return () => {
    readers.delete(onChange);
    if (readers.size > 0) return;
    observer?.disconnect();
    offStorage?.();
    observer = offStorage = null;
  };
}

export function useTheme() {
  const theme = useSyncExternalStore(subscribe, readTheme, () => asTheme(null));
  return { theme, setTheme, toggle };
}
