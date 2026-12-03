"use client";

import { localPath } from "@/components/auth/nextPath";
import { nativePushReady } from "@/lib/androidShell";
import { inNativeShell, nativePlatform, shellTopic } from "@/lib/nativeShell";
import { relay, RelayError } from "@/lib/relay";
import { pushBody } from "@/lib/pushPrefs";
import type { NotifSettings } from "@/lib/notifSettings";
import type { PushCore, PushKey, PushTransport } from "@/lib/webPush";

type NativeProvider = "apns" | "fcm";
type Permission = "granted" | "denied" | "default";
type Plugin = NonNullable<NonNullable<Window["Capacitor"]>["Plugins"]["PushNotifications"]>;
type Waiter = { token: (value: string) => void; error: (e: Error) => void };

const STORE = "chatterly:push-native-endpoint";
const TOKEN_MS = 15_000;
const BLOCKED = "notifications are blocked for this app";

function plugin(): Plugin | undefined {
  return typeof window === "undefined" ? undefined : window.Capacitor?.Plugins?.PushNotifications;
}

function nativeProvider(): NativeProvider | null {
  const p = nativePlatform();
  return p === "ios" ? "apns" : p === "android" ? "fcm" : null;
}

function permissionOf(r: { receive: string }): Permission {
  return r.receive === "granted" ? "granted" : r.receive === "denied" ? "denied" : "default";
}

function wireToken(token: string): string {
  return nativeProvider() === "apns" ? token.toLowerCase() : token;
}

function nativeEndpoint(token: string): string {
  return `native:${nativeProvider()}:${shellTopic()}:${wireToken(token)}`;
}

const relaySaysNotConfigured = (e: unknown) => e instanceof RelayError && e.status === 503
  && typeof (e.body as { detail?: { reason?: unknown } } | null)?.detail?.reason === "string";

export function nativeTransport(core: PushCore): PushTransport {
  let off = false;
  let ready = false;
  let priming: Promise<void> | null = null;
  let cachedPermission: Permission | null = null;
  let memo: string | null | undefined;
  let waiter: Waiter | null = null;
  let wired: Promise<unknown> | null = null;

  async function permission(): Promise<Permission> {
    const p = plugin();
    cachedPermission = p ? permissionOf(await p.checkPermissions()) : "denied";
    return cachedPermission;
  }

  async function requestPermission(): Promise<Permission> {
    const p = plugin();
    cachedPermission = p ? permissionOf(await p.requestPermissions()) : "denied";
    return cachedPermission;
  }

  function rememberedEndpoint(): string | null {
    if (memo !== undefined) return memo;
    try {
      return localStorage.getItem(STORE);
    } catch {
      return null;
    }
  }

  function remember(ep: string | null): void {
    memo = ep;
    try {
      if (ep) localStorage.setItem(STORE, ep);
      else localStorage.removeItem(STORE);
    } catch { }
  }

  function onUnaskedToken(token: string): void {
    const s = core.wanted();
    if (s) void core.queued((gen) => sync(s, gen, false, token)).catch(core.failed);
  }

  function wire(p: Plugin): Promise<unknown> {
    wired ??= Promise.allSettled([
      p.addListener("registration", (t) => { if (waiter) waiter.token(t.value); else onUnaskedToken(t.value); }),
      p.addListener("registrationError", (e) => waiter?.error(new Error(e.error || "push registration failed"))),
    ]).then((rs) => {
      const bad = rs.find((r) => r.status === "rejected");
      if (!bad) return;
      for (const r of rs) if (r.status === "fulfilled") void r.value.remove();
      wired = null;
      throw bad.reason;
    });
    return wired;
  }

  async function token(): Promise<string> {
    const p = plugin();
    if (!p) throw new Error("no push plugin in this app");
    let resolve!: () => void;
    let fail!: (e: Error) => void;
    const next = new Promise<void>((res) => { resolve = res; });
    const failed = new Promise<never>((_, rej) => { fail = rej; });
    failed.catch(() => undefined);
    let latest = "";
    const me: Waiter = { token: (v) => { latest = v; resolve(); }, error: (e) => fail(e) };
    waiter = me;
    const timer = setTimeout(() => fail(new Error("the phone gave no push token")), TOKEN_MS);
    try {
      await Promise.race([wire(p), failed]);
      await Promise.race([Promise.all([p.register(), next]), failed]);
      return latest;
    } finally {
      clearTimeout(timer);
      if (waiter === me) waiter = null;
    }
  }

  async function prime(): Promise<void> {
    if (ready) return;
    priming ??= (async () => {
      let r: PushKey;
      try {
        r = await relay.get<PushKey>("/push/key");
      } catch (e) {
        if (relaySaysNotConfigured(e)) off = true;
        throw e;
      }
      const provider = nativeProvider();
      if (!provider || !r.native?.[provider]) {
        off = true;
        throw new Error(`${provider} push is not configured on this relay`);
      }
      if (!(await nativePushReady())) {
        off = true;
        throw new Error("push is not set up in this app");
      }
      await permission();
      ready = true;
    })().finally(() => { priming = null; });
    await priming;
  }

  async function register(settings: NotifSettings, gen: number, always: boolean, fresh?: string): Promise<string> {
    core.still(gen);
    const t = fresh ?? await token();
    core.still(gen);
    const endpoint = nativeEndpoint(t);
    const prefs = pushBody(core.wanted() ?? settings);
    const key = JSON.stringify([endpoint, prefs]);
    const have = always ? null : core.current(key);
    if (have) return have;
    const old = rememberedEndpoint();
    const id = await core.put(relay.put<{ id: string }>("/push/native", {
      provider: nativeProvider(), topic: shellTopic(), token: wireToken(t), ...prefs,
    }), key, gen);
    if (!core.live(gen)) return id;
    remember(endpoint);
    if (old && old !== endpoint) await relay.delete("/push/subscription", undefined, { endpoint: old }).catch(() => undefined);
    return id;
  }

  async function sync(settings: NotifSettings, gen: number, forced: boolean, fresh?: string): Promise<void> {
    await prime();
    const perm = await permission();
    if (perm !== "granted") {
      if (core.id()) core.lost(perm === "denied" ? BLOCKED : null);
      return;
    }
    await register(settings, gen, forced, fresh);
  }

  return {
    supported: () => inNativeShell() && !!plugin() && !!shellTopic() && nativeProvider() !== null && !off,
    permission: () => cachedPermission,
    prime,
    primed: () => ready,
    async subscribe(settings) {
      const perm = await requestPermission();
      if (perm !== "granted") throw new Error(perm === "denied" ? BLOCKED : "notifications not allowed");
      return await core.queued((gen) => register(settings, gen, true));
    },
    sync: (settings, gen, forced) => sync(settings, gen, forced),
    show: async () => {},
    async unsubscribe() {
      const ep = rememberedEndpoint();
      if (ep) await relay.delete("/push/subscription", undefined, { endpoint: ep });
      remember(null);
    },
    cancel: (reason) => waiter?.error(reason),
    reset() {
      off = false;
      ready = false;
      priming = null;
      cachedPermission = null;
      memo = undefined;
      waiter = null;
      wired = null;
    },
  };
}

export function listenNativeTaps(onHref: (href: string) => void): () => void {
  const p = inNativeShell() ? plugin() : undefined;
  if (!p) return () => {};
  const handles = [
    p.addListener("pushNotificationActionPerformed", (a) => {
      const href = a.notification?.data?.href;
      const path = a.actionId === "tap" && typeof href === "string" ? localPath(href) : null;
      if (path) onHref(path);
    }),
    p.addListener("pushNotificationReceived", () => {}),
  ].map((h) => Promise.resolve(h).catch(() => null));
  return () => { for (const h of handles) void h.then((x) => x?.remove()).catch(() => undefined); };
}
