import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { BRAND_NAME } from "@/lib/brand";
import { DEFAULT_NOTIF_SETTINGS, type NotifSettings } from "@/lib/notifSettings";
import { primePush, resetPushForTests } from "@/lib/webPush";
import {
  ANDROID_DENIED_MSG, DENIED_MSG, NATIVE_DENIED_MSG, NATIVE_WANT_MSG, OsPingSettings, PUSH_HINT,
} from "./OsPingSettings";

const TOPIC = "com.inflowwww.app";
const TOKEN = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90";
type Perm = "granted" | "denied" | "prompt";

let calls: { method: string; path: string; body: unknown }[];
let routes: Record<string, () => Response>;
const json = (body: unknown, status = 200) => () => new Response(JSON.stringify(body), { status });

beforeEach(() => {
  vi.stubEnv("NODE_ENV", "production");
  resetPushForTests();
  calls = [];
  routes = {};
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const path = new URL(url, "http://app.test").pathname;
    calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    return (routes[`${method} ${path}`] ?? json({ detail: "no route" }, 500))();
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  delete window.Capacitor;
  delete (navigator as { serviceWorker?: unknown }).serviceWorker;
  localStorage.clear();
});

const on: NotifSettings = DEFAULT_NOTIF_SETTINGS;
const pushOff: NotifSettings = { ...DEFAULT_NOTIF_SETTINGS, osPing: false };

function stubShell(permission: Perm, platform: "ios" | "android" = "ios") {
  const fp = {
    permission,
    checkPermissions: vi.fn(async () => ({ receive: fp.permission })),
    requestPermissions: vi.fn(async () => {
      if (fp.permission === "prompt") fp.permission = "granted";
      return { receive: fp.permission };
    }),
    register: vi.fn(async () => { for (const cb of regs) cb({ value: TOKEN }); }),
    addListener: vi.fn(async (event: string, cb: (t: { value: string }) => void) => {
      if (event === "registration") regs.add(cb);
      return { remove: async () => { regs.delete(cb); } };
    }),
  };
  const regs = new Set<(t: { value: string }) => void>();
  window.Capacitor = {
    isNativePlatform: () => true,
    getPlatform: () => platform,
    Plugins: {
      PushNotifications: fp as unknown as NonNullable<Window["Capacitor"]>["Plugins"]["PushNotifications"],
      AndroidShell: { info: async () => ({ pushReady: true }) },
    } as NonNullable<Window["Capacitor"]>["Plugins"],
  };
  vi.spyOn(navigator, "userAgent", "get").mockReturnValue(`Mozilla/5.0 (iPhone) Mobile/15E148 InflowwwwApp/${TOPIC}`);
  vi.stubGlobal("Notification", undefined);
  routes["GET /push/key"] = json({ key: null, native: { apns: true, fcm: true }, reason: "push is off: set VAPID_SUBJECT" });
  routes["PUT /push/native"] = json({ id: "nat-1" });
  return fp;
}

describe("OsPingSettings in the Native shell (no service worker, no Notification)", () => {
  it("the hint reads the native permission: prompt shows \"Tap Test\"", async () => {
    stubShell("prompt");
    render(<OsPingSettings settings={on} update={vi.fn()} />);
    await act(async () => { await primePush(); });
    expect(screen.getByText(PUSH_HINT)).toBeInTheDocument();
  });

  it("granted and not yet registered: no hint", async () => {
    stubShell("granted");
    render(<OsPingSettings settings={on} update={vi.fn()} />);
    await act(async () => { await primePush(); });
    expect(screen.queryByText(PUSH_HINT)).toBeNull();
  });

  it("the toggle turns notifications on: the iOS prompt, then the phone registers with the relay", async () => {
    const fp = stubShell("prompt");
    const update = vi.fn();
    render(<OsPingSettings settings={pushOff} update={update} />);
    await act(async () => { await primePush(); });
    await userEvent.click(screen.getByRole("checkbox"));
    expect(update).toHaveBeenCalledWith({ osPing: true });
    await vi.waitFor(() => expect(calls.filter((c) => c.method === "PUT")).toHaveLength(1));
    expect(fp.requestPermissions).toHaveBeenCalledTimes(1);
    expect(calls.at(-1)).toMatchObject({ method: "PUT", path: "/push/native", body: { provider: "apns", topic: TOPIC, token: TOKEN } });
  });

  async function tapTest(settings: NotifSettings = on) {
    render(<OsPingSettings settings={settings} update={vi.fn()} />);
    await act(async () => { await primePush(); });
    await userEvent.click(screen.getByRole("button", { name: "Test" }));
  }

  it("Test turns push on through the native registration, never a service worker, and offers Send", async () => {
    const fp = stubShell("prompt");
    const sw = vi.fn(() => ({ ready: Promise.resolve({ showNotification: vi.fn() }) }));
    Object.defineProperty(navigator, "serviceWorker", { configurable: true, get: sw });
    await tapTest();
    expect(await screen.findByText("✓ Push on: lock screen alerts active")).toBeInTheDocument();
    expect(fp.requestPermissions).toHaveBeenCalledTimes(1);
    expect(calls).toContainEqual(expect.objectContaining({ method: "PUT", path: "/push/native" }));
    expect(screen.getByRole("button", { name: "Send push in 8 s, lock your phone" })).toBeInTheDocument();
    expect(sw).not.toHaveBeenCalled();
  });

  it("Android Test confirms registration and offers a separate test push", async () => {
    stubShell("granted", "android");
    await tapTest();
    expect(await screen.findByText("✓ Push registered. Send a test push to verify delivery.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send push in 8 s, lock your phone" })).toBeInTheDocument();
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(1);
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
  });

  it("Send POSTs /push/test with the native id; a status null answer shows its reason", async () => {
    stubShell("granted");
    routes["POST /push/test"] = json({ status: null, reason: "subscription gone" });
    await tapTest();
    await userEvent.click(await screen.findByRole("button", { name: "Send push in 8 s, lock your phone" }));
    expect(await screen.findByText("✗ push not sent: subscription gone")).toBeInTheDocument();
    expect(calls.at(-1)).toEqual({ method: "POST", path: "/push/test", body: { id: "nat-1", delay_s: 8 } });
  });

  it("permission denied: points at iOS Settings > Notifications > the app, not the browser's site settings", async () => {
    stubShell("denied");
    await tapTest();
    expect(await screen.findByText(NATIVE_DENIED_MSG)).toBeInTheDocument();
    expect(NATIVE_DENIED_MSG).toContain(`iOS Settings > Notifications > ${BRAND_NAME}.`);
    expect(screen.queryByText(DENIED_MSG)).toBeNull();
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(0);
  });

  it("native push off on the relay: Test says not available in this app with the prime's reason", async () => {
    stubShell("granted");
    routes["GET /push/key"] = json({ key: null, native: { apns: false, fcm: false }, reason: "push is off: set VAPID_SUBJECT" });
    await tapTest();
    expect(await screen.findByText("✗ Push is not available in this app: apns push is not configured on this relay.")).toBeInTheDocument();
    expect(screen.queryByText(/no Notification API/)).toBeNull();
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(0);
  });

  it.each([
    json({ key: null, native: { apns: true, fcm: false }, reason: "web push off" }),
    json({ detail: { reason: "push is off" } }, 503),
  ])("Android Test rechecks availability after an earlier relay refusal", async (offKey) => {
    stubShell("granted", "android");
    routes["GET /push/key"] = offKey;
    render(<OsPingSettings settings={on} update={vi.fn()} />);
    await act(async () => { await primePush(); });
    await primePush();
    expect(calls.filter((c) => c.path === "/push/key")).toHaveLength(1);
    routes["GET /push/key"] = json({ key: null, native: { fcm: true }, reason: "web push off" });
    await userEvent.click(screen.getByRole("button", { name: "Test" }));
    expect(await screen.findByText(/Push registered/)).toBeInTheDocument();
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
      "GET /push/key", "GET /push/key", "PUT /push/native",
    ]);
  });

  it("permission denied on Android: points at Android Settings, not iOS", async () => {
    stubShell("denied", "android");
    await tapTest();
    expect(await screen.findByText(ANDROID_DENIED_MSG)).toBeInTheDocument();
    expect(ANDROID_DENIED_MSG).toContain(`Android Settings > Apps > ${BRAND_NAME} > Notifications.`);
    expect(screen.queryByText(NATIVE_DENIED_MSG)).toBeNull();
  });

  it("Test tapped while the prime is in flight waits for it: native off shows the prime's reason, not \"still starting\"", async () => {
    stubShell("granted");
    let answer!: () => void;
    routes["GET /push/key"] = json({ key: null, native: { apns: false, fcm: false }, reason: "push is off: set VAPID_SUBJECT" });
    const late = new Promise<void>((r) => { answer = r; });
    const realFetch = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (new URL(url, "http://app.test").pathname === "/push/key") await late;
      return realFetch(url, init);
    }));
    render(<OsPingSettings settings={on} update={vi.fn()} />);
    const prime = primePush();
    await userEvent.click(screen.getByRole("button", { name: "Test" }));
    await act(async () => { answer(); await prime; });
    expect(await screen.findByText("✗ Push is not available in this app: apns push is not configured on this relay.")).toBeInTheDocument();
    expect(screen.queryByText(/still starting/)).toBeNull();
  });

  it("turning alerts off during native priming cancels Test registration", async () => {
    const fp = stubShell("granted", "android");
    let finish!: () => void;
    fp.checkPermissions.mockImplementationOnce(async () => {
      await new Promise<void>((resolve) => { finish = resolve; });
      return { receive: "granted" };
    });
    const update = vi.fn();
    const { rerender } = render(<OsPingSettings settings={on} update={update} />);
    await userEvent.click(screen.getByRole("button", { name: "Test" }));
    await vi.waitFor(() => expect(finish).toBeTypeOf("function"));
    await userEvent.click(screen.getByRole("checkbox"));
    expect(update).toHaveBeenCalledWith({ osPing: false });
    rerender(<OsPingSettings settings={pushOff} update={update} />);
    await act(async () => { finish(); });
    expect(await screen.findByText(NATIVE_WANT_MSG)).toBeInTheDocument();
    expect(fp.requestPermissions).not.toHaveBeenCalled();
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(0);
  });

  it("native registration fails with permission granted: no browser Notification fallback", async () => {
    stubShell("granted");
    const notify = vi.fn();
    vi.stubGlobal("Notification", Object.assign(notify, { permission: "granted", requestPermission: vi.fn() }));
    routes["PUT /push/native"] = json({ detail: { reason: "relay said no" } }, 500);
    await tapTest();
    expect(await screen.findByText("✗ push unavailable: relay said no, alerts only while open")).toBeInTheDocument();
    expect(notify).not.toHaveBeenCalled();
  });

  it("push not wanted here: Test asks to switch alerts on, not the browser's in-page test", async () => {
    stubShell("granted");
    await tapTest(pushOff);
    expect(await screen.findByText(NATIVE_WANT_MSG)).toBeInTheDocument();
    expect(screen.queryByText(/no Notification API/)).toBeNull();
  });
});

describe("OsPingSettings in a browser", () => {
  it("permission default with a service worker: the hint shows, as before", async () => {
    Object.defineProperty(navigator, "serviceWorker", {
      configurable: true,
      value: { ready: new Promise(() => {}), addEventListener: vi.fn(), removeEventListener: vi.fn() },
    });
    vi.stubGlobal("PushManager", class {});
    vi.stubGlobal("Notification", { permission: "default", requestPermission: vi.fn(async () => "default") });
    render(<OsPingSettings settings={on} update={vi.fn()} />);
    expect(screen.getByText(PUSH_HINT)).toBeInTheDocument();
  });
});
