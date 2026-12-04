"use client";

import { localPath } from "@/components/auth/nextPath";
import { nativePushReady } from "@/lib/androidShell";
import { inNativeShell, leaveTarget, nativePlatform, shellTopic } from "@/lib/nativeShell";
import { relay, RelayError } from "@/lib/relay";
import { pushBody } from "@/lib/pushPrefs";
import type { NotifSettings } from "@/lib/notifSettings";
import type { PushCore, PushKey, PushTransport } from "@/lib/webPush";

type NativeProvider = "apns" | "fcm";
type Permission = "granted" | "denied" | "default";
type Plugin = NonNullable<NonNullable<Window["Capacitor"]>["Plugins"]["PushNotifications"]>;
type Waiter = { token: (value: string) => void; error: (e: Error) => void };

const STORE = "chatterly:push-native-endpoint";
const IDS = "chatterly:push-native-ids";
const LATEST_ID = "chatterly:push-native-latest-id";
const KNOWN_MAX = 5;
const TOKEN_MS = 15_000;
const REFRESH_MS = 60_000;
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

const memo = new Map<string, string[]>();

function readList(key: string): string[] {
  const m = memo.get(key);
  if (m) return m;
  try {
    const raw = localStorage.getItem(key);
    if (raw === null) return [];
    if (raw.startsWith("native:")) return [raw];
    const v: unknown = JSON.parse(raw);
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function writeList(key: string, all: string[]): void {
  const list = all.slice(-KNOWN_MAX);
  memo.set(key, list);
  try {
    if (list.length) localStorage.setItem(key, JSON.stringify(list));
    else localStorage.removeItem(key);
  } catch { }
}

const knownEndpoints = () => readList(STORE);
const setKnown = (all: string[]) => writeList(STORE, all);
const knownIds = () => readList(IDS);
function rememberId(id: string): void {
  writeList(LATEST_ID, [id]);
  writeList(IDS, [...knownIds().filter((x) => x !== id), id]);
}

const relaySaysNotConfigured = (e: unknown) => e instanceof RelayError && e.status === 503
  && typeof (e.body as { detail?: { reason?: unknown } } | null)?.detail?.reason === "string";

export function nativeTransport(core: PushCore): PushTransport {
  let off = false;
  let ready = false;
  let priming: Promise<void> | null = null;
  let cachedPermission: Permission | null = null;
  let putAt = 0;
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

  async function dropKnown(keep: string | null, gen?: number): Promise<void> {
    const ids = [...knownIds()].reverse();
    const latest = readList(LATEST_ID)[0] ?? ids[0];
    if (latest && !readList(LATEST_ID).length) writeList(LATEST_ID, [latest]);
    for (const id of ids) {
      if (gen !== undefined && !core.live(gen)) return;
      if (id === keep) continue;
      const result = await relay.delete<{ deleted: number }>("/push/subscription", undefined, { id }).catch(() => null);
      if (result?.deleted === 1 || (result?.deleted === 0 && id !== latest)) {
        writeList(IDS, knownIds().filter((x) => x !== id));
      }
    }
    for (const endpoint of knownEndpoints()) {
      if (gen !== undefined && !core.live(gen)) return;
      const result = await relay.delete<{ deleted: number }>("/push/subscription", undefined, { endpoint }).catch(() => null);
      if (result?.deleted === 1) setKnown(knownEndpoints().filter((x) => x !== endpoint));
    }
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
      off = false;
      ready = true;
    })().finally(() => { priming = null; });
    await priming;
  }

  async function register(settings: NotifSettings, gen: number, always: boolean, fresh?: string): Promise<string> {
    core.still(gen);
    const t = fresh ?? await token();
    core.still(gen);
    const provider = nativeProvider();
    const topic = shellTopic();
    const tokenValue = wireToken(t);
    const prefs = pushBody(core.wanted() ?? settings);
    const key = JSON.stringify([provider, topic, tokenValue, prefs]);
    const have = always ? null : core.current(key);
    if (have) {
      await dropKnown(have, gen);
      return have;
    }
    const id = await core.put(relay.put<{ id: string }>("/push/native", {
      provider, topic, token: tokenValue, ...prefs,
    }), key, gen);
    rememberId(id);
    if (!core.live(gen)) return id;
    putAt = Date.now();
    const old = knownEndpoints();
    if (old.length) setKnown(old.filter((ep) => ep !== `native:${provider}:${topic}:${tokenValue}`));
    await dropKnown(id, gen);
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
    supported: (retryNative = false) => (retryNative || !off) && inNativeShell() && !!plugin() && !!shellTopic() && nativeProvider() !== null,
    permission: () => cachedPermission,
    prime,
    primed: () => ready,
    async subscribe(settings) {
      const perm = await requestPermission();
      if (perm !== "granted") throw new Error(perm === "denied" ? BLOCKED : "notifications not allowed");
      return await core.queued((gen) => register(settings, gen, true));
    },
    sync: (settings, gen, forced) => sync(settings, gen, forced && Date.now() - putAt >= REFRESH_MS),
    show: async () => {},
    unsubscribe: () => dropKnown(null),
    owed: () => knownIds().length > 0 || knownEndpoints().length > 0,
    cancel: (reason) => waiter?.error(reason),
    reset() {
      off = false;
      ready = false;
      priming = null;
      cachedPermission = null;
      putAt = 0;
      memo.clear();
      waiter = null;
      wired = null;
    },
  };
}

type TapAction = { actionId?: string; notification?: { data?: Record<string, unknown> } };

export function tapPath(a: TapAction, mine: string[]): string | null {
  const data = a.notification?.data;
  const href = data?.href;
  const path = a.actionId === "tap" && typeof href === "string" ? localPath(href) : null;
  if (!path) return null;
  const sid = data?.sid;
  return sid === undefined || (typeof sid === "string" && mine.includes(sid)) ? path : null;
}

export function listenNativeTaps(onHref: (href: string) => void): () => void {
  const p = inNativeShell() ? plugin() : undefined;
  // the plugin retains an unconsumed launch tap, so the next server's page gets it
  if (!p || leaveTarget(window.SHELL_LEAVE_TO, window.location.href, window.SHELL_SERVER_URL)) return () => {};
  const handles = [
    p.addListener("pushNotificationActionPerformed", (a) => {
      const path = tapPath(a, knownIds());
      if (path) onHref(path);
    }),
    p.addListener("pushNotificationReceived", () => {}),
  ].map((h) => Promise.resolve(h).catch(() => null));
  return () => { for (const h of handles) void h.then((x) => x?.remove()).catch(() => undefined); };
}
