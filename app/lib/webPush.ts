"use client";


import { useSyncExternalStore } from "react";

import { listenNativeTaps, nativeTransport } from "@/lib/nativePush";
import { inNativeShell } from "@/lib/nativeShell";
import { relay, RelayError, relayReason } from "@/lib/relay";
import { openNotification } from "@/lib/notificationLink";
import { hasShellNotify } from "@/lib/osNotify";
import { swEnabled } from "@/lib/registerImageSW";
import { pushBody, pushWanted } from "@/lib/pushPrefs";
import type { NotifSettings } from "@/lib/notifSettings";

export interface PushPayload {
  v?: number;
  tag?: string;
  title?: string;
  body?: string;
  href?: string;
  type?: string;
  account_id?: string;
  icon?: string;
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

export const SYNC_DEBOUNCE_MS = 1_000;
const READY_MS = 5_000;
const DRAIN_MS = 3_000;
export const LEAVE_MS = 5_000;

let state: PushState = { id: null, failed: null };
// Bumped by logout: an in-flight PUT/DELETE must not revive the id.
let generation = 0;
let synced: string | null = null;
let closed = false;
let optOutGeneration = 0;
let lastSettings: NotifSettings | null = null;
const OFF = "off";
const listeners = new Set<() => void>();

function set(next: Partial<PushState>): void {
  state = { ...state, ...next };
  for (const fn of listeners) fn();
}

export function pushSupported(): boolean {
  return transport().supported();
}

function canTurnOff(): boolean {
  return pushSupported() || transport().owed();
}

export function pushPermission(): NotificationPermission | null {
  return transport().permission();
}

export function isPushLive(): boolean {
  return state.id !== null;
}

export function pushId(): string | null {
  return state.id;
}

export function pushFailed(): string | null {
  return state.failed;
}

export function usePushState(): PushState {
  return useSyncExternalStore(
    (fn) => { listeners.add(fn); return () => { listeners.delete(fn); }; },
    () => state,
    () => state,
  );
}

export function why(e: unknown): string {
  return relayReason(e) ?? (e instanceof Error ? e.message : String(e));
}

async function registration(): Promise<ServiceWorkerRegistration> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error("no service worker")), READY_MS);
  });
  try {
    return await Promise.race([navigator.serviceWorker.ready, late]);
  } finally {
    clearTimeout(timer);
  }
}

function fromB64url(s: string): Uint8Array<ArrayBuffer> {
  const b = atob(s.replace(/-/g, "+").replace(/_/g, "/"));
  const out = new Uint8Array(b.length);
  for (let i = 0; i < b.length; i++) out[i] = b.charCodeAt(i);
  return out;
}

class WebPushOff extends Error {}

function keyOf(r: PushKey): Uint8Array<ArrayBuffer> {
  if (r.key === null) throw new WebPushOff(r.reason);
  return fromB64url(r.key);
}

function sameKey(have: ArrayBuffer | null | undefined, want: Uint8Array): boolean {
  if (!have) return false;
  const a = new Uint8Array(have);
  return a.length === want.length && a.every((x, i) => x === want[i]);
}

export const NOT_READY = "push is still starting, try again";
export const KEY_CHANGED = "the relay's push key changed, tap again";
const LOGGED_OUT = "signed out meanwhile";
export const OPTED_OUT = "alerts were turned off meanwhile";
const dropped = (e: unknown) => e instanceof Error && (e.message === LOGGED_OUT || e.message === OPTED_OUT);

let key: Uint8Array<ArrayBuffer> | null = null;
let reg: ServiceWorkerRegistration | null = null;
let stale: PushSubscription | null = null;

function staleOf(sub: PushSubscription | null, k: Uint8Array): PushSubscription | null {
  return sub && !sameKey(sub.options.applicationServerKey, k) ? sub : null;
}

let priming: Promise<void> | null = null;
let primeFailure: unknown = null;

function readyNow(): { key: Uint8Array<ArrayBuffer>; reg: ServiceWorkerRegistration } {
  if (!key || !reg) throw new Error(NOT_READY);
  return { key, reg };
}

async function ready(): Promise<{ key: Uint8Array<ArrayBuffer>; reg: ServiceWorkerRegistration }> {
  if (!key || !reg) {
    priming ??= (async () => {
      const r = reg ?? await registration();
      const k = key ?? keyOf(await relay.get<PushKey>("/push/key"));
      stale = staleOf(await r.pushManager.getSubscription(), k);
      reg = r;
      key = k;
    })().finally(() => { priming = null; });
    await priming;
  }
  return readyNow();
}

async function put(request: Promise<{ id: string }>, key: string, gen: number): Promise<string> {
  try {
    const { id } = await request;
    if (gen !== generation) return id;
    synced = key;
    set({ id, failed: null });
    return id;
  } catch (e) {
    if (gen !== generation) throw e;
    const gone = e instanceof RelayError && [401, 403, 404].includes(e.status);
    if (gone || !state.id) synced = null;
    set({ id: gone ? null : state.id, failed: why(e) });
    throw e;
  }
}

function putSub(sub: PushSubscription, settings: NotifSettings, gen: number): Promise<string> {
  if (gen !== generation) return Promise.reject(new Error(LOGGED_OUT));
  const keys = sub.toJSON().keys ?? {};
  const prefs = pushBody(settings);
  return put(relay.put<{ id: string }>("/push/subscription", {
    endpoint: sub.endpoint, keys: { p256dh: keys.p256dh, auth: keys.auth }, ...prefs,
  }), JSON.stringify(prefs), gen);
}

const applicationServerKey = (k: Uint8Array<ArrayBuffer>) => ({ userVisibleOnly: true, applicationServerKey: k });

const current = (k: string) => (state.id && synced === k ? state.id : null);

function lost(reason: string | null): void {
  synced = null;
  set({ id: null, failed: reason });
}

async function syncNow(settings: NotifSettings, gen: number): Promise<void> {
  const k = await ready();
  let sub = await k.reg.pushManager.getSubscription();
  stale = staleOf(sub, k.key);
  if (stale) {
    lost("the relay's push key changed");
    return;
  }
  sub ??= await k.reg.pushManager.subscribe(applicationServerKey(k.key));
  await putSub(sub, settings, gen);
}

const web: PushTransport = {
  supported: () => typeof window !== "undefined" && swEnabled() && "serviceWorker" in navigator &&
    "PushManager" in window && typeof Notification !== "undefined" && !hasShellNotify(),
  permission: () => (typeof Notification === "undefined" ? null : Notification.permission),
  prime: async () => { await ready(); },
  primed: () => key !== null && reg !== null,
  async subscribe(settings) {
    const k = readyNow();
    const dropping = stale?.unsubscribe().catch(() => false);
    let sub: PushSubscription;
    try {
      sub = await k.reg.pushManager.subscribe(applicationServerKey(k.key));
    } catch (e) {
      if (!dropping || !(await dropping)) throw e;
      stale = null;
      throw new Error(KEY_CHANGED);
    }
    stale = null;
    return await queued((gen) => putSub(sub, settings, gen));
  },
  async sync(settings, gen, forced) {
    if (Notification.permission !== "granted") return;
    if (!forced && current(JSON.stringify(pushBody(settings)))) return;
    await syncNow(settings, gen);
  },
  async show(title, options) {
    await (await registration()).showNotification(title, options);
  },
  async unsubscribe() {
    const sub = await (reg ?? await registration().catch(() => null))?.pushManager.getSubscription();
    if (sub) await relay.delete("/push/subscription", undefined, { endpoint: sub.endpoint });
  },
  owed: () => false,
  cancel: () => {},
  reset() {
    key = null;
    reg = null;
    stale = null;
    priming = null;
  },
};

let chain: Promise<unknown> = Promise.resolve();
function queued<T>(run: (gen: number) => Promise<T>): Promise<T> {
  if (closed) return Promise.reject(new Error(LOGGED_OUT));
  const gen = generation;
  const next = chain.then(() => {
    if (gen !== generation) throw new Error(LOGGED_OUT);
    return run(gen);
  });
  chain = next.catch(() => undefined);
  return next;
}
const failed = (e: unknown) => { if (!dropped(e)) set({ failed: why(e) }); };

const native = nativeTransport({
  put,
  queued,
  live: (gen) => gen === generation,
  still(gen) {
    if (gen !== generation) throw new Error(LOGGED_OUT);
    if (!lastSettings || !pushWanted(lastSettings)) throw new Error(OPTED_OUT);
  },
  wanted: () => (lastSettings && pushWanted(lastSettings) ? lastSettings : null),
  current,
  id: () => state.id,
  lost,
  failed,
});

function transport(): PushTransport {
  return inNativeShell() ? native : web;
}

export function primePush({ retryNative = false } = {}): Promise<void> {
  const t = transport();
  if (!t.supported(retryNative)) return Promise.resolve();
  return t.prime().then(() => { primeFailure = null; set({}); }, (e) => { primeFailure = e; set({ failed: why(e) }); });
}

export async function subscribePush(settings: NotifSettings, { retryNative = false } = {}): Promise<string> {
  try {
    if (closed) throw new Error(LOGGED_OUT);
    const t = transport();
    if (t === native && retryNative) {
      const intent = optOutGeneration;
      const session = generation;
      await primePush({ retryNative: true });
      if (closed || session !== generation) throw new Error(LOGGED_OUT);
      if (intent !== optOutGeneration || !pushWanted(settings)) throw new Error(OPTED_OUT);
    }
    if (!t.supported()) throw (t === native && retryNative ? primeFailure : null) ?? new Error("not supported here");
    if (!t.primed()) {
      const failure = relayReason(primeFailure) || primeFailure instanceof WebPushOff ? primeFailure : new Error(NOT_READY);
      void primePush();
      throw failure;
    }
    lastSettings = settings;
    return await t.subscribe(settings);
  } catch (e) {
    failed(e);
    throw e;
  }
}

async function unsubscribeNow(gen: number): Promise<void> {
  synced = null;
  set({ id: null });
  await transport().unsubscribe();
  if (gen === generation) synced = OFF;
}

export function unsubscribePush(): Promise<void> {
  optOutGeneration++;
  lastSettings = null;
  return canTurnOff() ? queued(unsubscribeNow).catch(failed) : Promise.resolve();
}

let syncTimer: ReturnType<typeof setTimeout> | null = null;
let syncForce = false;

export function syncPush(settings: NotifSettings, { force = false }: { force?: boolean } = {}): void {
  if (closed) return;
  if (inNativeShell() && !pushWanted(settings)) optOutGeneration++;
  if (!canTurnOff()) return;
  lastSettings = settings;
  if (syncTimer) clearTimeout(syncTimer);
  syncForce ||= force;
  syncTimer = setTimeout(() => {
    const forced = syncForce;
    syncTimer = null;
    syncForce = false;
    void queued(async (gen) => {
      if (!pushWanted(settings)) return synced === OFF && !forced ? undefined : unsubscribeNow(gen);
      if (!pushSupported()) return;
      await transport().sync(settings, gen, forced);
    }).catch(failed);
  }, SYNC_DEBOUNCE_MS);
}

export async function forgetPush(): Promise<void> {
  generation++;
  closed = true;
  transport().cancel(new Error(LOGGED_OUT));
  if (syncTimer) clearTimeout(syncTimer);
  syncTimer = null;
  syncForce = false;
  synced = null;
  set({ id: null });
  let cap: ReturnType<typeof setTimeout> | undefined;
  try {
    await Promise.race([chain, new Promise<void>((r) => { cap = setTimeout(r, DRAIN_MS); })]);
  } finally {
    clearTimeout(cap);
  }
}

export async function leaveServer(to: string, go: (url: string) => void = (u) => window.location.replace(u)): Promise<void> {
  let cap: ReturnType<typeof setTimeout> | undefined;
  const cleanup = (async () => {
    await forgetPush();
    await transport().unsubscribe();
  })().catch(() => undefined);
  try {
    await Promise.race([cleanup, new Promise<void>((r) => { cap = setTimeout(r, LEAVE_MS); })]);
  } finally {
    clearTimeout(cap);
    go(to);
  }
}

export function showLocalNotification(title: string, options: NotificationOptions): Promise<void> {
  return transport().show(title, options);
}

export interface TestPushResult {
  status: number | null;
  reason: string;
}

export function testPush(delayS: number): Promise<TestPushResult> {
  if (!state.id) return Promise.reject(new Error("push is off"));
  return relay.post<TestPushResult>("/push/test", { id: state.id, delay_s: delayS });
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
  const offNative = listenNativeTaps(openNotification);
  return () => {
    offWorker();
    offNative();
  };
}

export function listenPushNotices(onNotice: (payload: unknown) => boolean): () => void {
  return onWorkerMessage((d, e) => {
    if (d.type !== "push-notice") return;
    let took = false;
    try {
      took = onNotice(d.payload) === true;
    } finally {
      e.ports?.[0]?.postMessage(took);
    }
  });
}

export function resetPushForTests(): void {
  if (syncTimer) clearTimeout(syncTimer);
  syncTimer = null;
  chain = Promise.resolve();
  syncForce = false;
  synced = null;
  closed = false;
  lastSettings = null;
  web.reset();
  native.reset();
  primeFailure = null;
  state = { id: null, failed: null };
}
