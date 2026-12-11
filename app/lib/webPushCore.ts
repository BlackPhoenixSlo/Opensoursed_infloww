"use client";

import { inNativeShell, nativePlatform, shellTopic } from "@/lib/nativeShell";
import { hasShellNotify } from "@/lib/osNotify";
import { pushBody, pushWanted } from "@/lib/pushPrefs";
import { swEnabled } from "@/lib/registerImageSW";
import { relay, RelayError, relayReason } from "@/lib/relay";
import type { NotifSettings } from "@/lib/notifSettings";
import type { PushCore, PushKey, PushState, PushTransport, TestPushResult } from "./webPush";

export const SYNC_DEBOUNCE_MS = 1_000;
const READY_MS = 5_000;
const DRAIN_MS = 3_000;
export const LEAVE_MS = 5_000;
export const NOT_READY = "push is still starting, try again";
export const KEY_CHANGED = "the relay's push key changed, tap again";
const LOGGED_OUT = "signed out meanwhile";
export const OPTED_OUT = "alerts were turned off meanwhile";
const OFF = "off";

const dropped = (e: unknown) => e instanceof Error && (e.message === LOGGED_OUT || e.message === OPTED_OUT);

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

export function createWebPushRuntime(
  getState: () => PushState,
  set: (next: Partial<PushState>) => void,
) {
  let generation = 0;
  let synced: string | null = null;
  let closed = false;
  let optOutGeneration = 0;
  let lastSettings: NotifSettings | null = null;

  let key: Uint8Array<ArrayBuffer> | null = null;
  let reg: ServiceWorkerRegistration | null = null;
  let stale: PushSubscription | null = null;
  let priming: Promise<void> | null = null;
  let primeFailure: unknown = null;

  function staleOf(sub: PushSubscription | null, k: Uint8Array): PushSubscription | null {
    return sub && !sameKey(sub.options.applicationServerKey, k) ? sub : null;
  }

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

  async function put(request: Promise<{ id: string }>, k: string, gen: number): Promise<string> {
    try {
      const { id } = await request;
      if (gen !== generation) return id;
      synced = k;
      set({ id, failed: null });
      return id;
    } catch (e) {
      if (gen !== generation) throw e;
      const gone = e instanceof RelayError && [401, 403, 404].includes(e.status);
      const cur = getState();
      if (gone || !cur.id) synced = null;
      set({ id: gone ? null : cur.id, failed: why(e) });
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
  const current = (k: string) => (getState().id && synced === k ? getState().id : null);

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

  const nativeCore: PushCore = {
    put,
    queued,
    live: (gen) => gen === generation,
    still(gen) {
      if (gen !== generation) throw new Error(LOGGED_OUT);
      if (!lastSettings || !pushWanted(lastSettings)) throw new Error(OPTED_OUT);
    },
    wanted: () => (lastSettings && pushWanted(lastSettings) ? lastSettings : null),
    current,
    id: () => getState().id,
    lost,
    failed,
  };

  let native: PushTransport | null = null;
  let nativePromise: Promise<PushTransport> | null = null;

  function loadNativeTransport(): Promise<PushTransport> {
    if (native) return Promise.resolve(native);
    nativePromise ??= import("./nativePush").then((m) => {
      native ??= m.nativeTransport(nativeCore);
      return native;
    });
    return nativePromise;
  }

  function nativeSupportedQuick(): boolean {
    if (typeof window === "undefined") return false;
    const p = nativePlatform();
    return Boolean(window.Capacitor?.Plugins?.PushNotifications && shellTopic() && (p === "ios" || p === "android"));
  }

  function pushSupported(): boolean {
    if (!inNativeShell()) return web.supported();
    return native ? native.supported() : nativeSupportedQuick();
  }

  function pushPermission(): NotificationPermission | null {
    if (!inNativeShell()) return web.permission();
    return native ? native.permission() : null;
  }

  async function transportAsync(): Promise<PushTransport> {
    return inNativeShell() ? loadNativeTransport() : web;
  }

  function canTurnOffSync(): boolean {
    if (!inNativeShell()) return web.supported();
    if (native) return native.supported() || native.owed();
    return true;
  }

  async function primePush({ retryNative = false } = {}): Promise<void> {
    const t = await transportAsync();
    if (!t.supported(retryNative)) return;
    return t.prime().then(() => { primeFailure = null; set({}); }, (e) => { primeFailure = e; set({ failed: why(e) }); });
  }

  function subscribeWeb(settings: NotifSettings): Promise<string> {
    try {
      if (closed) throw new Error(LOGGED_OUT);
      if (!web.supported()) throw new Error("not supported here");
      if (!web.primed()) {
        const failure = relayReason(primeFailure) || primeFailure instanceof WebPushOff ? primeFailure : new Error(NOT_READY);
        void primePush();
        throw failure;
      }
      lastSettings = settings;
      return web.subscribe(settings).catch((e) => { failed(e); throw e; });
    } catch (e) {
      failed(e);
      return Promise.reject(e);
    }
  }

  function subscribePush(settings: NotifSettings, { retryNative = false } = {}): Promise<string> {
    if (!inNativeShell()) return subscribeWeb(settings);
    return (async () => {
      try {
        if (closed) throw new Error(LOGGED_OUT);
        const t = await loadNativeTransport();
        if (retryNative) {
          const intent = optOutGeneration;
          const session = generation;
          await primePush({ retryNative: true });
          if (closed || session !== generation) throw new Error(LOGGED_OUT);
          if (intent !== optOutGeneration || !pushWanted(settings)) throw new Error(OPTED_OUT);
        }
        if (!t.supported()) throw (retryNative ? primeFailure : null) ?? new Error("not supported here");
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
    })();
  }

  async function unsubscribeNow(gen: number): Promise<void> {
    synced = null;
    set({ id: null });
    const t = await transportAsync();
    if (!t.supported() && !t.owed()) return;
    await t.unsubscribe();
    if (gen === generation) synced = OFF;
  }

  function unsubscribePush(): Promise<void> {
    optOutGeneration++;
    lastSettings = null;
    return canTurnOffSync() ? queued(unsubscribeNow).catch(failed) : Promise.resolve();
  }

  let syncTimer: ReturnType<typeof setTimeout> | null = null;
  let syncForce = false;

  function syncPushImmediate(settings: NotifSettings, force = false): void {
    if (closed) return;
    if (inNativeShell() && !pushWanted(settings)) optOutGeneration++;
    if (!canTurnOffSync()) return;
    lastSettings = settings;
    void queued(async (gen) => {
      const t = await transportAsync();
      if (!pushWanted(settings)) {
        if (!t.supported() && !t.owed()) return;
        return synced === OFF && !forced(force) ? undefined : unsubscribeNow(gen);
      }
      if (!t.supported()) return;
      await t.sync(settings, gen, force);
    }).catch(failed);
  }
  const forced = (f: boolean) => f;

  function syncPush(settings: NotifSettings, { force = false }: { force?: boolean } = {}): void {
    if (closed) return;
    if (inNativeShell() && !pushWanted(settings)) optOutGeneration++;
    if (!canTurnOffSync()) return;
    lastSettings = settings;
    if (syncTimer) clearTimeout(syncTimer);
    syncForce ||= force;
    syncTimer = setTimeout(() => {
      const isForced = syncForce;
      syncTimer = null;
      syncForce = false;
      syncPushImmediate(settings, isForced);
    }, SYNC_DEBOUNCE_MS);
  }

  async function forgetPush(): Promise<void> {
    generation++;
    closed = true;
    (inNativeShell() ? native : web)?.cancel(new Error(LOGGED_OUT));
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

  async function leaveServer(to: string, go: (url: string) => void = (u) => window.location.replace(u)): Promise<void> {
    let cap: ReturnType<typeof setTimeout> | undefined;
    const cleanup = (async () => {
      await forgetPush();
      await (await transportAsync()).unsubscribe();
    })().catch(() => undefined);
    try {
      await Promise.race([cleanup, new Promise<void>((r) => { cap = setTimeout(r, LEAVE_MS); })]);
    } finally {
      clearTimeout(cap);
      go(to);
    }
  }

  async function showLocalNotification(title: string, options: NotificationOptions): Promise<void> {
    return (await transportAsync()).show(title, options);
  }

  function testPush(delayS: number): Promise<TestPushResult> {
    const id = getState().id;
    if (!id) return Promise.reject(new Error("push is off"));
    return relay.post<TestPushResult>("/push/test", { id, delay_s: delayS });
  }

  function reset(): void {
    if (syncTimer) clearTimeout(syncTimer);
    syncTimer = null;
    chain = Promise.resolve();
    syncForce = false;
    synced = null;
    closed = false;
    lastSettings = null;
    web.reset();
    native?.reset();
    primeFailure = null;
  }

  return {
    pushSupported,
    pushPermission,
    primePush,
    subscribePush,
    unsubscribePush,
    syncPush,
    syncPushImmediate,
    forgetPush,
    leaveServer,
    showLocalNotification,
    testPush,
    reset,
  };
}
