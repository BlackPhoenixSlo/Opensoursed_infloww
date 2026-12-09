import type {} from "vitest/jsdom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { openNotification } = vi.hoisted(() => ({ openNotification: vi.fn() }));
vi.mock("@/lib/notificationLink", () => ({ openNotification }));
vi.mock("@/lib/androidShell", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/androidShell")>();
  return { nativePushReady: vi.fn(real.nativePushReady) };
});

import { nativePushReady } from "@/lib/androidShell";

import { DEFAULT_NOTIF_SETTINGS, type NotifSettings } from "@/lib/notifSettings";
import { pushBody } from "@/lib/pushPrefs";
import {
  KEY_CHANGED,
  LEAVE_MS,
  NOT_READY,
  SYNC_DEBOUNCE_MS,
  forgetPush,
  iosTab,
  isPushLive,
  leaveServer,
  listenNotificationClicks,
  listenPushNotices,
  primePush,
  pushId,
  pushPermission,
  pushSupported,
  resetPushForTests,
  subscribePush,
  syncPush,
  testPush,
  unsubscribePush,
  usePushState,
  why,
} from "@/lib/webPush";
import { renderHook } from "@testing-library/react";

const keyBytes = (seed: number) => Uint8Array.from({ length: 65 }, (_, i) => (i * 7 + seed) % 256);
const b64url = (b: Uint8Array) => btoa(String.fromCharCode(...b)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const KEY = keyBytes(1);
const OLD = keyBytes(2);

function fakeSub(k: Uint8Array, endpoint = "https://fcm.googleapis.com/fcm/send/abc") {
  return {
    endpoint,
    options: { applicationServerKey: k.slice().buffer },
    toJSON: () => ({ endpoint, keys: { p256dh: "P256", auth: "AUTH" } }),
    unsubscribe: vi.fn(async () => true),
  };
}

let pm: { subscribe: ReturnType<typeof vi.fn>; getSubscription: ReturnType<typeof vi.fn> };
let reg: { pushManager: typeof pm; showNotification: ReturnType<typeof vi.fn> };
let swListeners: Set<(e: MessageEvent) => void>;
let calls: { method: string; path: string; body: unknown }[];
let routes: Record<string, () => Response>;
const json = (body: unknown, status = 200) => () => new Response(JSON.stringify(body), { status });

const settings: NotifSettings = DEFAULT_NOTIF_SETTINGS;
const off: NotifSettings = { ...DEFAULT_NOTIF_SETTINGS, osPing: false };

beforeEach(() => {
  vi.stubEnv("NODE_ENV", "production");
  resetPushForTests();
  openNotification.mockClear();
  pm = { subscribe: vi.fn(async () => fakeSub(KEY)), getSubscription: vi.fn(async () => null) };
  reg = { pushManager: pm, showNotification: vi.fn(async () => undefined) };
  swListeners = new Set();
  Object.defineProperty(navigator, "serviceWorker", {
    configurable: true,
    value: {
      ready: Promise.resolve(reg),
      addEventListener: (_t: string, fn: (e: MessageEvent) => void) => swListeners.add(fn),
      removeEventListener: (_t: string, fn: (e: MessageEvent) => void) => swListeners.delete(fn),
      startMessages: vi.fn(),
    },
  });
  vi.stubGlobal("PushManager", class {});
  vi.stubGlobal("Notification", { permission: "granted" });
  calls = [];
  routes = {
    "GET /push/key": json({ key: b64url(KEY) }),
    "PUT /push/subscription": json({ id: "sub-1" }),
    "DELETE /push/subscription": json({ ok: true }),
    "POST /push/test": json({ status: 201, reason: "Created" }),
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const path = new URL(url, "http://app.test").pathname;
    calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    return (routes[`${method} ${path}`] ?? json({ detail: "no route" }, 500))();
  }));
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  delete (window as { fasttShell?: unknown }).fasttShell;
});

const putBody = {
  endpoint: "https://fcm.googleapis.com/fcm/send/abc",
  keys: { p256dh: "P256", auth: "AUTH" },
  types: ["purchases", "tip"],
  platforms: { onlyfans: true, fansly: true, fanvue: true, privacy: true },
};

describe("subscribePush (a tap)", () => {
  it("with the key primed, calls pushManager.subscribe at once — inside the gesture — then PUTs", async () => {
    await primePush();
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual(["GET /push/key"]);
    const p = subscribePush(settings);
    expect(pm.subscribe).toHaveBeenCalledTimes(1);
    expect(pm.subscribe.mock.calls[0][0]).toMatchObject({ userVisibleOnly: true });
    expect(new Uint8Array(pm.subscribe.mock.calls[0][0].applicationServerKey)).toEqual(KEY);
    await expect(p).resolves.toBe("sub-1");
    expect(calls.at(-1)).toEqual({ method: "PUT", path: "/push/subscription", body: putBody });
    expect(isPushLive()).toBe(true);
    expect(pushId()).toBe("sub-1");
  });

  it("not primed yet: fails at once (no network, no await in the tap), primes, and the next tap subscribes", async () => {
    const err = await subscribePush(settings).catch((e) => e);
    expect(err.message).toBe(NOT_READY);
    expect(pm.subscribe).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual(["GET /push/key"]));
    await primePush();
    const p = subscribePush(settings);
    expect(pm.subscribe).toHaveBeenCalledTimes(1);
    await expect(p).resolves.toBe("sub-1");
  });

  it("the relay's key changed (the prime saw it): the tap drops the old one and subscribes in the same tick", async () => {
    const old = fakeSub(OLD, "https://fcm.googleapis.com/fcm/send/old");
    pm.getSubscription.mockResolvedValue(old);
    await primePush();
    const p = subscribePush(settings);
    expect(old.unsubscribe).toHaveBeenCalledTimes(1);
    expect(pm.subscribe).toHaveBeenCalledTimes(1);
    await expect(p).resolves.toBe("sub-1");
    expect(calls.at(-1)?.body).toMatchObject({ endpoint: "https://fcm.googleapis.com/fcm/send/abc" });
  });

  it("the relay's key changed and the browser refused the same-tick subscribe: tap again, which subscribes", async () => {
    const old = fakeSub(OLD, "https://fcm.googleapis.com/fcm/send/old");
    pm.getSubscription.mockResolvedValue(old);
    pm.subscribe.mockRejectedValueOnce(new DOMException("key mismatch", "InvalidStateError"));
    await primePush();
    const err = await subscribePush(settings).catch((e) => e);
    expect(err.message).toBe(KEY_CHANGED);
    expect(old.unsubscribe).toHaveBeenCalledTimes(1);
    const p = subscribePush(settings);
    expect(pm.subscribe).toHaveBeenCalledTimes(2);
    await expect(p).resolves.toBe("sub-1");
    expect(old.unsubscribe).toHaveBeenCalledTimes(1);
  });

  it("an unprimed tap after a prime that failed without a relay reason: \"try again\", not the raw error", async () => {
    Object.defineProperty(navigator, "serviceWorker", { configurable: true, value: { ...navigator.serviceWorker, ready: Promise.reject(new Error("boom")) } });
    routes["GET /push/key"] = () => { throw new TypeError("Failed to fetch"); };
    await primePush();
    const err = await subscribePush(settings).catch((e) => e);
    expect(err.message).toBe(NOT_READY);
  });

  it("the old subscription's unsubscribe failed and the subscribe too: the real error, the stale one kept for the next tap", async () => {
    const old = fakeSub(OLD, "https://fcm.googleapis.com/fcm/send/old");
    old.unsubscribe.mockResolvedValue(false);
    pm.getSubscription.mockResolvedValue(old);
    const refused = new DOMException("key mismatch", "InvalidStateError");
    pm.subscribe.mockRejectedValueOnce(refused);
    await primePush();
    expect(await subscribePush(settings).catch((e) => e)).toBe(refused);
    old.unsubscribe.mockResolvedValue(true);
    await expect(subscribePush(settings)).resolves.toBe("sub-1");
    expect(old.unsubscribe).toHaveBeenCalledTimes(2);
  });

  it("logout while the tap's PUT is in flight: its answer does not revive the id (in-page pings stay on)", async () => {
    await primePush();
    let release!: () => void;
    const gate = new Promise<void>((r) => { release = r; });
    const fetchMock = vi.mocked(fetch);
    const real = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url, init) => {
      if (init?.method === "PUT") await gate;
      return real(url as string, init);
    });
    const p = subscribePush(settings);
    await new Promise((r) => setTimeout(r, 10));
    forgetPush();
    release();
    await p;
    expect(isPushLive()).toBe(false);
    expect(pushId()).toBeNull();
  });

  it("the tap's PUT waits behind a DELETE already queued (one at a time, in call order)", async () => {
    pm.getSubscription.mockResolvedValue(fakeSub(KEY));
    await primePush();
    let release!: () => void;
    const gate = new Promise<void>((r) => { release = r; });
    const fetchMock = vi.mocked(fetch);
    const real = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url, init) => {
      if (init?.method === "DELETE") { await gate; return new Response(JSON.stringify({ ok: true })); }
      return real(url as string, init);
    });
    const del = unsubscribePush();
    const sub = subscribePush(settings);
    await new Promise((r) => setTimeout(r, 10));
    expect(calls.filter((c) => c.method === "PUT")).toEqual([]);
    release();
    await del;
    await expect(sub).resolves.toBe("sub-1");
    expect(isPushLive()).toBe(true);
  });

  it("logout while a tap's PUT waits behind a DELETE: the PUT is dropped, never sent, no id, no failure shown", async () => {
    pm.getSubscription.mockResolvedValue(fakeSub(KEY));
    await primePush();
    let release!: () => void;
    const gate = new Promise<void>((r) => { release = r; });
    const fetchMock = vi.mocked(fetch);
    const real = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url, init) => {
      if (init?.method === "DELETE") { await gate; return new Response(JSON.stringify({ ok: true })); }
      return real(url as string, init);
    });
    const del = unsubscribePush();
    const sub = subscribePush(settings);
    const dropped = expect(sub).rejects.toThrow();
    await new Promise((r) => setTimeout(r, 10));
    forgetPush();
    release();
    await del;
    await dropped;
    await settle();
    expect(calls.filter((c) => c.method === "PUT")).toEqual([]);
    expect(pushId()).toBeNull();
    const { result } = renderHook(() => usePushState());
    expect(result.current).toEqual({ id: null, failed: null });
  });

  it("logout while the tap waits on pushManager.subscribe: no PUT afterwards, no id, no failure shown", async () => {
    await primePush();
    let release!: () => void;
    const gate = new Promise<void>((r) => { release = r; });
    pm.subscribe.mockImplementationOnce(async () => { await gate; return fakeSub(KEY); });
    const sub = subscribePush(settings);
    const dropped = expect(sub).rejects.toThrow();
    await settle();
    await forgetPush();
    release();
    await dropped;
    await settle();
    expect(calls.filter((c) => c.method === "PUT")).toEqual([]);
    expect(pushStateNow()).toEqual({ id: null, failed: null });
  });

  it("GET /push/key 503 {reason}: the prime and the tap fail with the relay's reason, and it is the failure shown", async () => {
    routes["GET /push/key"] = json({ reason: "push disabled: no VAPID subject" }, 503);
    await primePush();
    const err = await subscribePush(settings).catch((e) => e);
    expect(why(err)).toBe("push disabled: no VAPID subject");
    const { result } = renderHook(() => usePushState());
    expect(result.current).toEqual({ id: null, failed: "push disabled: no VAPID subject" });
    expect(pm.subscribe).not.toHaveBeenCalled();
  });

  it("GET /push/key 200 {key: null, reason}: Web Push is off, and the relay's reason is the failure shown", async () => {
    routes["GET /push/key"] = json({ key: null, native: { apns: true, fcm: false }, reason: "push is off: set VAPID_SUBJECT" });
    await primePush();
    const err = await subscribePush(settings).catch((e) => e);
    expect(why(err)).toBe("push is off: set VAPID_SUBJECT");
    const { result } = renderHook(() => usePushState());
    expect(result.current).toEqual({ id: null, failed: "push is off: set VAPID_SUBJECT" });
    expect(pm.subscribe).not.toHaveBeenCalled();
  });
});

function pushStateNow() {
  return renderHook(() => usePushState()).result.current;
}

async function settle() {
  for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r));
}

async function sync(s: NotifSettings, opts?: { force?: boolean }) {
  syncPush(s, opts);
  await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
  await settle();
}

describe("syncPush (no gesture)", () => {
  beforeEach(() => { vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] }); });

  it("is debounced: three settings changes in a second are one PUT, with the last", async () => {
    const latest: NotifSettings = { ...settings, toast: { ...settings.toast, favorited: true } };
    syncPush(settings);
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS / 2);
    syncPush(settings);
    await sync(latest);
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(1);
    expect(calls.at(-1)?.body).toMatchObject({ types: ["purchases", "tip", "favorited"] });

    await sync(latest);
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(1);
    await sync(latest, { force: true });
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(2);
  });

  it("a revoked session (PUT 401/404) is not live, so the page pings itself again", async () => {
    await sync(settings);
    expect(isPushLive()).toBe(true);
    routes["PUT /push/subscription"] = json({ detail: "not signed in" }, 401);
    await sync(settings, { force: true });
    expect(isPushLive()).toBe(false);
  });

  it("logout: no longer live at once, no network, and a pending sync is dropped", async () => {
    await sync(settings);
    expect(isPushLive()).toBe(true);
    const before = calls.length;
    syncPush(settings, { force: true });
    forgetPush();
    expect(isPushLive()).toBe(false);
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    expect(calls.length).toBe(before);
  });

  it("logout while a background sync waits on subscribe past the drain cap: no PUT once it answers", async () => {
    await primePush();
    let release!: () => void;
    const gate = new Promise<void>((r) => { release = r; });
    pm.subscribe.mockImplementationOnce(async () => { await gate; return fakeSub(KEY); });
    syncPush(settings, { force: true });
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    expect(pm.subscribe).toHaveBeenCalled();
    const drained = forgetPush();
    await vi.advanceTimersByTimeAsync(3000);
    await drained;
    release();
    await settle();
    expect(calls.filter((c) => c.method === "PUT")).toEqual([]);
    expect(pushStateNow()).toEqual({ id: null, failed: null });
  });

  it("an old-key subscription is NOT unsubscribed without a gesture: not live, the hint shows", async () => {
    const old = fakeSub(OLD);
    pm.getSubscription.mockResolvedValue(old);
    await sync(settings);
    expect(old.unsubscribe).not.toHaveBeenCalled();
    expect(pm.subscribe).not.toHaveBeenCalled();
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
    expect(isPushLive()).toBe(false);
    const { result } = renderHook(() => usePushState());
    expect(result.current.failed).toMatch(/key changed/);
  });

  it("OS ping off: DELETEs the relay's row once; the browser's subscription stays", async () => {
    const sub = fakeSub(KEY);
    pm.getSubscription.mockResolvedValue(sub);
    await sync(settings);
    expect(isPushLive()).toBe(true);

    for (let i = 0; i < 2; i++) await sync(off);
    expect(calls.filter((c) => c.method === "DELETE")).toEqual([
      { method: "DELETE", path: "/push/subscription", body: { endpoint: sub.endpoint } },
    ]);
    expect(sub.unsubscribe).not.toHaveBeenCalled();
    expect(isPushLive()).toBe(false);
  });

  it("permission not granted: nothing is subscribed or sent", async () => {
    vi.stubGlobal("Notification", { permission: "default" });
    await sync(settings);
    expect(pm.subscribe).not.toHaveBeenCalled();
    expect(calls).toEqual([]);
  });
});

describe("testPush", () => {
  it("asks the relay to push this subscription in N s; refused while not live", async () => {
    await expect(testPush(8)).rejects.toThrow(/push is off/);
    await primePush();
    await subscribePush(settings);
    await expect(testPush(8)).resolves.toEqual({ status: 201, reason: "Created" });
    expect(calls.at(-1)).toEqual({ method: "POST", path: "/push/test", body: { id: "sub-1", delay_s: 8 } });
  });
});

describe("never in the desktop app", () => {
  it("the shell notifies natively: unsupported, and nothing reaches the relay", async () => {
    (window as { fasttShell?: unknown }).fasttShell = { notify: vi.fn() };
    expect(pushSupported()).toBe(false);
    syncPush(settings);
    await unsubscribePush();
    await primePush();
    await expect(subscribePush(settings)).rejects.toThrow(/not supported/);
    expect(calls).toEqual([]);
    expect(pm.subscribe).not.toHaveBeenCalled();
  });
});

describe("the service worker's messages", () => {
  const port = () => ({ postMessage: vi.fn() });
  const send = (data: unknown, ports: unknown[] = []) =>
    swListeners.forEach((fn) => fn(new MessageEvent("message", { data, ports: ports as MessagePort[] })));

  it("listenNotificationClicks: a click opens its link; an off-site one and anything else are ignored", () => {
    const off = listenNotificationClicks();
    send({ type: "open-notification", href: "/messages-pro/a/5?fanTab=Jim" });
    send({ type: "open-notification", href: "https://evil.example/" });
    send({ type: "push-notice", payload: { tag: "a:m1" } });
    send("junk");
    expect(openNotification.mock.calls).toEqual([["/messages-pro/a/5?fanTab=Jim"]]);
    off();
    expect(swListeners.size).toBe(0);
  });

  it.each([
    ["taken: acked", () => true, true],
    ["not taken (out of scope): nacked, the worker shows it", () => false, false],
    ["onNotice throws: nacked", () => { throw new Error("boom"); }, false],
  ])("listenPushNotices: %s", (_l, impl, answer) => {
    const onNotice = vi.fn(impl);
    const off = listenPushNotices(onNotice);
    const p = port();
    try { send({ type: "push-notice", payload: { tag: "a:m1" } }, [p]); } catch { }
    send({ type: "open-notification", href: "/x" });
    expect(onNotice.mock.calls).toEqual([[{ tag: "a:m1" }]]);
    expect(p.postMessage.mock.calls).toEqual([[answer]]);
    expect(openNotification).not.toHaveBeenCalled();
    off();
  });
});

const TOPIC = "com.inflowwww.app";
const SHELL_UA =
  `Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 InflowwwwApp/${TOPIC}`;
const TOKEN = "A1B2C3D4E5F60718293A4B5C6D7E8F90A1B2C3D4E5F60718293A4B5C6D7E8F90";
const TOKEN_LC = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90";
const NEW_TOKEN = "ffeeddccbbaa99887766554433221100ffeeddccbbaa99887766554433221100";
const nativeBody = (token: string) => ({
  provider: "apns", topic: TOPIC, token, types: ["purchases", "tip"], platforms: { onlyfans: true, fansly: true, fanvue: true, privacy: true },
});
type Perm = "granted" | "denied" | "prompt";
type Cb = (d: never) => void;

function fakePushPlugin() {
  const listeners: Record<string, Set<Cb>> = {};
  const fp = {
    permission: "granted" as Perm,
    requestResult: "granted" as Perm,
    token: TOKEN,
    hold: false,
    listening: (event: string) => listeners[event]?.size ?? 0,
    emit: (event: string, data: unknown) => { for (const cb of [...(listeners[event] ?? [])]) cb(data as never); },
    api: {
      checkPermissions: vi.fn(async () => ({ receive: fp.permission })),
      requestPermissions: vi.fn(async () => {
        if (fp.permission === "prompt") fp.permission = fp.requestResult;
        return { receive: fp.permission };
      }),
      register: vi.fn(async () => { if (!fp.hold) fp.emit("registration", { value: fp.token }); }),
      addListener: vi.fn(async (event: string, cb: Cb) => {
        await Promise.resolve();
        (listeners[event] ??= new Set()).add(cb);
        return { remove: async () => { listeners[event].delete(cb); } };
      }),
    },
  };
  return fp;
}

let fp: ReturnType<typeof fakePushPlugin>;

function stubShell({ platform = "ios", ua = SHELL_UA }: { platform?: string; ua?: string } = {}) {
  fp = fakePushPlugin();
  window.Capacitor = {
    isNativePlatform: () => true,
    getPlatform: () => platform,
    Plugins: { PushNotifications: fp.api as unknown as NonNullable<Window["Capacitor"]>["Plugins"]["PushNotifications"] },
  };
  vi.spyOn(navigator, "userAgent", "get").mockReturnValue(ua);
  vi.stubGlobal("Notification", undefined);
  delete (navigator as { serviceWorker?: unknown }).serviceWorker;
  routes["GET /push/key"] = json({ key: null, native: { apns: true, fcm: true }, reason: "push is off: set VAPID_SUBJECT" });
  routes["PUT /push/native"] = () => json({
    id: (calls.at(-1)?.body as { token: string }).token === NEW_TOKEN ? "nat-2" : "nat-1",
  })();
  routes["DELETE /push/subscription"] = json({ deleted: 1 });
}

const puts = () => calls.filter((c) => c.method === "PUT");
const TAP = "pushNotificationActionPerformed";
const tap = (href: string | null) => ({ actionId: "tap", notification: { data: { href } } });

describe("in the Native shell", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    stubShell();
  });
  afterEach(() => {
    delete window.Capacitor;
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it("a granted sync PUTs /push/native with provider, topic, the lower-cased token and the push body", async () => {
    expect(pushSupported()).toBe(true);
    await sync(settings);
    expect(puts()).toEqual([{ method: "PUT", path: "/push/native", body: nativeBody(TOKEN_LC) }]);
    expect(pushId()).toBe("nat-1");
    expect(fp.api.addListener.mock.invocationCallOrder[0]).toBeLessThan(fp.api.register.mock.invocationCallOrder[0]);
  });

  it("a second sync with the same token and settings PUTs nothing; a forced (visible) one re-PUTs after a minute", async () => {
    const now = vi.spyOn(Date, "now").mockReturnValue(1_000_000);
    await sync(settings);
    await sync(settings);
    expect(fp.api.register).toHaveBeenCalledTimes(2);
    expect(puts()).toHaveLength(1);
    now.mockReturnValue(1_000_000 + 60_000);
    await sync(settings, { force: true });
    expect(fp.api.register).toHaveBeenCalledTimes(3);
    expect(puts()).toHaveLength(2);
  });

  it("the standing watcher: a changed token arriving unasked PUTs that token, without asking the phone again", async () => {
    await sync(settings);
    fp.hold = true;
    fp.emit("registration", { value: NEW_TOKEN });
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    expect(calls.filter((c) => c.method !== "GET")).toEqual([
      { method: "PUT", path: "/push/native", body: nativeBody(TOKEN_LC) },
      { method: "PUT", path: "/push/native", body: nativeBody(NEW_TOKEN) },
      { method: "DELETE", path: "/push/subscription", body: { id: "nat-1" } },
    ]);
    expect(fp.api.register).toHaveBeenCalledTimes(1);
  });

  it("a token from the watcher with OS ping off PUTs nothing", async () => {
    await sync(settings);
    await sync(off);
    fp.emit("registration", { value: NEW_TOKEN });
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    expect(puts()).toHaveLength(1);
  });

  it.each([
    ["localStorage throwing", () => {
      for (const m of ["getItem", "setItem", "removeItem"] as const) {
        vi.spyOn(Storage.prototype, m).mockImplementation(() => { throw new DOMException("denied", "SecurityError"); });
      }
    }, 1],
    ["PUT /push/native 400", () => { routes["PUT /push/native"] = json({ detail: { reason: "bad device token" } }, 400); }, 2],
  ])("%s: the app's own register() does not wake the watcher into a sync loop", async (_l, arrange, wantPuts) => {
    arrange();
    await sync(settings);
    await sync(settings, { force: true });
    for (let i = 0; i < 5; i++) await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    expect(fp.api.register).toHaveBeenCalledTimes(2);
    expect(puts()).toHaveLength(wantPuts);
  });

  it("a rotated token: PUTs the new endpoint, then DELETEs the old one", async () => {
    await sync(settings);
    fp.token = NEW_TOKEN;
    await sync(settings);
    expect(calls.filter((c) => c.method !== "GET")).toEqual([
      { method: "PUT", path: "/push/native", body: nativeBody(TOKEN_LC) },
      { method: "PUT", path: "/push/native", body: nativeBody(NEW_TOKEN) },
      { method: "DELETE", path: "/push/subscription", body: { id: "nat-1" } },
    ]);
  });

  it("the phone answers register() with the old token, then the new one, in one batch: the new one is PUT", async () => {
    await sync(settings);
    fp.api.register.mockImplementationOnce(async () => {
      fp.emit("registration", { value: TOKEN });
      fp.emit("registration", { value: NEW_TOKEN });
    });
    await sync(settings);
    expect(calls.filter((c) => c.method !== "GET")).toEqual([
      { method: "PUT", path: "/push/native", body: nativeBody(TOKEN_LC) },
      { method: "PUT", path: "/push/native", body: nativeBody(NEW_TOKEN) },
      { method: "DELETE", path: "/push/subscription", body: { id: "nat-1" } },
    ]);
  });

  it("register() rejects after the token arrived: no PUT, the sync fails with its error", async () => {
    fp.api.register.mockImplementationOnce(() => {
      fp.emit("registration", { value: TOKEN });
      return new Promise<void>((_, reject) => setImmediate(() => reject(new Error("bridge said no"))));
    });
    await sync(settings);
    expect(puts()).toEqual([]);
    expect(pushStateNow()).toEqual({ id: null, failed: "bridge said no" });
  });

  it("a rotated token after turning off: no PUT, push stays off", async () => {
    await sync(settings);
    await unsubscribePush();
    fp.emit("registration", { value: NEW_TOKEN });
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    expect(puts()).toHaveLength(1);
    expect(isPushLive()).toBe(false);
  });

  it("a rotated token whose PUT fails: the old endpoint is not DELETEd and stays remembered", async () => {
    await sync(settings);
    fp.token = NEW_TOKEN;
    routes["PUT /push/native"] = json({ detail: { reason: "bad device token" } }, 400);
    await sync(settings);
    expect(calls.filter((c) => c.method === "DELETE")).toEqual([]);
    await unsubscribePush();
    expect(calls.filter((c) => c.method === "DELETE")).toEqual([
      { method: "DELETE", path: "/push/subscription", body: { id: "nat-1" } },
    ]);
  });

  it("GET /push/key 503: unsupported after the prime, no PUT", async () => {
    routes["GET /push/key"] = json({ detail: { reason: "push is off on this relay" } }, 503);
    await primePush();
    expect(pushSupported()).toBe(false);
    await sync(settings);
    expect(puts()).toEqual([]);
    expect(fp.api.register).not.toHaveBeenCalled();
  });

  it("native.apns false: unsupported after the prime, no PUT", async () => {
    routes["GET /push/key"] = json({ key: b64url(KEY), native: { apns: false, fcm: true } });
    expect(pushSupported()).toBe(true);
    await primePush();
    expect(pushSupported()).toBe(false);
    await sync(settings);
    expect(puts()).toEqual([]);
    expect(fp.api.register).not.toHaveBeenCalled();
  });

  it.each([
    ["no Shell marker", "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148"],
    ["a malformed Shell marker", "Mozilla/5.0 (iPhone) Mobile/15E148 InflowwwwApp/com.bad_id!"],
  ])("%s: unsupported, nothing reaches the relay", async (_l, ua) => {
    stubShell({ ua });
    expect(pushSupported()).toBe(false);
    await primePush();
    await sync(settings);
    await expect(subscribePush(settings)).rejects.toThrow(/not supported/);
    expect(calls).toEqual([]);
  });

  it("permission prompt: a background sync neither prompts nor PUTs", async () => {
    fp.permission = "prompt";
    await sync(settings);
    expect(fp.api.requestPermissions).not.toHaveBeenCalled();
    expect(fp.api.register).not.toHaveBeenCalled();
    expect(puts()).toEqual([]);
  });

  it("permission denied: a background sync stops silently", async () => {
    fp.permission = "denied";
    await sync(settings);
    expect(fp.api.register).not.toHaveBeenCalled();
    expect(puts()).toEqual([]);
  });

  it("subscribePush (a tap) shows the prompt, then PUTs", async () => {
    fp.permission = "prompt";
    await primePush();
    await expect(subscribePush(settings)).resolves.toBe("nat-1");
    expect(fp.api.requestPermissions).toHaveBeenCalledTimes(1);
    expect(puts()).toEqual([{ method: "PUT", path: "/push/native", body: nativeBody(TOKEN_LC) }]);
    expect(isPushLive()).toBe(true);
  });

  it("subscribePush before the prime: NOT_READY, no prompt, and it primes", async () => {
    const err = await subscribePush(settings).catch((e) => e);
    expect(err.message).toBe(NOT_READY);
    expect(fp.api.requestPermissions).not.toHaveBeenCalled();
    await settle();
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual(["GET /push/key"]);
  });

  it("the phone never answers register(): the sync fails after 15 s", async () => {
    fp.hold = true;
    syncPush(settings);
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    expect(pushStateNow().failed).toBeNull();
    await vi.advanceTimersByTimeAsync(15_000);
    await settle();
    expect(pushStateNow().failed).toMatch(/push token/);
    expect(puts()).toEqual([]);
    expect(fp.listening("registration")).toBe(1);
  });

  it("a token arrives but register() never answers: fails after 15 s and turning off still DELETEs", async () => {
    await sync(settings);
    fp.api.register.mockImplementationOnce(() => {
      fp.emit("registration", { value: NEW_TOKEN });
      return new Promise<void>(() => undefined);
    });
    syncPush(settings);
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS + 15_000);
    await settle();
    expect(pushStateNow().failed).toMatch(/push token/);
    expect(fp.listening("registration")).toBe(1);
    await unsubscribePush();
    expect(calls.filter((c) => c.method === "DELETE")).toEqual([
      { method: "DELETE", path: "/push/subscription", body: { id: "nat-1" } },
    ]);
  });

  it("a registrationError fails the sync with its message", async () => {
    fp.api.register.mockImplementationOnce(async () => { fp.emit("registrationError", { error: "no aps-environment" }); });
    await sync(settings);
    expect(pushStateNow().failed).toBe("no aps-environment");
  });

  it("alerts switched off while the tap's permission prompt is open: granting it later PUTs nothing", async () => {
    fp.permission = "prompt";
    await primePush();
    let answer!: () => void;
    const gate = new Promise<void>((r) => { answer = r; });
    fp.api.requestPermissions.mockImplementationOnce(async () => { await gate; fp.permission = "granted"; return { receive: "granted" }; });
    const tap = subscribePush(settings).catch((e) => e);
    await settle();
    await unsubscribePush();
    answer();
    await tap;
    await settle();
    expect(calls.filter((c) => c.path === "/push/native")).toEqual([]);
    expect(isPushLive()).toBe(false);
  });

  it("prefs changed while the tap's permission prompt is open: the late PUT carries the newer prefs", async () => {
    fp.permission = "prompt";
    await primePush();
    let answer!: () => void;
    const gate = new Promise<void>((r) => { answer = r; });
    fp.api.requestPermissions.mockImplementationOnce(async () => { await gate; fp.permission = "granted"; return { receive: "granted" }; });
    const tap = subscribePush(settings).catch((e) => e);
    await settle();
    const newer: NotifSettings = { ...settings, platforms: { onlyfans: true, fansly: false, fanvue: true, privacy: true } };
    syncPush(newer);
    answer();
    await tap;
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    const bodies = puts().map((c) => c.body as { platforms: unknown });
    expect(bodies.length).toBeGreaterThan(0);
    expect(bodies.every((b) => JSON.stringify(b.platforms) === JSON.stringify(newer.platforms))).toBe(true);
  });

  it("one registration listener fails to attach: the other is removed, the retry leaves one of each", async () => {
    const real = fp.api.addListener.getMockImplementation()!;
    fp.api.addListener.mockImplementationOnce(real).mockImplementationOnce(async () => { throw new Error("bridge busy"); });
    await sync(settings);
    expect(pushStateNow().failed).toMatch(/bridge busy/);
    expect(fp.listening("registration")).toBe(0);
    await sync(settings, { force: true });
    expect(fp.listening("registration")).toBe(1);
    expect(fp.listening("registrationError")).toBe(1);
  });

  it.each([
    ["a gateway 503 (non-JSON body)", () => () => new Response("Service Unavailable", { status: 503 })],
    ["a network error", () => () => { throw new TypeError("Failed to fetch"); }],
  ])("GET /push/key fails with %s: still supported, the failure shown, the next sync retries and PUTs", async (_l, failing) => {
    const ok = routes["GET /push/key"];
    routes["GET /push/key"] = failing();
    await primePush();
    expect(pushSupported()).toBe(true);
    expect(pushStateNow().failed).not.toBeNull();
    routes["GET /push/key"] = ok;
    await sync(settings);
    expect(puts()).toEqual([{ method: "PUT", path: "/push/native", body: nativeBody(TOKEN_LC) }]);
    expect(isPushLive()).toBe(true);
  });

  it("permission revoked in the OS after registering: the next sync drops the id and says blocked", async () => {
    await sync(settings);
    expect(isPushLive()).toBe(true);
    fp.permission = "denied";
    await sync(settings);
    expect(pushStateNow()).toEqual({ id: null, failed: "notifications are blocked for this app" });
  });

  it("one registration listener pair for the page, however many syncs", async () => {
    for (let i = 0; i < 5; i++) await sync(settings, { force: true });
    expect(fp.api.register).toHaveBeenCalledTimes(5);
    expect(fp.api.addListener.mock.calls.filter(([e]) => e === "registration")).toHaveLength(1);
    expect(fp.listening("registration")).toBe(1);
  });

  it("a foreground push is consumed by a listener while mounted, removed on cleanup", async () => {
    const off = listenNotificationClicks();
    await settle();
    expect(fp.listening("pushNotificationReceived")).toBe(1);
    off();
    await settle();
    expect(fp.listening("pushNotificationReceived")).toBe(0);
  });

  it("a forced foreground sync re-PUTs the same token at most once a minute (the relay's row may be gone)", async () => {
    const now = vi.spyOn(Date, "now").mockReturnValue(1_000_000);
    await sync(settings);
    await sync(settings, { force: true });
    expect(puts()).toHaveLength(1);
    now.mockReturnValue(1_000_000 + 60_000);
    await sync(settings);
    expect(puts()).toHaveLength(1);
    await sync(settings, { force: true });
    expect(puts()).toEqual([
      { method: "PUT", path: "/push/native", body: nativeBody(TOKEN_LC) },
      { method: "PUT", path: "/push/native", body: nativeBody(TOKEN_LC) },
    ]);
    await sync(settings, { force: true });
    expect(puts()).toHaveLength(2);
  });

  it("a rotated token whose old-endpoint DELETE fails: the old endpoint stays owed and is DELETEd on turning off", async () => {
    await sync(settings);
    fp.token = NEW_TOKEN;
    routes["DELETE /push/subscription"] = json({ detail: "busy" }, 500);
    await sync(settings);
    routes["DELETE /push/subscription"] = json({ deleted: 1 });
    calls = [];
    await unsubscribePush();
    expect(calls.filter((c) => c.method === "DELETE").map((c) => (c.body as { id: string }).id)).toEqual([
      "nat-2", "nat-1",
    ]);
    calls = [];
    await unsubscribePush();
    expect(calls).toEqual([]);
  });

  it("a rotated token whose old-endpoint DELETE fails: the next sync DELETEs it again", async () => {
    await sync(settings);
    fp.token = NEW_TOKEN;
    routes["DELETE /push/subscription"] = json({ detail: "busy" }, 500);
    await sync(settings);
    routes["DELETE /push/subscription"] = json({ deleted: 1 });
    calls = [];
    await sync(settings);
    expect(calls.filter((c) => c.method !== "GET")).toEqual([
      { method: "DELETE", path: "/push/subscription", body: { id: "nat-1" } },
    ]);
  });

  it("drops a pruned older id even after the latest id was removed", async () => {
    await sync(settings);
    fp.token = NEW_TOKEN;
    routes["DELETE /push/subscription"] = json({ detail: "busy" }, 500);
    await sync(settings);
    routes["DELETE /push/subscription"] = () =>
      (calls.at(-1)?.body as { id: string }).id === "nat-2" ? json({ deleted: 1 })() : json({ detail: "busy" }, 500)();
    await unsubscribePush();

    routes["DELETE /push/subscription"] = json({ deleted: 0 });
    calls = [];
    await unsubscribePush();
    expect(calls).toEqual([{ method: "DELETE", path: "/push/subscription", body: { id: "nat-1" } }]);
    calls = [];
    await unsubscribePush();
    expect(calls).toEqual([]);
  });

  it("retries an id when the relay deletes zero rows", async () => {
    await sync(settings);
    routes["DELETE /push/subscription"] = json({ deleted: 0 });
    await unsubscribePush();
    calls = [];
    routes["DELETE /push/subscription"] = json({ deleted: 1 });
    await unsubscribePush();
    expect(calls).toEqual([
      { method: "DELETE", path: "/push/subscription", body: { id: "nat-1" } },
    ]);
  });

  it("turning off after a cold start (remembered endpoint only, no fresh token): DELETEs it", async () => {
    await sync(settings);
    resetPushForTests();
    stubShell();
    calls = [];
    await unsubscribePush();
    expect(calls).toEqual([
      { method: "DELETE", path: "/push/subscription", body: { id: "nat-1" } },
    ]);
    expect(fp.api.register).not.toHaveBeenCalled();
  });

  it("turning off with an endpoint stored as one plain string (older builds): DELETEs it", async () => {
    localStorage.setItem("chatterly:push-native-endpoint", `native:apns:${TOPIC}:${TOKEN_LC}`);
    await unsubscribePush();
    expect(calls).toEqual([
      { method: "DELETE", path: "/push/subscription", body: { endpoint: `native:apns:${TOPIC}:${TOKEN_LC}` } },
    ]);
  });

  it("OS ping off in a sync: DELETEs the remembered endpoint once", async () => {
    await sync(settings);
    for (let i = 0; i < 2; i++) await sync(off);
    expect(calls.filter((c) => c.method === "DELETE")).toEqual([
      { method: "DELETE", path: "/push/subscription", body: { id: "nat-1" } },
    ]);
    expect(isPushLive()).toBe(false);
  });

  it("localStorage throwing: the sync still PUTs and nothing throws", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new DOMException("denied", "SecurityError"); });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("denied", "SecurityError"); });
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => { throw new DOMException("denied", "SecurityError"); });
    await sync(settings);
    expect(puts()).toHaveLength(1);
    await expect(unsubscribePush()).resolves.toBeUndefined();
    expect(pushStateNow().failed).toBeNull();
    expect(calls.filter((c) => c.method === "DELETE")).toEqual([
      { method: "DELETE", path: "/push/subscription", body: { id: "nat-1" } },
    ]);
  });

  it("setItem throwing while getItem works: turning off DELETEs the endpoint this page registered", async () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("full", "QuotaExceededError"); });
    await sync(settings);
    await unsubscribePush();
    expect(calls.filter((c) => c.method === "DELETE")).toEqual([
      { method: "DELETE", path: "/push/subscription", body: { id: "nat-1" } },
    ]);
  });

  it("pushPermission reads the native permission (prompt → default) where Notification does not exist", async () => {
    fp.permission = "prompt";
    await primePush();
    expect(pushPermission()).toBe("default");
    fp.permission = "denied";
    await sync(settings);
    expect(pushPermission()).toBe("denied");
  });

  it("iosTab() is false in the shell", () => {
    expect(iosTab()).toBe(false);
  });

  it("a tap on a local href opens it; off-site, protocol-relative, null, missing and non-tap actions open nothing", async () => {
    const off = listenNotificationClicks();
    await settle();
    expect(fp.listening(TAP)).toBe(1);
    fp.emit(TAP, tap("/x"));
    fp.emit(TAP, tap("//evil"));
    fp.emit(TAP, tap("/\\evil"));
    fp.emit(TAP, tap("https://x.example/a"));
    fp.emit(TAP, tap("/a\nb"));
    fp.emit(TAP, tap(null));
    fp.emit(TAP, { actionId: "tap", notification: {} });
    fp.emit(TAP, { actionId: "tap", notification: { data: {} } });
    fp.emit(TAP, { ...tap("/y"), actionId: "dismiss" });
    expect(openNotification.mock.calls).toEqual([["/x"]]);
    off();
    await settle();
    expect(fp.listening(TAP)).toBe(0);
  });

  it("a tap carrying a sid opens only when that sid is this server's registration", async () => {
    await sync(settings);
    const off = listenNotificationClicks();
    await settle();
    const withSid = (href: string, sid: unknown) => ({ actionId: "tap", notification: { data: { href, sid } } });
    fp.emit(TAP, withSid("/mine", "nat-1"));
    fp.emit(TAP, withSid("/other-server", "nat-9"));
    fp.emit(TAP, withSid("/bad-sid", 1));
    expect(openNotification.mock.calls).toEqual([["/mine"]]);
    off();
  });

  it("while leaving for another Server no tap listener attaches, so the launch tap waits for the next server", async () => {
    window.SHELL_LEAVE_TO = "https://other.example/";
    try {
      const off = listenNotificationClicks();
      await settle();
      expect(fp.listening(TAP)).toBe(0);
      off();
      window.SHELL_LEAVE_TO = window.location.href;
      listenNotificationClicks()();
      expect(fp.api.addListener).toHaveBeenCalledWith(TAP, expect.any(Function));
    } finally {
      delete window.SHELL_LEAVE_TO;
    }
  });

  it("keeps the launch tap pending while leaving a subdomain for its parent", () => {
    const original = window.location.href;
    const loaded = "https://app.target.example/";
    jsdom.reconfigure({ url: loaded });
    window.SHELL_SERVER_URL = loaded;
    window.SHELL_LEAVE_TO = "https://target.example/";
    try {
      listenNotificationClicks()();
      expect(fp.api.addListener).not.toHaveBeenCalledWith(TAP, expect.any(Function));
    } finally {
      jsdom.reconfigure({ url: original });
      delete window.SHELL_SERVER_URL;
      delete window.SHELL_LEAVE_TO;
    }
  });

  it("cleanup before the plugin hands back its listener handle still removes the listener", async () => {
    listenNotificationClicks()();
    expect(fp.api.addListener).toHaveBeenCalledWith(TAP, expect.any(Function));
    await settle();
    expect(fp.listening(TAP)).toBe(0);
    fp.emit(TAP, tap("/x"));
    expect(openNotification).not.toHaveBeenCalled();
  });

  it("the plugin refusing the tap listener is swallowed while mounted and on cleanup", async () => {
    const unhandled = vi.fn();
    process.on("unhandledRejection", unhandled);
    const real = fp.api.addListener;
    (fp.api as { addListener: unknown }).addListener = async () => { throw new Error("no plugin"); };
    const off = listenNotificationClicks();
    (fp.api as { addListener: unknown }).addListener = real;
    await settle();
    off();
    await settle();
    process.off("unhandledRejection", unhandled);
    expect(unhandled).not.toHaveBeenCalled();
  });
});

describe("in the Native shell, leaving for another Server", () => {
  const TO = "https://other.example/";
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    stubShell();
  });
  afterEach(() => {
    delete window.Capacitor;
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it("DELETEs this server's registration, then goes, and a later sync PUTs nothing", async () => {
    await sync(settings);
    const go = vi.fn();
    await leaveServer(TO, go);
    expect(calls.filter((c) => c.method === "DELETE")).toEqual([
      { method: "DELETE", path: "/push/subscription", body: { id: "nat-1" } },
    ]);
    expect(go.mock.calls).toEqual([[TO]]);
    const n = calls.length;
    await sync(settings, { force: true });
    expect(calls.length).toBe(n);
  });

  it("DELETEs the id of a registration that finishes while leave drains", async () => {
    let finish!: () => void;
    const fetch = globalThis.fetch;
    vi.stubGlobal("fetch", async (input: string, init?: RequestInit) => {
      if (init?.method === "PUT") await new Promise<void>((resolve) => { finish = resolve; });
      return fetch(input, init);
    });
    syncPush(settings);
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    expect(finish).toBeTypeOf("function");
    const go = vi.fn();
    const leaving = leaveServer(TO, go);
    finish();
    await leaving;
    expect(calls.at(-1)).toEqual({ method: "DELETE", path: "/push/subscription", body: { id: "nat-1" } });
    expect(go).toHaveBeenCalledWith(TO);
  });

  it("nothing registered here: goes at once with no request", async () => {
    const go = vi.fn();
    await leaveServer(TO, go);
    expect(calls.filter((c) => c.method !== "GET")).toEqual([]);
    expect(go.mock.calls).toEqual([[TO]]);
  });

  it("the DELETE failing: goes anyway", async () => {
    await sync(settings);
    routes["DELETE /push/subscription"] = json({ detail: "boom" }, 500);
    const go = vi.fn();
    await leaveServer(TO, go);
    expect(go.mock.calls).toEqual([[TO]]);
  });

  it("the DELETE hanging: goes at the cap", async () => {
    await sync(settings);
    const real = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (url, init) =>
      init?.method === "DELETE" ? new Promise<Response>(() => undefined) : real(url as string, init));
    const go = vi.fn();
    void leaveServer(TO, go);
    await vi.advanceTimersByTimeAsync(LEAVE_MS - 100);
    expect(go).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(100);
    expect(go.mock.calls).toEqual([[TO]]);
  });
});

describe("in the Native shell, signing out", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    stubShell();
  });
  afterEach(() => {
    delete window.Capacitor;
    vi.restoreAllMocks();
    localStorage.clear();
  });

  function holdPuts() {
    let release!: () => void;
    const gate = new Promise<void>((r) => { release = r; });
    const fetchMock = vi.mocked(fetch);
    const real = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url, init) => {
      if (init?.method === "PUT") await gate;
      return real(url as string, init);
    });
    return () => release();
  }

  it("while forgetPush drains, a syncPush or subscribePush issues no request and no prompt", async () => {
    await primePush();
    const release = holdPuts();
    void subscribePush(settings).catch(() => undefined);
    await settle();
    const before = calls.length;
    const drained = forgetPush();
    syncPush(settings, { force: true });
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await expect(subscribePush(settings)).rejects.toThrow();
    await unsubscribePush();
    await settle();
    expect(calls.length).toBe(before);
    expect(fp.api.requestPermissions).toHaveBeenCalledTimes(1);
    release();
    await drained;
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    expect(puts()).toHaveLength(1);
    expect(fp.api.register).toHaveBeenCalledTimes(1);
    expect(pushId()).toBeNull();
  });

  it("forgetPush waits for the PUT in flight, then resolves", async () => {
    await primePush();
    const release = holdPuts();
    void subscribePush(settings).catch(() => undefined);
    await settle();
    let done = false;
    const drained = forgetPush().then(() => { done = true; });
    await vi.advanceTimersByTimeAsync(1_000);
    expect(done).toBe(false);
    release();
    await drained;
    expect(done).toBe(true);
  });

  it("a PUT that outlasts the cap: forgetPush resolves at 3 s anyway", async () => {
    await primePush();
    holdPuts();
    void subscribePush(settings).catch(() => undefined);
    await settle();
    let done = false;
    void forgetPush().then(() => { done = true; });
    await vi.advanceTimersByTimeAsync(2_900);
    expect(done).toBe(false);
    await vi.advanceTimersByTimeAsync(100);
    expect(done).toBe(true);
  });

  it("logout while the phone's token is pending: the wait is cancelled, a late token PUTs nothing", async () => {
    fp.hold = true;
    syncPush(settings);
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    expect(fp.api.register).toHaveBeenCalledTimes(1);
    let done = false;
    const drained = forgetPush().then(() => { done = true; });
    await settle();
    expect(done).toBe(true);
    await drained;
    fp.emit("registration", { value: TOKEN });
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    expect(puts()).toEqual([]);
    expect(pushStateNow()).toEqual({ id: null, failed: null });
  });

  it("logout while the tap waits on the permission prompt: no register(), no PUT once it is answered", async () => {
    fp.permission = "prompt";
    await primePush();
    let answer!: () => void;
    const gate = new Promise<void>((r) => { answer = r; });
    fp.api.requestPermissions.mockImplementationOnce(async () => { await gate; fp.permission = "granted"; return { receive: "granted" }; });
    const tap = subscribePush(settings);
    const dropped = expect(tap).rejects.toThrow();
    await settle();
    await forgetPush();
    answer();
    await dropped;
    await settle();
    expect(fp.api.register).not.toHaveBeenCalled();
    expect(puts()).toEqual([]);
    expect(pushStateNow()).toEqual({ id: null, failed: null });
  });

  it("logout while the sync checks the permission: register() is never called and forgetPush is not held", async () => {
    await primePush();
    fp.hold = true;
    let release!: () => void;
    const gate = new Promise<void>((r) => { release = r; });
    fp.api.checkPermissions.mockImplementationOnce(async () => { await gate; return { receive: "granted" }; });
    syncPush(settings);
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    let done = false;
    void forgetPush().then(() => { done = true; });
    release();
    await settle();
    expect(done).toBe(true);
    expect(fp.api.register).not.toHaveBeenCalled();
    expect(fp.listening("registration")).toBe(0);
  });

  it("logout while a rotation's PUT is in flight: the old endpoint is not DELETEd afterwards", async () => {
    await sync(settings);
    fp.token = NEW_TOKEN;
    const release = holdPuts();
    syncPush(settings);
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    const drained = forgetPush();
    release();
    await drained;
    await settle();
    expect(calls.filter((c) => c.method === "DELETE")).toEqual([]);
  });

  it("the phone's register() never returns: the 15 s timeout still fails the sync, one listener stays", async () => {
    fp.api.register.mockImplementationOnce(() => new Promise<void>(() => undefined));
    syncPush(settings);
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS + 15_000);
    await settle();
    expect(pushStateNow().failed).toMatch(/push token/);
    expect(fp.listening("registration")).toBe(1);
  });

  it("logout while register() never returns: forgetPush is not held, one listener stays", async () => {
    fp.api.register.mockImplementationOnce(() => new Promise<void>(() => undefined));
    syncPush(settings);
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    let done = false;
    void forgetPush().then(() => { done = true; });
    await settle();
    expect(done).toBe(true);
    expect(fp.listening("registration")).toBe(1);
  });

  it("a token that lands as sign-out starts hits the generation guard: no PUT", async () => {
    fp.api.register.mockImplementationOnce(async () => {
      fp.emit("registration", { value: TOKEN });
      void forgetPush();
    });
    await sync(settings);
    expect(puts()).toEqual([]);
    expect(pushStateNow()).toEqual({ id: null, failed: null });
  });

  it("a registration callback from the old generation is ignored", async () => {
    await sync(settings);
    await forgetPush();
    fp.emit("registration", { value: NEW_TOKEN });
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    expect(puts()).toHaveLength(1);
    expect(fp.api.register).toHaveBeenCalledTimes(1);
  });
});

describe("in an Android shell", () => {
  const ANDROID_TOPIC = "com.example.android";
  const ANDROID_UA =
    `Mozilla/5.0 (Linux; Android 14; Pixel 8; wv) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36 InflowwwwApp/${ANDROID_TOPIC}`;
  const FCM_TOKEN = "dQw4w9WgXcQ:APA91bHun4MxP5egoKMwt2KZFBaFUH-1RYqx";
  const fcmPut = {
    method: "PUT", path: "/push/native",
    body: { provider: "fcm", topic: ANDROID_TOPIC, token: FCM_TOKEN, types: ["purchases", "tip"], platforms: { onlyfans: true, fansly: true, fanvue: true, privacy: true } },
  };
  const custom: NotifSettings = {
    ...settings,
    toast: { ...settings.toast, message: true, purchases: false, favorited: true },
    platforms: { ...settings.platforms, fansly: false },
  };
  const customPut = [{
    method: "PUT", path: "/push/native",
    body: { provider: "fcm", topic: ANDROID_TOPIC, token: FCM_TOKEN, ...pushBody(custom) },
  }];

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    stubShell({ platform: "android", ua: ANDROID_UA });
    routes["GET /push/key"] = json({ key: null, native: { apns: false, fcm: true }, reason: "push is off: set VAPID_SUBJECT" });
    fp.token = FCM_TOKEN;
    vi.mocked(nativePushReady).mockClear();
  });
  afterEach(() => {
    delete window.Capacitor;
    vi.restoreAllMocks();
    localStorage.clear();
  });

  const shellInfo = (pushReady: boolean) => {
    (window.Capacitor!.Plugins as Record<string, unknown>).AndroidShell = { info: vi.fn(async () => ({ pushReady })) };
  };

  it("build with Firebase config: supported, register() once only after nativePushReady, the FCM token untouched", async () => {
    shellInfo(true);
    await sync(settings);
    expect(pushSupported()).toBe(true);
    expect(vi.mocked(nativePushReady).mock.invocationCallOrder[0]).toBeLessThan(fp.api.register.mock.invocationCallOrder[0]);
    expect(fp.api.register).toHaveBeenCalledTimes(1);
    expect(puts()).toEqual([fcmPut]);
  });

  it("permission prompt: the Notifications tap asks, then register() once and one fcm PUT", async () => {
    shellInfo(true);
    fp.permission = "prompt";
    await primePush();
    await sync(settings);
    expect(fp.api.requestPermissions).not.toHaveBeenCalled();
    expect(fp.api.register).not.toHaveBeenCalled();
    await expect(subscribePush(settings)).resolves.toBe("nat-1");
    expect(fp.api.requestPermissions).toHaveBeenCalledTimes(1);
    expect(fp.api.requestPermissions.mock.invocationCallOrder[0]).toBeLessThan(fp.api.register.mock.invocationCallOrder[0]);
    expect(fp.api.register).toHaveBeenCalledTimes(1);
    expect(puts()).toEqual([fcmPut]);
  });

  it("settings first, token later: exactly one PUT /push/native with the user's prefs", async () => {
    shellInfo(true);
    fp.hold = true;
    syncPush(custom);
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    expect(fp.api.register).toHaveBeenCalledTimes(1);
    expect(puts()).toEqual([]);
    fp.emit("registration", { value: FCM_TOKEN });
    await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
    await settle();
    expect(puts()).toEqual(customPut);
  });

  it("the prime asks for no token; the token only comes after settings, one PUT with the user's prefs", async () => {
    shellInfo(true);
    await primePush();
    expect(fp.listening("registration")).toBe(0);
    expect(fp.api.register).not.toHaveBeenCalled();
    await sync(custom);
    expect(fp.api.register).toHaveBeenCalledTimes(1);
    expect(puts()).toEqual(customPut);
  });

  it("native.fcm false (apns true): unsupported after the prime, register() never called", async () => {
    shellInfo(true);
    routes["GET /push/key"] = json({ key: null, native: { apns: true, fcm: false } });
    await primePush();
    expect(pushSupported()).toBe(false);
    await sync(settings);
    expect(fp.api.register).not.toHaveBeenCalled();
    expect(puts()).toEqual([]);
  });

  it("build without Firebase config (info pushReady false): register() never called", async () => {
    shellInfo(false);
    await primePush();
    expect(pushSupported()).toBe(false);
    await sync(settings);
    expect(fp.api.register).not.toHaveBeenCalled();
    expect(puts()).toEqual([]);
  });

  it("a tap routes the same as on iOS", async () => {
    const off = listenNotificationClicks();
    await settle();
    fp.emit(TAP, tap("/messages-pro/a/5?fanTab=Jim"));
    fp.emit(TAP, tap("//evil"));
    expect(openNotification.mock.calls).toEqual([["/messages-pro/a/5?fanTab=Jim"]]);
    off();
    await settle();
    expect(fp.listening(TAP)).toBe(0);
  });

  it("nativePushReady false: unsupported after the prime, register() never called", async () => {
    vi.mocked(nativePushReady).mockResolvedValueOnce(false);
    await primePush();
    expect(pushSupported()).toBe(false);
    await sync(settings);
    expect(fp.api.register).not.toHaveBeenCalled();
    expect(puts()).toEqual([]);
  });
});
