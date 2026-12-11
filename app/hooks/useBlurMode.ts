"use client";


import { createStoredValue } from "@/lib/storageSync";

export type BlurMode = "off" | "hover" | "constant";

const STORAGE_KEY = "chatterly:blur-mode";
const LAST_ON_KEY = "chatterly:blur-mode-last";
const EVENT = "chatterly-blur-mode-change";

function isMode(v: unknown): v is BlurMode {
  return v === "off" || v === "hover" || v === "constant";
}

const blurMode = createStoredValue<BlurMode>(
  STORAGE_KEY, EVENT, "off", (raw) => (isMode(raw) ? raw : "off"), (v) => (v === "off" ? null : v),
);

export const readBlurMode = blurMode.read;

export function setBlurMode(next: BlurMode): void {
  if (next !== "off") {
    try { window.localStorage.setItem(LAST_ON_KEY, next); } catch { }
  }
  blurMode.set(next);
}

export function useBlurMode(): [BlurMode, (next: BlurMode) => void] {
  return [blurMode.use()[0], setBlurMode];
}

export function useSfw(): [boolean, () => void] {
  const [mode] = useBlurMode();
  const on = mode !== "off";
  return [on, () => setBlurMode(on ? "off" : readLastOnBlurMode())];
}

export function readLastOnBlurMode(): BlurMode {
  if (typeof window === "undefined") return "hover";
  const raw = window.localStorage.getItem(LAST_ON_KEY);
  return isMode(raw) && raw !== "off" ? raw : "hover";
}

export function blurImageClass(mode: BlurMode): string {
  if (mode === "hover") return "blur-md hover:blur-none transition-[filter] duration-200";
  if (mode === "constant") return "blur-md";
  return "";
}

export function blurGroupClass(mode: BlurMode): string {
  if (mode === "hover") return "blur-md group-hover:blur-none transition-[filter] duration-200";
  if (mode === "constant") return "blur-md";
  return "";
}
