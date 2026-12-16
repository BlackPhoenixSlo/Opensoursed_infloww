import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, act } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { DEFAULT_NOTIF_SETTINGS } from "@/lib/notifSettings";
import { SYNC_DEBOUNCE_MS, primePush, resetPushForTests } from "@/lib/webPush";

let stateListeners: Set<(up: boolean) => void>;

vi.mock("@/contexts/ModelGroupContext", () => ({ useActiveModelGroupIds: () => null }));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ scope: { accounts: null } }) }));
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => [] }));
vi.mock("@/hooks/useDeferredMount", () => ({ useDeferredMount: () => true }));
vi.mock("@/hooks/useEmployeeKey", () => ({ useEmployeeKey: () => "emp-1" }));
vi.mock("@/hooks/useInboxPickGate", () => ({ allowsDisplayedInbox: () => true }));
vi.mock("@/hooks/useMsgNotif", () => ({ readMsgNotifOn: () => false }));
vi.mock("@/hooks/useNotificationSettings", () => ({
  useNotificationSettings: () => ({ settings: DEFAULT_NOTIF_SETTINGS }),
}));
vi.mock("@/lib/events", () => ({
  eventBus: {
    on: () => () => {},
    onStateChange: (fn: (up: boolean) => void) => {
      stateListeners.add(fn);
      return () => { stateListeners.delete(fn); };
    },
  },
}));
vi.mock("@/lib/alertTelemetry", () => ({
  noteAlert: () => {},
  purchaseSeen: () => {},
  purchaseShown: () => {},
  purchaseShownAsNoted: () => {},
  watchTabAlerts: () => () => {},
}));
vi.mock("@/lib/osNotify", () => ({ osNotify: () => {}, hasShellNotify: () => false }));

import { useNotificationDelta } from "./useNotificationDelta";

const KEY = new Uint8Array(65).fill(7);
const b64url = (b: Uint8Array) =>
  btoa(String.fromCharCode(...b)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

function makeSub(endpoint: string) {
  return {
    endpoint,
    options: { applicationServerKey: KEY.buffer },
    toJSON: () => ({ endpoint, keys: { p256dh: "p256-key", auth: "auth-key" } }),
    unsubscribe: vi.fn(async () => true),
  };
}

const settle = async () => {
  for (let i = 0; i < 8; i++) await Promise.resolve();
};

function setVisibility(state: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", { configurable: true, value: state });
  document.dispatchEvent(new Event("visibilitychange"));
}

describe("useNotificationDelta push sync on visibility changes", () => {
  let calls: { method: string; path: string; body: unknown }[];
  let activeSub: ReturnType<typeof makeSub>;

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    vi.stubEnv("NODE_ENV", "production");
    resetPushForTests();
    stateListeners = new Set();
    calls = [];
    activeSub = makeSub("https://fcm.googleapis.com/fcm/send/sub-1");

    const pm = {
      getSubscription: vi.fn(async () => activeSub),
      subscribe: vi.fn(async () => activeSub),
    };
    Object.defineProperty(navigator, "serviceWorker", {
      configurable: true,
      value: {
        ready: Promise.resolve({ pushManager: pm, showNotification: vi.fn(async () => undefined) }),
        addEventListener: () => {},
        removeEventListener: () => {},
        startMessages: () => {},
      },
    });
    vi.stubGlobal("PushManager", class {});
    vi.stubGlobal("Notification", { permission: "granted" });
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      const path = new URL(url, "http://app.test").pathname;
      calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      if (path === "/push/key") return new Response(JSON.stringify({ key: b64url(KEY) }), { status: 200 });
      if (path === "/push/subscription") return new Response(JSON.stringify({ id: "sub-1" }), { status: 200 });
      return new Response("{}", { status: 200 });
    }));
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  function mount() {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    );
    return renderHook(() => useNotificationDelta(), { wrapper });
  }

  it("10 visibility hidden->visible switches with unchanged subscription issue 0 extra PUTs, but a rotated subscription PUTs", async () => {
    await primePush();
    mount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
      await settle();
    });
    const puts = () => calls.filter((c) => c.method === "PUT" && c.path === "/push/subscription");
    expect(puts()).toHaveLength(1);

    const beforeSwitches = puts().length;
    for (let i = 0; i < 10; i++) {
      await act(async () => {
        setVisibility("hidden");
        setVisibility("visible");
        await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
        await settle();
      });
    }
    const switchPuts = puts().length - beforeSwitches;
    expect(switchPuts).toBe(0);

    activeSub = makeSub("https://fcm.googleapis.com/fcm/send/sub-rotated");
    await act(async () => {
      setVisibility("hidden");
      setVisibility("visible");
      await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
      await settle();
    });
    expect(puts()).toHaveLength(2);
    expect(puts()[1].body).toMatchObject({ endpoint: "https://fcm.googleapis.com/fcm/send/sub-rotated" });
  });

  it("a visibility switch re-PUTs an unchanged subscription once the refresh window has passed", async () => {
    await primePush();
    mount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
      await settle();
    });
    const puts = () => calls.filter((c) => c.method === "PUT" && c.path === "/push/subscription");
    expect(puts()).toHaveLength(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10 * 60_000);
      setVisibility("hidden");
      setVisibility("visible");
      await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
      await settle();
    });
    expect(puts()).toHaveLength(2);

    for (let i = 0; i < 10; i++) {
      await act(async () => {
        setVisibility("hidden");
        setVisibility("visible");
        await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
        await settle();
      });
    }
    expect(puts()).toHaveLength(2);
  });

  it("SSE reconnect (down -> up while visible) still forces a PUT", async () => {
    await primePush();
    mount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
      await settle();
    });
    const puts = () => calls.filter((c) => c.method === "PUT" && c.path === "/push/subscription");
    expect(puts()).toHaveLength(1);

    await act(async () => {
      for (const fn of stateListeners) fn(false);
      for (const fn of stateListeners) fn(true);
      await vi.advanceTimersByTimeAsync(SYNC_DEBOUNCE_MS);
      await settle();
    });
    expect(puts()).toHaveLength(2);
  });
});
