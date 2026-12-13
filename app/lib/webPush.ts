"use client";

import { useSyncExternalStore } from "react";

import { lazyModule } from "@/lib/lazyModule";
import { inNativeShell, nativePlatform, shellTopic } from "@/lib/nativeShell";
import { openNotification } from "@/lib/notificationLink";
import { hasShellNotify } from "@/lib/osNotify";
import { swEnabled } from "@/lib/registerImageSW";
import { relayReason } from "@/lib/relay";
import type { NotifSettings } from "@/lib/notifSettings";
import type { createWebPushRuntime } from "./webPushCore";

export interface PushPayload {
  v?: number;
  tag?: string;
  title?: string;
  body?: string;
  href?: string;
  type?: string;
  account_id?: string;
  icon?: string;
  at?: number;
  sub?: number;
}

export interface PushState {
  id: string | null;
  failed: string | null;
}

export interface PushCore {
  put(request: Promise<{ id: string }>, key: string, gen: number): Promise<string>;
  queued<T>(run: (gen: number) => Promise<T>): Promise<T>;
  live(gen: number): boolean;
  still(gen: number): void;
  wanted(): NotifSettings | null;
  current(key: string): string | null;
  id(): string | null;
  lost(failed: string | null): void;
  failed(e: unknown): void;
}

export interface PushTransport {
  supported(retryNative?: boolean): boolean;
  permission(): NotificationPermission | null;
  prime(): Promise<void>;
  primed(): boolean;
  subscribe(settings: NotifSettings): Promise<string>;
  sync(settings: NotifSettings, gen: number, forced: boolean): Promise<void>;
  show(title: string, options: NotificationOptions): Promise<void>;
  unsubscribe(): Promise<void>;
  owed(): boolean;
  cancel(reason: Error): void;
  reset(): void;
}

export type PushKey = ({ key: string } | { key: null; reason: string }) & { native?: Partial<Record<"apns" | "fcm", boolean>> };

export interface TestPushResult {
  status: number | null;
  reason: string;
}

export const SYNC_DEBOUNCE_MS = 1_000;
export const LEAVE_MS = 5_000;
export const NOT_READY = "push is still starting, try again";
export const KEY_CHANGED = "the relay's push key changed, tap again";
export const OPTED_OUT = "alerts were turned off meanwhile";

let state: PushState = { id: null, failed: null };
const listeners = new Set<() => void>();

function set(next: Partial<PushState>): void {
  state = { ...state, ...next };
  for (const fn of listeners) fn();
}

type Runtime = ReturnType<typeof createWebPushRuntime>;
let runtime: Runtime | null = null;
let runtimePromise: Promise<Runtime> | null = null;

function loadRuntime(): Promise<Runtime> {
  if (runtime) return Promise.resolve(runtime);
  runtimePromise ??= import("./webPushCore").then((m) => {
    runtime ??= m.createWebPushRuntime(() => state, set);
    return runtime;
  }, (e: unknown) => {
    runtimePromise = null;
    throw e;
  });
  return runtimePromise;
}

const nativeModLazy = lazyModule(() => import("./nativePush"));

export function isPushLive(): boolean {
  return state.id !== null;
}

export function pushId(): string | null {
  return state.id;
}

export function pushFailed(): string | null {
  return state.failed;
}

export function onPushState(fn: () => void): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

export function usePushState(): PushState {
  return useSyncExternalStore(
    onPushState,
    () => state,
    () => state,
  );
}

export function why(e: unknown): string {
  return relayReason(e) ?? (e instanceof Error ? e.message : String(e));
}

export function nativeSupportedQuick(): boolean {
  if (typeof window === "undefined") return false;
  const p = nativePlatform();
  return Boolean(window.Capacitor?.Plugins?.PushNotifications && shellTopic() && (p === "ios" || p === "android"));
}

export function webSupported(): boolean {
  return typeof window !== "undefined" && swEnabled() && "serviceWorker" in navigator &&
    "PushManager" in window && typeof Notification !== "undefined" && !hasShellNotify();
}

export function pushSupported(): boolean {
  if (runtime) return runtime.pushSupported();
  return inNativeShell() ? nativeSupportedQuick() : webSupported();
}

export function pushPermission(): NotificationPermission | null {
  if (runtime) return runtime.pushPermission();
  if (inNativeShell()) return null;
  return typeof Notification === "undefined" ? null : Notification.permission;
}

export function primePush(opts?: { retryNative?: boolean }): Promise<void> {
  return runtime ? runtime.primePush(opts) : loadRuntime().then((r) => r.primePush(opts), () => undefined);
}

export function subscribePush(settings: NotifSettings, opts?: { retryNative?: boolean }): Promise<string> {
  if (runtime) return runtime.subscribePush(settings, opts);
  if (!inNativeShell()) {
    const err = new Error(pushSupported() ? NOT_READY : "not supported here");
    set({ failed: why(err) });
    if (pushSupported()) void primePush();
    return Promise.reject(err);
  }
  return loadRuntime().then((r) => r.subscribePush(settings, opts));
}

export function unsubscribePush(): Promise<void> {
  return runtime ? runtime.unsubscribePush() : loadRuntime().then((r) => r.unsubscribePush());
}

let pendingSync: { settings: NotifSettings; force: boolean } | null = null;
let pendingSyncTimer: ReturnType<typeof setTimeout> | null = null;
let closedBeforeLoad = false;

export function syncPush(settings: NotifSettings, { force = false }: { force?: boolean } = {}): void {
  if (runtime) {
    runtime.syncPush(settings, { force });
    return;
  }
  if (closedBeforeLoad) return;
  if (!pushSupported() && !inNativeShell()) return;
  pendingSync = { settings, force: (pendingSync?.force ?? false) || force };
  if (pendingSyncTimer) clearTimeout(pendingSyncTimer);
  pendingSyncTimer = setTimeout(() => {
    const req = pendingSync;
    pendingSync = null;
    pendingSyncTimer = null;
    if (!req || closedBeforeLoad) return;
    void loadRuntime().then((r) => {
      if (!closedBeforeLoad) r.syncPushImmediate(req.settings, req.force);
    }, () => {});
  }, SYNC_DEBOUNCE_MS);
}

export function forgetPush(): Promise<void> {
  if (pendingSyncTimer) {
    clearTimeout(pendingSyncTimer);
    pendingSyncTimer = null;
  }
  pendingSync = null;
  if (runtime) return runtime.forgetPush();
  if (!runtimePromise) {
    closedBeforeLoad = true;
    set({ id: null });
    return Promise.resolve();
  }
  set({ id: null });
  return loadRuntime().then((r) => r.forgetPush(), () => { closedBeforeLoad = true; });
}

export async function leaveServer(to: string, go: (url: string) => void = (u) => window.location.replace(u)): Promise<void> {
  let cap: ReturnType<typeof setTimeout> | undefined;
  const cleanup = loadRuntime().then((r) => r.leave()).catch(() => undefined);
  try {
    await Promise.race([cleanup, new Promise<void>((r) => { cap = setTimeout(r, LEAVE_MS); })]);
  } finally {
    clearTimeout(cap);
    go(to);
  }
}

export async function showLocalNotification(title: string, options: NotificationOptions): Promise<void> {
  return (await loadRuntime()).showLocalNotification(title, options);
}

export function testPush(delayS: number): Promise<TestPushResult> {
  if (!state.id) return Promise.reject(new Error("push is off"));
  return runtime ? runtime.testPush(delayS) : loadRuntime().then((r) => r.testPush(delayS));
}

function iosApp(): { ios: boolean; installed: boolean } {
  if (typeof navigator === "undefined" || inNativeShell()) return { ios: false, installed: false };
  const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) ||
    (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
  const installed = (navigator as { standalone?: boolean }).standalone === true ||
    (typeof matchMedia === "function" && matchMedia("(display-mode: standalone)").matches);
  return { ios, installed };
}

export function iosTab(): boolean {
  const { ios, installed } = iosApp();
  return ios && !installed;
}

export function iosStandalone(): boolean {
  const { ios, installed } = iosApp();
  return ios && installed;
}

function onWorkerMessage(handle: (d: { type?: unknown; href?: unknown; payload?: unknown }, e: MessageEvent) => void): () => void {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return () => {};
  const sw = navigator.serviceWorker;
  const onMessage = (e: MessageEvent) => {
    const d = e.data as { type?: unknown } | null;
    if (d && typeof d === "object") handle(d, e);
  };
  sw.addEventListener("message", onMessage);
  sw.startMessages?.();
  return () => sw.removeEventListener("message", onMessage);
}

export function listenNotificationClicks(): () => void {
  const offWorker = onWorkerMessage((d) => {
    if (d.type === "open-notification" && typeof d.href === "string" && d.href.startsWith("/") && !d.href.startsWith("//")) {
      openNotification(d.href);
    }
  });
  if (!inNativeShell()) return offWorker;
  const nativeMod = nativeModLazy.current;
  if (nativeMod) {
    const offNative = nativeMod.listenNativeTaps(openNotification);
    return () => {
      offWorker();
      offNative();
    };
  }
  let stopped = false;
  let offNative: (() => void) | null = null;
  void nativeModLazy.preload().then((m) => {
    if (stopped) return;
    offNative = m.listenNativeTaps(openNotification);
  }, () => {});
  return () => {
    stopped = true;
    offWorker();
    offNative?.();
  };
}

export function listenPushNotices(onNotice: (payload: PushPayload | null) => boolean): () => void {
  return onWorkerMessage((d, e) => {
    if (d.type !== "push-notice") return;
    let took = false;
    try {
      took = onNotice(d.payload && typeof d.payload === "object" ? (d.payload as PushPayload) : null) === true;
    } finally {
      e.ports?.[0]?.postMessage(took);
    }
  });
}

export function resetPushForTests(): void {
  if (pendingSyncTimer) {
    clearTimeout(pendingSyncTimer);
    pendingSyncTimer = null;
  }
  pendingSync = null;
  closedBeforeLoad = false;
  runtime?.reset();
  state = { id: null, failed: null };
}
