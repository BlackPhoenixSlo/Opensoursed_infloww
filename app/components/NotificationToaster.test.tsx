import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactElement } from "react";
import { SALE_SOUND_FRESH_MS } from "@/lib/alertFresh";
import wsToasts from "@/lib/__fixtures__/of/ws-toasts.json";

import {
  DEFAULT_NOTIF_SETTINGS,
  readNotifHistory as readFirstHistory,
  type NotifSettings,
} from "@/lib/notifSettings";

beforeEach(() => { vi.stubEnv("NEXT_PUBLIC_CHAT_TOGGLES_IN_SETTINGS", "0"); });

let readNotifHistory: typeof readFirstHistory = readFirstHistory;

let mockSettings: NotifSettings;
let mockAccountId: string | null;
let mockIdle = false;
let mockActive: { id: string; platform?: "onlyfans" | "fansly" | null; has_session: boolean; nickname?: string }[];
type Handler = (env: unknown, rawType?: string) => void;
let handlers: Map<string, Set<Handler>>;
let mockSession: { user: object | null; chatter: object | null };
let mockRelayGet: ReturnType<typeof vi.fn>;
let mockRelayPost: ReturnType<typeof vi.fn> = vi.fn();
let mockPushLive = false;
let mockGroup: number | null = null;
let mockPicked: (accountId: string, fanId?: string | number | null) => boolean = () => true;
let pushNotice: ((raw: unknown) => boolean) | null = null;
const pushStateFns = new Set<() => void>();
let mockDesktop = true;
const EMPLOYEE = "e1";
const setModelGroup = (...ids: string[]) => window.localStorage.setItem(`chatterly:modelGroups:${EMPLOYEE}`,
  JSON.stringify({ groups: [{ id: "g", name: "G", accountIds: ids }], active: "g" }));
const setInboxPicks = (picks: Record<string, number>) =>
  window.localStorage.setItem(`chatterly:inboxGroup:${EMPLOYEE}`, JSON.stringify(picks));
const splitOf = (aid: string, groupCount = 2) => ({ account_id: aid, config: { group_count: groupCount, assignments: {} }, my_group: null });
const mockPlayAlertOnce = vi.fn();
const mockOsNotify = vi.fn(async () => {});
const nowIso = () => new Date().toISOString();

function settingsWith(over: {
  toastMessage: boolean;
  bubbleMessage: boolean;
}): NotifSettings {
  return {
    ...DEFAULT_NOTIF_SETTINGS,
    enabled: true,
    osPing: false,
    toast: { ...DEFAULT_NOTIF_SETTINGS.toast, subscribed: true, message: over.toastMessage },
    bubble: { ...DEFAULT_NOTIF_SETTINGS.bubble, message: over.bubbleMessage },
  };
}

async function loadComponent(
  { realAccounts = false, realDeferred = false }: { realAccounts?: boolean; realDeferred?: boolean } = {},
): Promise<() => ReactElement> {
  vi.resetModules();
  handlers = new Map();

  vi.doMock("@/lib/events", () => ({
    eventBus: {
      on(type: string, fn: Handler) {
        let set = handlers.get(type);
        if (!set) {
          set = new Set();
          handlers.set(type, set);
        }
        set.add(fn);
        return () => set!.delete(fn);
      },
      isPaused: () => mockIdle,
    },
  }));

  vi.doMock("@/hooks/useInboxPickGate", () => ({
    allowsDisplayedInbox: (aid: string, fanId?: string | number | null) => mockPicked(aid, fanId),
    useInboxNotificationPick: () => ({
      allows: (aid: string, fanId: string | number) => mockPicked(aid, fanId),
      scopeKey: "100", pickKey: `100:${mockGroup ?? ""}`,
    }),
  }));

  vi.doMock("@/hooks/useEmployeeKey", () => ({ useEmployeeKey: () => EMPLOYEE, usePrincipalId: () => EMPLOYEE }));

  if (realDeferred) vi.doUnmock("@/hooks/useDeferredMount");
  else vi.doMock("@/hooks/useDeferredMount", () => ({ useDeferredMount: () => true }));

  vi.doMock("@/hooks/useNotificationSettings", () => ({
    useNotificationSettings: () => ({ settings: mockSettings }),
  }));

  vi.doMock("@/contexts/ScopeContext", () => ({
    useScope: () => ({ accountId: mockAccountId }),
  }));

  if (realAccounts) vi.doUnmock("@/hooks/useAccounts");
  else {
    vi.doMock("@/hooks/useAccounts", () => ({
      useActiveAccounts: () => (mockActive.length || mockAccountId === null ? mockActive : [{ id: mockAccountId, has_session: true }]),
    }));
  }

  vi.doMock("@/lib/relay", () => ({
    proxyImage: (url: string | null | undefined) => url ?? null,
    relay: { get: mockRelayGet, post: mockRelayPost },
    RelayError: class extends Error {},
  }));

  vi.doMock("@/contexts/UserContext", () => ({
    useOptionalUser: () => (mockSession.user ? { user: mockSession.user } : null),
    useUser: () => ({ user: { user_id: "owner-1" } }),
  }));
  vi.doMock("@/contexts/ChatterContext", () => ({
    useOptionalChatter: () => (mockSession.chatter ? { chatter: mockSession.chatter } : null),
    useChatter: () => ({ chatter: null }),
  }));

  vi.doMock("@/lib/webPush", () => ({
    isPushLive: () => mockPushLive,
    onPushState: (fn: () => void) => { pushStateFns.add(fn); return () => { pushStateFns.delete(fn); }; },
    pushSupported: () => false,
    primePush: async () => {},
    syncPush: () => {},
    listenPushNotices: (fn: (raw: unknown) => boolean) => {
      pushNotice = fn;
      return () => { if (pushNotice === fn) pushNotice = null; };
    },
  }));
  vi.doMock("@/lib/alertSounds", async (orig) => ({
    ...(await orig<typeof import("@/lib/alertSounds")>()),
    playAlertOnce: mockPlayAlertOnce,
  }));
  vi.doMock("@/lib/osNotify", () => ({ osNotify: mockOsNotify, hasShellNotify: () => false }));

  const mod = await import("@/components/NotificationToaster");
  ({ readNotifHistory } = await import("@/lib/notifSettings"));
  await mod.clockInReminderMod.preload();
  const Toaster = () => <mod.NotificationToaster />;
  return Toaster;
}

function fire(type: string, env: unknown) {
  const set = handlers.get(type);
  if (!set || set.size === 0) {
    throw new Error(`no handler registered for "${type}" — effect didn't subscribe`);
  }
  act(() => {
    for (const fn of set) fn(env);
  });
}

function renderToaster(Comp: () => ReactElement) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0, staleTime: 0 } },
  });
  return { ...render(<QueryClientProvider client={qc}><Comp /></QueryClientProvider>), qc };
}

function findToastByText(container: HTMLElement, text: string): HTMLElement | null {
  const cards = Array.from(
    container.querySelectorAll<HTMLElement>("[data-testid$=notif-toast]"),
  );
  return cards.find((c) => c.textContent?.includes(text)) ?? null;
}

beforeEach(() => {
  window.localStorage.clear();
  mockSettings = settingsWith({ toastMessage: true, bubbleMessage: false });
  mockAccountId = "100";
  mockIdle = false;
  mockActive = [];
  mockSession = { user: null, chatter: null };
  mockPushLive = false;
  mockPicked = () => true;
  mockGroup = null;
  mockDesktop = true;
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: mockDesktop, media: query, addEventListener() {}, removeEventListener() {},
  }));
  pushNotice = null;
  mockRelayGet = vi.fn(async (path: string) => {
    throw new Error(`unmocked GET ${path}`);
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  vi.resetModules();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("NotificationToaster — inbound api2_chat_message bubble", () => {
  it("case 1: inbound + toast.message + bubble.message → toast with accent-ring bubble", async () => {
    mockAccountId = "100";
    mockSettings = settingsWith({ toastMessage: true, bubbleMessage: true });
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fire("api2_chat_message", {
      __account_id: "100",
      api2_chat_message: { createdAt: nowIso(), id: 1001, text: "hey from case1", fromUser: { id: 777, name: "Flinty" } },
    });

    const card = findToastByText(container, "hey from case1");
    expect(card).not.toBeNull();
    expect(card!.className).toContain("ring-accent");
    expect(card!.className).not.toContain("ring-border");
    expect(card!.textContent).toContain("Flinty");
  });

  it("case 2: inbound + toast.message + NO bubble → plain toast (ring-border, not ring-accent)", async () => {
    mockAccountId = "101";
    mockSettings = settingsWith({ toastMessage: true, bubbleMessage: false });
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fire("api2_chat_message", {
      __account_id: "101",
      api2_chat_message: { createdAt: nowIso(), id: 1002, text: "plain case2", fromUser: { id: 778, name: "Plainy" } },
    });

    const card = findToastByText(container, "plain case2");
    expect(card).not.toBeNull();
    expect(card!.className).toContain("ring-border");
    expect(card!.className).toContain("ring-1");
    expect(card!.className).not.toContain("ring-accent");
  });

  it("case 3: outbound echo (fromUser.id === account, with __fan_id) → NO toast", async () => {
    mockAccountId = "102";
    mockSettings = settingsWith({ toastMessage: true, bubbleMessage: true });
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fire("api2_chat_message", {
      __account_id: "102",
      __fan_id: 779,
      api2_chat_message: { createdAt: nowIso(), id: 1003, text: "outbound case3", fromUser: { id: 102, name: "Me" } },
    });

    expect(findToastByText(container, "outbound case3")).toBeNull();
    expect(container.querySelector("[data-testid$=notif-toast]")).toBeNull();
  });

  it("case 4: toast.message:false → NO toast, but history still mirrored", async () => {
    mockAccountId = "103";
    mockSettings = settingsWith({ toastMessage: false, bubbleMessage: true });
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fire("api2_chat_message", {
      __account_id: "103",
      api2_chat_message: { createdAt: nowIso(), id: 1004, text: "history case4", fromUser: { id: 780, name: "Histy" } },
    });

    expect(findToastByText(container, "history case4")).toBeNull();
    expect(container.querySelector("[data-testid$=notif-toast]")).toBeNull();

    const hist = readNotifHistory();
    const entries = hist["103"] ?? [];
    const entry = entries.find((e) => e.id === "m1004");
    expect(entry).toBeTruthy();
    expect(entry!.text).toContain("history case4");
    expect(entry!.typeKey).toBe("message");
  });

  it.each([
    ["undated", undefined, false],
    ["unparseable", "not a time", false],
    ["6 min old", new Date(Date.now() - 6 * 60_000).toISOString(), false],
    ["1 min old", new Date(Date.now() - 60_000).toISOString(), true],
  ])("%s DM → history mirrored, toast only when fresh", async (_label, createdAt, toasts) => {
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);
    fire("api2_chat_message", {
      __account_id: "100",
      api2_chat_message: { createdAt, id: 1090, text: "replayed head", fromUser: { id: 792, name: "Old" } },
    });
    expect(findToastByText(container, "replayed head") != null).toBe(toasts);
    expect((readNotifHistory()["100"] ?? []).some((e) => e.id === "m1090")).toBe(true);
  });

  it("a Fan outside the picked inbox group → NO toast, NO OS ping, history still mirrored", async () => {
    mockAccountId = "104";
    mockSettings = settingsWith({ toastMessage: true, bubbleMessage: false });
    mockPicked = (_aid, fanId) => String(fanId) !== "781";
    try {
      const Comp = await loadComponent();
      const { container } = renderToaster(Comp);
      fire("api2_chat_message", {
        __account_id: "104",
        api2_chat_message: { createdAt: nowIso(), id: 1005, text: "other inbox", fromUser: { id: 781, name: "Othy" } },
      });
      fire("api2_chat_message", {
        __account_id: "104",
        api2_chat_message: { createdAt: nowIso(), id: 1006, text: "my inbox", fromUser: { id: 782, name: "Mine" } },
      });
      expect(findToastByText(container, "other inbox")).toBeNull();
      expect(findToastByText(container, "my inbox")).not.toBeNull();
      expect((readNotifHistory()["104"] ?? []).map((e) => e.id).sort()).toEqual(["m1005", "m1006"]);
    } finally {
      mockPicked = () => true;
    }
  });

  it("resolves username-only tips before pinging a picked group", async () => {
    mockAccountId = "104";
    mockActive = [{ id: "104", has_session: true }];
    mockSettings = { ...DEFAULT_NOTIF_SETTINGS, enabled: true, toast: { ...DEFAULT_NOTIF_SETTINGS.toast, tip: true } };
    setInboxPicks({ "104": 1 });
    const { container, qc } = renderToaster(await loadComponent());
    qc.setQueryData(["split-inbox", "104"], splitOf("104"));
    mockRelayGet.mockResolvedValue({ id: 781, username: "outgroup" });
    fire("toasts", { __account_id: "104", toasts: [{ id: 1007, type: "tip", text: "off-group tip", user: { username: "outgroup" } }] });
    await waitFor(() => expect(readNotifHistory()["104"]?.find((row) => row.id === "1007")?.user.id).toBe(781));
    expect(findToastByText(container, "off-group tip")).toBeNull();
  });

  it("mirrors username-only tips after failed lookups, but pings only Creators in the displayed group", async () => {
    mockAccountId = null;
    mockActive = [{ id: "104", has_session: true }, { id: "105", has_session: true }];
    mockSettings = {
      ...DEFAULT_NOTIF_SETTINGS, enabled: true, toast: { ...DEFAULT_NOTIF_SETTINGS.toast, tip: true },
      sounds: { ...DEFAULT_NOTIF_SETTINGS.sounds, sale: { ...DEFAULT_NOTIF_SETTINGS.sounds.sale, on: true } },
    };
    setModelGroup("104");
    const { container } = renderToaster(await loadComponent());
    await act(async () => {
      fire("toasts", { __account_id: "104", toasts: [{ id: 1008, type: "tip", text: "member tip", user: { username: "missing-member" } }] });
      fire("toasts", { __account_id: "105", toasts: [{ id: 1009, type: "tip", text: "outsider tip", user: { username: "missing-outsider" } }] });
    });

    expect(mockRelayGet.mock.calls.map(([path]) => path)).toEqual([
      "/api/of/v2/users/missing-member", "/api/of/v2/users/missing-outsider",
    ]);
    expect(readNotifHistory()["104"]?.[0]?.id).toBe("1008");
    expect(readNotifHistory()["105"]?.[0]?.id).toBe("1009");
    expect(findToastByText(container, "member tip")).not.toBeNull();
    expect(findToastByText(container, "outsider tip")).toBeNull();
    expect(mockPlayAlertOnce.mock.calls.map(([key]) => key)).toEqual(["104:1008"]);
  });

  it("chat_responded marks that fan's message history as answered, by whom", async () => {
    mockAccountId = "107";
    const Comp = await loadComponent();
    renderToaster(Comp);

    fire("api2_chat_message", {
      __account_id: "107",
      api2_chat_message: { createdAt: nowIso(), id: 1070, text: "anyone?", fromUser: { id: 790, name: "Waity" } },
    });
    fire("api2_chat_message", {
      __account_id: "107",
      api2_chat_message: { createdAt: nowIso(), id: 1071, text: "me too", fromUser: { id: 791, name: "Other" } },
    });
    fire("chat_responded", { __account_id: "107", chat_responded: { fan_id: 790, by: "Kingsley" } });

    const byId = Object.fromEntries((readNotifHistory()["107"] ?? []).map((e) => [e.id, e.respondedBy]));
    expect(byId).toEqual({ m1070: "Kingsley", m1071: undefined });
  });

  it("case 5: out-of-scope account (__account_id not in targetIds) → NO toast", async () => {
    mockAccountId = "104";
    mockSettings = settingsWith({ toastMessage: true, bubbleMessage: true });
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fire("api2_chat_message", {
      __account_id: "999",
      api2_chat_message: { createdAt: nowIso(), id: 1005, text: "scope case5", fromUser: { id: 781, name: "Stranger" } },
    });

    expect(findToastByText(container, "scope case5")).toBeNull();
    expect(container.querySelector("[data-testid$=notif-toast]")).toBeNull();
    const hist = readNotifHistory();
    expect(hist["104"]).toBeUndefined();
  });

  it("case 6: empty text + mediaCount>0 → toast text contains 'Sent you media'", async () => {
    mockAccountId = "105";
    mockSettings = settingsWith({ toastMessage: true, bubbleMessage: false });
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fire("api2_chat_message", {
      __account_id: "105",
      api2_chat_message: { createdAt: nowIso(), id: 1006, text: "", mediaCount: 2, fromUser: { id: 782, name: "Media" } },
    });

    const card = findToastByText(container, "Sent you media");
    expect(card).not.toBeNull();
    expect(card!.textContent).toContain("Media");
  });
});

describe("NotificationToaster — tip/purchase toast href carries ?refresh=media", () => {
  function fireOfToast(aid: string, toast: Record<string, unknown>) {
    fire("toasts", { __account_id: aid, toasts: [toast] });
  }

  function findChatAnchor(container: HTMLElement, fanId: number): HTMLAnchorElement | null {
    const anchors = Array.from(container.querySelectorAll<HTMLAnchorElement>("a"));
    return anchors.find((a) => a.getAttribute("href")?.includes(`/${fanId}`)) ?? null;
  }

  it("tip toast → href ends with ?refresh=media", async () => {
    mockAccountId = "300";
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fireOfToast("300", {
      id: 9001,
      type: "tip",
      text: "tipped you $10",
      data: { relatedUser: { id: 555, name: "Tipper" } },
    });

    const a = findChatAnchor(container, 555);
    expect(a).not.toBeNull();
    expect(a!.getAttribute("href")).toBe("/messages-pro/300/555?refresh=media&fanTab=Tipper");
    expect(a!.getAttribute("target")).toBeNull();
  });

  it("a click opens the Fan tab: in place inside Messages Pro, else in the Messages Pro window", async () => {
    mockAccountId = "303";
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);
    const link = await import("@/lib/notificationLink");
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    try {
      fireOfToast("303", { id: 9004, type: "subscribed", text: "subscribed", data: { relatedUser: { id: 558, name: "Ann" } } });
      const inPage = vi.fn();
      const unregister = link.setFanTabOpener(inPage);
      fireEvent.click(findChatAnchor(container, 558)!);
      expect(inPage).toHaveBeenCalledWith({ accountId: "303", fanId: 558, name: "Ann" }, { refresh: false });
      expect(open).not.toHaveBeenCalled();
      expect(container.querySelector('a[href*="/558"]')).toBeNull();

      unregister();
      fireOfToast("303", { id: 9005, type: "subscribed", text: "subscribed", data: { relatedUser: { id: 559, name: "Bo" } } });
      fireEvent.click(findChatAnchor(container, 559)!);
      expect(inPage).toHaveBeenCalledTimes(1);
      expect(open).toHaveBeenCalledWith("", "messages-pro", expect.any(String));
    } finally {
      open.mockRestore();
    }
  });

  it("purchase toast (paided_message) → href ends with ?refresh=media", async () => {
    mockAccountId = "301";
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fireOfToast("301", {
      id: 9002,
      type: "paided_message",
      text: "unlocked your message",
      data: { relatedUser: { id: 556, name: "Buyer" } },
    });

    const a = findChatAnchor(container, 556);
    expect(a).not.toBeNull();
    expect(a!.getAttribute("href")).toBe("/messages-pro/301/556?refresh=media&fanTab=Buyer");
  });

  it("subscribed toast → plain href, no refresh flag", async () => {
    mockAccountId = "302";
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fireOfToast("302", {
      id: 9003,
      type: "subscribed",
      text: "subscribed to you",
      data: { relatedUser: { id: 557, name: "Newsub" } },
    });

    const a = findChatAnchor(container, 557);
    expect(a).not.toBeNull();
    expect(a!.getAttribute("href")).toBe("/messages-pro/302/557?fanTab=Newsub");
    const close = within(a!).getByRole("button", { name: "Dismiss" });
    expect(close.className).not.toMatch(/opacity-0/);
    const ring = within(close).getByTestId("toast-countdown");
    expect(ring.getAttribute("class")).toContain("animate-toast-countdown");
    expect((ring as unknown as SVGElement).style.animationDuration).toBe("8000ms");
  });

  it("countdown ring delay stays fixed when the toast re-renders later", async () => {
    mockAccountId = "304";
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);
    const { hasToast, patchToast } = await import("./toastStore");
    const t0 = Date.now();
    const now = vi.spyOn(Date, "now").mockReturnValue(t0);
    try {
      fireOfToast("304", { id: 9006, type: "subscribed", text: "subscribed", data: { relatedUser: { id: 560, name: "Cy" } } });
      const ring = () => within(findChatAnchor(container, 560)!).getByTestId("toast-countdown") as unknown as SVGElement;
      const before = ring().style.animationDelay;
      now.mockReturnValue(t0 + 3000);
      expect(hasToast("304", "9006")).toBe(true);
      act(() => patchToast("304", "9006", { text: "subscribed again" }));
      expect(findToastByText(container, "subscribed again")).not.toBeNull();
      expect(ring().style.animationDelay).toBe(before);
    } finally {
      now.mockRestore();
    }
  });
});

const RECENT_OF_TS = new Date(Date.now() - 60_000).toISOString()
  .replace("Z", "+00:00");
// Never pin a date in a purchase fixture: appendNotifHistory prunes rows older than 7 days, silently.
const RECENT_OF_TS_UTC = new Date(Date.parse(RECENT_OF_TS)).toISOString();

describe("NotificationToaster — arrivals seed the money lists, never refetch them", () => {
  function spyInvalidate() {
    return vi.spyOn(QueryClient.prototype, "invalidateQueries")
      .mockImplementation(() => Promise.resolve());
  }
  const refetchedNotifList = (spy: ReturnType<typeof spyInvalidate>) => spy.mock.calls.some(
    ([arg]) => JSON.stringify((arg as { queryKey?: unknown })?.queryKey ?? null).startsWith('["notif-list"'),
  );
  const OLD_ROW = { id: 1, type: "tip", text: "older", createdAt: "2026-01-01T00:00:00.000Z" };

  it("toasts lane: muted tip → no toast, recorded, seeded into the cached tip list, no refetch", async () => {
    mockAccountId = "700";
    mockSettings = { ...DEFAULT_NOTIF_SETTINGS, enabled: false };
    const spy = spyInvalidate();
    try {
      const Comp = await loadComponent();
      const { container, qc } = renderToaster(Comp);
      qc.setQueryData(["notif-list", "700", "tip"], [OLD_ROW]);

      fire("toasts", {
        __account_id: "700",
        toasts: [{
          id: 7001, type: "tip", text: "tipped you $10",
          data: { relatedUser: { id: 771, name: "Muted" } },
        }],
      });

      expect(container.querySelector("[data-testid$=notif-toast]")).toBeNull();
      expect(readNotifHistory()["700"]?.length).toBe(1);
      const list = qc.getQueryData<{ id: unknown; user?: { id?: unknown } }[]>(["notif-list", "700", "tip"]);
      expect(list?.map((r) => String(r.id))).toEqual(["7001", "1"]);
      expect(list?.[0]?.user?.id).toBe(771);
      expect(refetchedNotifList(spy)).toBe(false);
    } finally {
      spy.mockRestore();
    }
  });

  it("purchase lane: muted PPV unlock → recorded, seeded into the cached purchases list, no refetch", async () => {
    mockAccountId = "701";
    mockSettings = { ...DEFAULT_NOTIF_SETTINGS, enabled: false };
    const spy = spyInvalidate();
    try {
      const Comp = await loadComponent();
      const { qc } = renderToaster(Comp);
      qc.setQueryData(["notif-list", "701", "purchases"], [OLD_ROW]);

      fire("purchase_notified", {
        __account_id: "701",
        purchase_notified: {
          notif_id: "7002", fan_id: 772, message_id: 9, amount_cents: 500,
          created_at: RECENT_OF_TS, name: "Quiet",
        },
      });

      expect(readNotifHistory()["701"]?.length).toBe(1);
      const list = qc.getQueryData<{ id: unknown; text?: string; createdAt?: string }[]>(
        ["notif-list", "701", "purchases"]);
      expect(list?.[0]).toMatchObject({ id: "7002", text: "Unlocked your PPV — $5", createdAt: RECENT_OF_TS_UTC });
      expect(list).toHaveLength(2);
      expect(refetchedNotifList(spy)).toBe(false);
    } finally {
      spy.mockRestore();
    }
  });

  it("a list never fetched stays unfetched; a pinged DM refetches nothing", async () => {
    mockAccountId = "702";
    const spy = spyInvalidate();
    try {
      const Comp = await loadComponent();
      const { qc } = renderToaster(Comp);

      fire("toasts", {
        __account_id: "702",
        toasts: [{ id: 7003, type: "tip", text: "tipped you $5", data: { relatedUser: { id: 773 } } }],
      });
      fire("api2_chat_message", {
        __account_id: "702",
        api2_chat_message: { createdAt: nowIso(), id: 7004, text: "hi", fromUser: { id: 773, name: "Dm" } },
      });

      expect(qc.getQueryData(["notif-list", "702", "tip"])).toBeUndefined();
      expect(readNotifHistory()["702"]?.length).toBe(2);
      expect(refetchedNotifList(spy)).toBe(false);
    } finally {
      spy.mockRestore();
    }
  });
});

describe("NotificationToaster — a live sale notes when this tab got it", () => {
  const buy = (aid: string, id: string) => fire("purchase_notified", {
    __account_id: aid,
    purchase_notified: { notif_id: id, fan_id: 791, message_id: 9, amount_cents: 500, created_at: RECENT_OF_TS, name: "Fresh" },
  });

  it("a sale new to the tab gets an arrival time, in memory only", async () => {
    mockAccountId = "790";
    const Comp = await loadComponent();
    const { moneyArrivalOf } = await import("@/lib/notifText");
    const { qc } = renderToaster(Comp);
    qc.setQueryData(["notif-list", "790", "purchases"], []);
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    const idbOpen = globalThis.indexedDB ? vi.spyOn(globalThis.indexedDB, "open") : null;
    try {
      buy("790", "7901");
      const written = setItem.mock.calls.map(([k, v]) => [k, String(v)]);
      const at = moneyArrivalOf("790", "7901");
      expect(at).toBeTypeOf("number");
      expect(written.filter(([, v]) => v.includes(String(at)))).toEqual([]);
      if (idbOpen) expect(idbOpen).not.toHaveBeenCalled();
    } finally {
      setItem.mockRestore();
      idbOpen?.mockRestore();
    }
  });

  it("a sale the money list already shows gets no arrival time", async () => {
    mockAccountId = "792";
    const Comp = await loadComponent();
    const { moneyArrivalOf } = await import("@/lib/notifText");
    const { qc } = renderToaster(Comp);
    qc.setQueryData(["notif-list", "792", "purchases"], [{ id: "7921", type: "purchases", createdAt: RECENT_OF_TS_UTC }]);
    buy("792", "7921");
    expect(moneyArrivalOf("792", "7921")).toBeUndefined();
  });
});

describe("NotificationToaster — another accessible Creator's money, in a tab scoped to one", () => {
  const SALE_ON: NotifSettings = { ...DEFAULT_NOTIF_SETTINGS, enabled: true, osPing: false,
    sounds: { ...DEFAULT_NOTIF_SETTINGS.sounds, sale: { on: true, sound: "s3" } } };
  const OLD_ROW = { id: 1, type: "tip", text: "older", createdAt: "2026-01-01T00:00:00.000Z" };
  const active = (...ids: string[]) => ids.map((id) => ({ id, platform: "onlyfans" as const, has_session: true }));

  it("toasts lane: a tip → toast + sale sound, recorded, seeded into the cached tip list", async () => {
    mockAccountId = "710";
    mockActive = active("710", "711");
    mockSettings = SALE_ON;
    const Comp = await loadComponent();
    const { container, qc } = renderToaster(Comp);
    qc.setQueryData(["notif-list", "711", "tip"], [OLD_ROW]);

    fire("toasts", {
      __account_id: "711",
      toasts: [{ id: 7101, type: "tip", text: "tipped you $10", data: { relatedUser: { id: 781, name: "Away" } } }],
    });

    expect(findToastByText(container, "tipped you $10")).not.toBeNull();
    expect(readNotifHistory()["711"]?.map((e) => e.id)).toEqual(["7101"]);
    const list = qc.getQueryData<{ id: unknown }[]>(["notif-list", "711", "tip"]);
    expect(list?.map((r) => String(r.id))).toEqual(["7101", "1"]);
    expect(mockPlayAlertOnce.mock.calls).toEqual([["711:7101", "s3", SALE_SOUND_FRESH_MS]]);
  });

  it("toasts lane: not money → nothing; money named by @username only → looked up, then its split read, toast", async () => {
    mockAccountId = "712";
    mockActive = active("712", "713");
    mockRelayGet.mockImplementation(async (path: string) =>
      path.startsWith("/admin/split-inbox") ? splitOf("713") : { id: 7820, username: "u7132" });
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fire("toasts", { __account_id: "713", toasts: [{ id: 7131, type: "favorited", text: "liked", data: { relatedUser: { id: 782 } } }] });
    fire("toasts", { __account_id: "713", toasts: [{ id: 7132, type: "tip", text: "tipped you $3", data: { relatedUser: { username: "u7132" } } }] });

    expect(findToastByText(container, "liked")).toBeNull();
    await waitFor(() => expect(findToastByText(container, "tipped you $3")).not.toBeNull());
    expect(readNotifHistory()["713"]?.map((e) => e.id)).toEqual(["7132"]);
    expect(mockRelayGet.mock.calls.map(([path]) => path)).toEqual(["/api/of/v2/users/u7132", "/admin/split-inbox?account_id=713"]);
  });

  it("idle window: a tip named by @username only still pops, and asks OF nothing", async () => {
    mockAccountId = "713";
    mockActive = active("713");
    mockIdle = true;
    const { container } = renderToaster(await loadComponent());
    fire("toasts", { __account_id: "713", toasts: [{ id: 7133, type: "tip", text: "tipped you $4", data: { relatedUser: { username: "u7133" } } }] });
    await waitFor(() => expect(findToastByText(container, "tipped you $4")).not.toBeNull());
    expect(mockRelayGet.mock.calls.filter(([path]) => String(path).startsWith("/api/of/"))).toEqual([]);
  });

  it("purchase lane: a PPV unlock → toast + sale sound, recorded, seeded into the cached purchases list", async () => {
    mockAccountId = "714";
    mockActive = active("714", "715");
    mockSettings = SALE_ON;
    const Comp = await loadComponent();
    const { container, qc } = renderToaster(Comp);
    qc.setQueryData(["notif-list", "715", "purchases"], [OLD_ROW]);

    fire("purchase_notified", {
      __account_id: "715",
      purchase_notified: { notif_id: "7151", fan_id: 783, message_id: 9, amount_cents: 500, created_at: RECENT_OF_TS, name: "Away" },
    });

    expect(container.querySelector("[data-testid$=notif-toast]")).not.toBeNull();
    expect(mockPlayAlertOnce.mock.calls).toEqual([["715:7151", "s3", SALE_SOUND_FRESH_MS]]);
    expect(readNotifHistory()["715"]?.map((e) => e.id)).toEqual(["7151"]);
    expect(qc.getQueryData<{ id: unknown }[]>(["notif-list", "715", "purchases"])?.map((r) => String(r.id)))
      .toEqual(["7151", "1"]);
  });

  it("a Creator outside the chatter's model group: no toast, no sound, still recorded", async () => {
    mockAccountId = "716";
    mockActive = active("716", "717");
    mockSettings = SALE_ON;
    setModelGroup("716");
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fire("toasts", { __account_id: "717", toasts: [{ id: 7171, type: "tip", text: "tipped you $7", data: { relatedUser: { id: 784 } } }] });
    fire("purchase_notified", {
      __account_id: "717",
      purchase_notified: { notif_id: "7172", fan_id: 784, message_id: 9, amount_cents: 500, created_at: RECENT_OF_TS, name: "Hidden" },
    });

    expect(container.querySelector("[data-testid$=notif-toast]")).toBeNull();
    expect(mockPlayAlertOnce).not.toHaveBeenCalled();
    expect(readNotifHistory()["717"]?.map((e) => e.id).sort()).toEqual(["7171", "7172"]);
  });

  it("a DM on the other Creator: no pop-up", async () => {
    mockAccountId = "718";
    mockActive = active("718", "719");
    mockSettings = settingsWith({ toastMessage: true, bubbleMessage: false });
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fire("api2_chat_message", {
      __account_id: "719",
      api2_chat_message: { createdAt: nowIso(), id: 7191, text: "dm on the other creator", fromUser: { id: 785, name: "Other" } },
    });

    expect(findToastByText(container, "dm on the other creator")).toBeNull();
    expect(container.querySelector("[data-testid$=notif-toast]")).toBeNull();
  });
});

describe("NotificationToaster — money alert gate (real model group + split inbox, no fan list)", () => {
  const SALE_ON: NotifSettings = { ...DEFAULT_NOTIF_SETTINGS, enabled: true, osPing: false,
    toast: { ...DEFAULT_NOTIF_SETTINGS.toast, tip: true, purchases: true },
    sounds: { ...DEFAULT_NOTIF_SETTINGS.sounds, sale: { on: true, sound: "s3" } } };
  const active = (...ids: string[]) => ids.map((id) => ({ id, platform: "onlyfans" as const, has_session: true }));
  const tip = (aid: string, id: number, user: object) =>
    fire("toasts", { __account_id: aid, toasts: [{ id, type: "tip", text: `tip ${id}`, createdAt: nowIso(), data: { relatedUser: user } }] });
  const buy = (aid: string, notif: string, fan: number) => fire("purchase_notified", {
    __account_id: aid, purchase_notified: { notif_id: notif, fan_id: fan, message_id: 9, amount_cents: 500, created_at: nowIso(), name: "Buyer" },
  });
  const salePush = (aid: string, notif: string, fan: number) => {
    let took: boolean | undefined;
    act(() => { took = pushNotice?.({ v: 1, tag: `${aid}:${notif}`, title: "Buyer", body: "Unlocked your PPV — $5", type: "purchases",
      account_id: aid, href: `/messages-pro/${aid}/${fan}?refresh=media&fanTab=Buyer` }); });
    return took;
  };
  const panels = (c: HTMLElement) => c.querySelectorAll("[data-testid$=notif-toast]").length;

  beforeEach(() => {
    mockAccountId = "720";
    mockActive = active("720", "721");
    mockSettings = SALE_ON;
    mockPicked = () => { throw new Error("money must not read the registered inbox gate"); };
  });

  it("(a) model group excludes B → no toast, no sound, recorded", async () => {
    setModelGroup("720");
    const { container } = renderToaster(await loadComponent());
    tip("721", 7211, { id: 790 });
    buy("721", "7212", 790);
    expect(panels(container)).toBe(0);
    expect(mockPlayAlertOnce).not.toHaveBeenCalled();
    expect(readNotifHistory()["721"]?.map((e) => e.id).sort()).toEqual(["7211", "7212"]);
  });

  it("(a) a model group on a phone does not apply, as in the top bar", async () => {
    mockDesktop = false;
    setModelGroup("720");
    const { container } = renderToaster(await loadComponent());
    buy("721", "7213", 790);
    expect(panels(container)).toBe(1);
  });

  it("(b) group includes B, window scoped to A, no fan list → toast + sound", async () => {
    setModelGroup("720", "721");
    const { container } = renderToaster(await loadComponent());
    tip("721", 7221, { id: 790 });
    expect(findToastByText(container, "tip 7221")).not.toBeNull();
    expect(mockPlayAlertOnce.mock.calls).toEqual([["721:7221", "s3", SALE_SOUND_FRESH_MS]]);
  });

  it("(c) @username-only tip on B: fan outside the picked split → no pop; inside → pop", async () => {
    setInboxPicks({ "721": 1 });
    const { container, qc } = renderToaster(await loadComponent());
    qc.setQueryData(["split-inbox", "721"], splitOf("721"));
    mockRelayGet.mockImplementation(async (path: string) =>
      path.endsWith("/out") ? { id: 791, username: "out" } : { id: 790, username: "in" });
    tip("721", 7231, { username: "out" });
    tip("721", 7232, { username: "in" });
    await waitFor(() => expect(findToastByText(container, "tip 7232")).not.toBeNull());
    await waitFor(() => expect(readNotifHistory()["721"]?.find((e) => e.id === "7231")?.user.id).toBe(791));
    expect(findToastByText(container, "tip 7231")).toBeNull();
    expect(mockPlayAlertOnce.mock.calls).toEqual([["721:7232", "s3", SALE_SOUND_FRESH_MS]]);
  });

  it("(c) a Creator's split is read only when its money arrives, not at load", async () => {
    setInboxPicks({ "721": 1 });
    const splitReads = () => mockRelayGet.mock.calls.filter(([path]) => String(path).startsWith("/admin/split-inbox"));
    mockRelayGet.mockImplementation(async (path: string) => {
      if (path.startsWith("/admin/split-inbox")) return splitOf("721");
      throw new Error(`unmocked GET ${path}`);
    });
    const { container } = renderToaster(await loadComponent());
    expect(splitReads()).toHaveLength(0);
    buy("721", "7241", 791);
    buy("721", "7242", 790);
    await waitFor(() => expect(panels(container)).toBe(1));
    expect(splitReads().map(([path]) => path)).toEqual(["/admin/split-inbox?account_id=721"]);
    expect(mockPlayAlertOnce.mock.calls).toEqual([["721:7242", "s3", SALE_SOUND_FRESH_MS]]);
  });

  it.each([["A", "720", 0], ["B", "721", 1]])(
    "(r2-1) a money entry whose fan stays unknown, in a window scoped to %s → pops only in B's own window, recorded either way", async (_l, scope, shown) => {
      mockAccountId = scope;
      mockPicked = () => true;
      mockRelayGet.mockImplementation(async (path: string) => { throw new Error(`lookup fails: ${path}`); });
      const { container } = renderToaster(await loadComponent());
      tip("721", 7301, { username: "ghost" });
      await waitFor(() => expect(mockRelayGet).toHaveBeenCalledWith(expect.stringContaining("/users/ghost"), expect.anything()));
      await new Promise((r) => setTimeout(r, 0));
      tip("721", 7302, { name: "Anon" });
      expect(panels(container)).toBe(shown * 2);
      expect(mockPlayAlertOnce).toHaveBeenCalledTimes(shown * 2);
      expect(readNotifHistory()["721"]?.map((e) => e.id).sort()).toEqual(["7301", "7302"]);
    });

  it("(r2-2) bound by the server to group 1 on B, no saved pick: a @username tip from a group-2 fan → nothing; group-1 fan → one toast; no split read at load", async () => {
    const splitReads = () => mockRelayGet.mock.calls.filter(([path]) => String(path).startsWith("/admin/split-inbox"));
    mockRelayGet.mockImplementation(async (path: string) => {
      if (path.startsWith("/admin/split-inbox")) return { ...splitOf("721"), my_group: 1 };
      return path.endsWith("/out") ? { id: 791, username: "out" } : { id: 790, username: "in" };
    });
    const { container } = renderToaster(await loadComponent());
    expect(splitReads()).toHaveLength(0);
    tip("721", 7311, { username: "out" });
    tip("721", 7312, { username: "in" });
    await waitFor(() => expect(findToastByText(container, "tip 7312")).not.toBeNull());
    await waitFor(() => expect(readNotifHistory()["721"]?.find((e) => e.id === "7311")?.user.id).toBe(791));
    expect(findToastByText(container, "tip 7311")).toBeNull();
    expect(mockPlayAlertOnce.mock.calls).toEqual([["721:7312", "s3", SALE_SOUND_FRESH_MS]]);
    expect(splitReads().map(([path]) => path)).toEqual(["/admin/split-inbox?account_id=721"]);
  });

  it("(r2-2) a fan id the server sent keeps today's path: no split read without a saved pick", async () => {
    const { container } = renderToaster(await loadComponent());
    buy("721", "7321", 791);
    tip("721", 7322, { id: 791 });
    expect(panels(container)).toBe(2);
    expect(mockRelayGet).not.toHaveBeenCalled();
  });

  it("shows cached Inbox N on purchase and tip toasts with zero extra relay reads", async () => {
    const { container, qc } = renderToaster(await loadComponent());
    qc.setQueryData(["split-inbox", "721"], splitOf("721"));
    buy("721", "7323", 791);
    tip("721", 7324, { id: 790 });
    expect(panels(container)).toBe(2);
    expect(within(container).getByText("Inbox 2")).toHaveAttribute("data-inbox-group", "2");
    expect(within(container).getByText("Inbox 1")).toHaveAttribute("data-inbox-group", "1");
    expect(mockRelayGet).not.toHaveBeenCalled();
  });

  const toastRows = async () => {
    const rows: Array<{ kind: string; meta?: Record<string, unknown> }> = [];
    const off = (await import("@/lib/perfLog")).perfLogSubscribe((e) => { rows.push(e as (typeof rows)[number]); });
    return { off, got: () => rows.filter((r) => r.kind === "purchase.toast").map((r) => [r.meta?.outcome, r.meta?.why, r.meta?.source]) };
  };

  it("(d) one sale on B on both lanes → one toast, one sound, one purchase.toast row", async () => {
    const { container } = renderToaster(await loadComponent());
    const t = await toastRows();
    try {
      fire("toasts", { __account_id: "721", toasts: [{ id: 7251, type: "purchases", text: "Unlocked your PPV — $5", createdAt: nowIso(),
        data: { relatedUser: { id: 790, name: "Buyer" } } }] });
      expect(t.got()).toEqual([]);
      fire("purchase_notified", { __account_id: "721",
        purchase_notified: { notif_id: "7251", fan_id: 790, amount_cents: 500, created_at: nowIso(), name: "Buyer", source: "live" } });
      expect(panels(container)).toBe(1);
      expect(mockPlayAlertOnce.mock.calls).toEqual([["721:7251", "s3", SALE_SOUND_FRESH_MS]]);
      expect(t.got()).toEqual([["toast", undefined, "live"]]);
    } finally {
      t.off();
    }
  });

  it("push toasted, then the model group drops B before the frame → the row keeps toast, not rail / inbox", async () => {
    const { container } = renderToaster(await loadComponent());
    const t = await toastRows();
    const { MODEL_GROUP_EVENT } = await import("@/lib/modelGroups");
    try {
      expect(salePush("721", "7252", 790)).toBe(true);
      expect(panels(container)).toBe(1);
      act(() => {
        setModelGroup("720");
        window.dispatchEvent(new Event(MODEL_GROUP_EVENT));
      });
      buy("721", "7253", 790);
      buy("721", "7252", 790);
      await waitFor(() => expect(t.got()).toEqual([["rail", "inbox", "poll"], ["toast", undefined, "poll"]]));
    } finally {
      t.off();
    }
  });

  it.each([["push first", true], ["live first", false]])("%s: a sale on B in a window scoped to A → one toast, one sound, push handled",
    async (_label, pushFirst) => {
      const { container } = renderToaster(await loadComponent());
      const took = pushFirst ? salePush("721", "7261", 790) : (buy("721", "7261", 790), salePush("721", "7261", 790));
      if (pushFirst) {
        expect(panels(container)).toBe(1);
        buy("721", "7261", 790);
      }
      expect(took).toBe(true);
      expect(panels(container)).toBe(1);
      expect(mockPlayAlertOnce.mock.calls).toEqual([["721:7261", "s3", SALE_SOUND_FRESH_MS]]);
    });

  it("a push for B outside the model group is claimed in the page and shows nothing", async () => {
    setModelGroup("720");
    const { container } = renderToaster(await loadComponent());
    expect(salePush("721", "7271", 790)).toBe(true);
    buy("721", "7271", 790);
    expect(panels(container)).toBe(0);
    expect(mockPlayAlertOnce).not.toHaveBeenCalled();
  });

  describe("a new-sub push for B in a window scoped to A: taken only when it can show", () => {
    const subPush = (id: string, extra: object) => {
      let took: boolean | undefined;
      act(() => { took = pushNotice?.({ v: 1, tag: `721:${id}`, title: "Newbie", body: "subscribed to your profile!", type: "subscribed",
        account_id: "721", at: Date.now(), ...extra }); });
      return took;
    };
    const href = "/messages-pro/721/790?fanTab=Newbie";
    const subFrame = (id: number) => fire("toasts", { __account_id: "721", toasts: [{ id, type: "subscribed", subType: "new_subscriber",
      text: "subscribed to your profile!", createdAt: nowIso(), data: { relatedUser: { id: 790, name: "Newbie" } } }] });
    beforeEach(() => { mockSettings = { ...SALE_ON, toast: { ...SALE_ON.toast, subscribed: true } }; });

    it("new sub, fan known → taken, one toast; its stream frame after adds no second toast, no sale sound", async () => {
      const { container } = renderToaster(await loadComponent());
      expect(subPush("7401", { sub: 1, href })).toBe(true);
      expect(panels(container)).toBe(1);
      subFrame(7401);
      expect(panels(container)).toBe(1);
      expect(mockPlayAlertOnce).not.toHaveBeenCalled();
    });

    it.each([
      ["a renewal (no sub mark)", { href }],
      ["a new sub with no fan id (the split cannot be checked)", { sub: 1 }],
    ])("%s → not taken: the service worker shows it, as today", async (_l, extra) => {
      const { container } = renderToaster(await loadComponent());
      expect(subPush("7402", extra)).toBe(false);
      expect(panels(container)).toBe(0);
    });

    it("new sub outside the chatter's model group → claimed and hidden, like a sale", async () => {
      setModelGroup("720");
      const { container } = renderToaster(await loadComponent());
      expect(subPush("7403", { sub: 1, href })).toBe(true);
      expect(panels(container)).toBe(0);
    });
  });

  it.each([["another window's", "720"], ["its own scoped window's", "722"]])(
    "(e) a Creator not in the active set, in %s view → no toast, no sound, no history row", async (_label, scope) => {
      mockAccountId = scope;
      const { container } = renderToaster(await loadComponent());
      tip("722", 7281, { id: 790 });
      buy("722", "7282", 790);
      expect(panels(container)).toBe(0);
      expect(mockPlayAlertOnce).not.toHaveBeenCalled();
      expect(readNotifHistory()["722"] ?? []).toEqual([]);
    });
});

describe("NotificationToaster — per-platform switches", () => {
  const tip = (aid: string, id: number) => fire("toasts", {
    __account_id: aid,
    toasts: [{ id, type: "tip", text: "tipped you $10", data: { relatedUser: { id: 781, name: "Plat" } } }],
  });

  it("a platform switched off pings nothing for its accounts, history still recorded", async () => {
    mockAccountId = null;
    mockActive = [
      { id: "710", platform: "fansly", has_session: true },
      { id: "711", platform: null, has_session: true },
    ];
    mockSettings = { ...DEFAULT_NOTIF_SETTINGS, osPing: false, platforms: { onlyfans: true, fansly: false, fanvue: false, privacy: true, loyalfans: true } };
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    tip("710", 7101);
    expect(container.querySelector("[data-testid$=notif-toast]")).toBeNull();
    expect(readNotifHistory()["710"]?.length).toBe(1);

    tip("711", 7111);
    expect(container.querySelector("[data-testid$=notif-toast]")).not.toBeNull();
  });

  it("OnlyFans switched off mutes an account with no platform set", async () => {
    mockAccountId = null;
    mockActive = [{ id: "712", has_session: true }];
    mockSettings = { ...DEFAULT_NOTIF_SETTINGS, osPing: false, platforms: { onlyfans: false, fansly: true, fanvue: false, privacy: true, loyalfans: true } };
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    tip("712", 7121);
    expect(container.querySelector("[data-testid$=notif-toast]")).toBeNull();
    expect(readNotifHistory()["712"]?.length).toBe(1);
  });

  it("OnlyFans switched off mutes an in-scope account missing from the active list", async () => {
    mockAccountId = "713";
    mockActive = [];
    mockSettings = { ...DEFAULT_NOTIF_SETTINGS, osPing: false, platforms: { onlyfans: false, fansly: true, fanvue: false, privacy: true, loyalfans: true } };
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    tip("713", 7131);
    expect(container.querySelector("[data-testid$=notif-toast]")).toBeNull();
    expect(readNotifHistory()["713"]?.length).toBe(1);
  });
});

// The ping must carry OF's real notif id verbatim: the rail/bell dedupe on it, so a prefixed id double-lists the sale.
describe("NotificationToaster — purchase_notified PPV unlock", () => {
  function settingsForPurchases(on: boolean): NotifSettings {
    return {
      ...DEFAULT_NOTIF_SETTINGS,
      enabled: true,
      osPing: false,
      toast: { ...DEFAULT_NOTIF_SETTINGS.toast, purchases: on },
      bubble: { ...DEFAULT_NOTIF_SETTINGS.bubble, purchases: false },
    };
  }

  function fireBuy(aid: string, p: Record<string, unknown>) {
    fire("purchase_notified", { __account_id: aid, purchase_notified: p });
  }

  const unlock = (over: Record<string, unknown> = {}) => ({
    notif_id: "117301756206",
    fan_id: 4242,
    message_id: 10491720677794,
    amount_cents: 820,
    created_at: RECENT_OF_TS,
    name: "Daniel",
    ...over,
  });

  it("PPV unlock → money toast with the dollar amount + ?refresh=media href", async () => {
    mockAccountId = "400";
    mockSettings = settingsForPurchases(true);
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fireBuy("400", unlock());

    expect(findToastByText(container, "Unlocked your PPV — $8.20")).not.toBeNull();
    const a = container.querySelector<HTMLAnchorElement>('a[href*="4242"]');
    expect(a!.getAttribute("href")).toBe("/messages-pro/400/4242?refresh=media&fanTab=Daniel");
  });

  it("history id is OF's notification id verbatim, so the feed row dedupes", async () => {
    mockAccountId = "401";
    mockSettings = settingsForPurchases(true);
    const Comp = await loadComponent();
    renderToaster(Comp);

    fireBuy("401", unlock({ notif_id: "117301756206" }));

    const [row] = readNotifHistory()["401"] ?? [];
    expect(row?.id).toBe("117301756206");
    expect(row?.typeKey).toBe("purchases");
    expect(row?.createdAt).toBe(RECENT_OF_TS_UTC);
    expect(row?.user?.name).toBe("Daniel");
  });

  it("history is mirrored even with the purchases toast muted (rail must not go deaf)", async () => {
    mockAccountId = "402";
    mockSettings = settingsForPurchases(false);
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fireBuy("402", unlock({ notif_id: "222" }));

    expect(findToastByText(container, "Unlocked your PPV — $8.20")).toBeNull();
    expect(readNotifHistory()["402"]?.length).toBe(1);
  });

  it("a re-announce of the same notification is deduped", async () => {
    mockAccountId = "403";
    mockSettings = settingsForPurchases(true);
    const Comp = await loadComponent();
    renderToaster(Comp);

    fireBuy("403", unlock({ notif_id: "333" }));
    fireBuy("403", unlock({ notif_id: "333" }));

    expect(readNotifHistory()["403"]?.length).toBe(1);
  });

  it("two different purchases by the same fan both land", async () => {
    mockAccountId = "404";
    mockSettings = settingsForPurchases(true);
    const Comp = await loadComponent();
    renderToaster(Comp);

    fireBuy("404", unlock({ notif_id: "444", fan_id: 90 }));
    fireBuy("404", unlock({ notif_id: "445", fan_id: 90, amount_cents: 1500 }));

    expect(readNotifHistory()["404"]?.length).toBe(2);
  });

  it("an out-of-scope account never pings", async () => {
    mockAccountId = "405";
    mockSettings = settingsForPurchases(true);
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fireBuy("999", unlock({ notif_id: "555" }));

    expect(container.querySelector("[data-testid$=notif-toast]")).toBeNull();
    expect(readNotifHistory()["999"]).toBeUndefined();
  });

  it.each([
    ["9 min old (inside the server pop-up window) toasts and plays the sale sound", "407", 540, true],
    ["31 min old toasts without the sound", "408", 1860, false],
  ] as const)("%s", async (_l, aid, ageS, sound) => {
    mockAccountId = aid;
    const base = settingsForPurchases(true);
    mockSettings = { ...base, sounds: { ...base.sounds, sale: { on: true, sound: "s12" } } };
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fireBuy(aid, unlock({ notif_id: `9${aid}`, created_at: new Date(Date.now() - ageS * 1000).toISOString() }));

    expect(findToastByText(container, "Unlocked your PPV — $8.20")).not.toBeNull();
    expect(mockPlayAlertOnce.mock.calls).toEqual(sound ? [[`${aid}:9${aid}`, "s12", SALE_SOUND_FRESH_MS]] : []);
  });

  it("a payload with no notification id is ignored — it could not dedupe", async () => {
    mockAccountId = "406";
    mockSettings = settingsForPurchases(true);
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);

    fireBuy("406", unlock({ notif_id: undefined }));

    expect(container.querySelector("[data-testid$=notif-toast]")).toBeNull();
    expect(readNotifHistory()["406"]).toBeUndefined();
  });
});


describe("NotificationToaster — a sale in the first seconds after the window opens", () => {
  const SALE_ON = (): NotifSettings => ({ ...settingsWith({ toastMessage: true, bubbleMessage: false }),
    sounds: { ...DEFAULT_NOTIF_SETTINGS.sounds, sale: { on: true, sound: "s3" as const } } });
  const ppv = () => ({ __account_id: "100", __st: Date.now(), purchase_notified: { notif_id: "16001", fan_id: 791, amount_cents: 500, created_at: nowIso(), name: "Early" } });
  const tip = () => ({ __account_id: "100", __st: Date.now(), toasts: [{ id: 16002, type: "tip", text: "tipped you $16", data: { relatedUser: { id: 792, name: "Early" } } }] });
  const chatTip = () => ({ __account_id: "100", __st: Date.now(), api2_chat_message: { createdAt: nowIso(), id: 16003, text: "", isTip: true, price: 10, tipAmount: 10, fromUser: { id: 793, name: "ChatTipper" } } });
  const pushed = { v: 1, tag: "100:16004", title: "Pushed", body: "Unlocked your PPV — $7", type: "purchases", account_id: "100", href: "/messages-pro/100/794?refresh=media&fanTab=Pushed" };
  const LISTENED = ["toasts", "purchase_notified", "api2_chat_message", "chat_bumped", "chat_responded"];

  async function openedWindow() {
    mockSettings = SALE_ON();
    const Comp = await loadComponent({ realDeferred: true });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    vi.stubGlobal("requestIdleCallback", undefined);
    const view = renderToaster(Comp);
    act(() => { vi.advanceTimersByTime(200); });
    return view;
  }
  const offerPush = (raw: unknown) => {
    if (!pushNotice) throw new Error("no push-notice listener");
    let took = false;
    act(() => { took = pushNotice!(raw); });
    return took;
  };
  const cards = (c: HTMLElement) => c.querySelectorAll("[data-testid$=notif-toast]").length;

  it("purchase_notified 200 ms after mount → toast + sale sound", async () => {
    const { container } = await openedWindow();
    fire("purchase_notified", ppv());
    expect(cards(container)).toBe(1);
    expect(mockPlayAlertOnce.mock.calls).toEqual([["100:16001", "s3", SALE_SOUND_FRESH_MS]]);
  });

  it("an OnlyFans toasts tip 200 ms after mount → toast + sale sound", async () => {
    const { container } = await openedWindow();
    fire("toasts", tip());
    expect(findToastByText(container, "tipped you $16")).not.toBeNull();
    expect(mockPlayAlertOnce.mock.calls).toEqual([["100:16002", "s3", SALE_SOUND_FRESH_MS]]);
  });

  it("a chat tip 200 ms after mount → toast + sale sound", async () => {
    const { container } = await openedWindow();
    fire("api2_chat_message", chatTip());
    expect(cards(container)).toBe(1);
    expect(mockPlayAlertOnce.mock.calls).toEqual([["100:m16003", "s3", SALE_SOUND_FRESH_MS]]);
  });

  it("a pushed sale 200 ms after mount → taken, one toast", async () => {
    const { container } = await openedWindow();
    expect(offerPush(pushed)).toBe(true);
    expect(findToastByText(container, "Unlocked your PPV")).not.toBeNull();
    expect(cards(container)).toBe(1);
  });

  it("the deferred mount completing neither re-handles nor double-listens", async () => {
    const { container } = await openedWindow();
    fire("purchase_notified", ppv());
    fire("toasts", tip());
    fire("api2_chat_message", chatTip());
    offerPush(pushed);
    const sizes = () => LISTENED.map((t) => handlers.get(t)?.size ?? 0);
    const early = sizes();
    expect(early.every((n) => n > 0)).toBe(true);
    act(() => { vi.advanceTimersByTime(2_000); });
    expect(sizes()).toEqual(early);
    fire("purchase_notified", ppv());
    fire("toasts", tip());
    fire("api2_chat_message", chatTip());
    offerPush(pushed);
    expect(cards(container)).toBe(4);
    expect(mockPlayAlertOnce).toHaveBeenCalledTimes(3);
  });
});

describe("NotificationToaster — the clock-in reminder", () => {
  const REMINDER = {
    shift_id: 3, occurrence_start: "2026-10-14T15:00:00Z", occurrence_end: "2026-10-14T19:00:00Z",
    tz: "UTC", account_id: "1000001",
  };
  const TEXT = "Your shift on creator_one has started.";
  let reminder: typeof REMINDER | null;
  let clockReason: string | null;

  beforeEach(() => {
    mockSession = { user: null, chatter: { chatter_id: "c-1", username: "chatter_one" } };
    reminder = REMINDER;
    clockReason = null;
    mockRelayPost = vi.fn(async (path: string) => {
      if (path !== "/admin/shifts/clock-in") throw new Error(`unmocked POST ${path}`);
      return { clock_event_id: 9, employee_id: 41, account_id: null, shift_id: 3,
               in_utc: "2026-10-14T15:01:00Z", out_utc: null, close_reason: null };
    });
    mockRelayGet = vi.fn(async (path: string) => {
      if (path === "/admin/shifts/clock-status") {
        return { can_clock: true, reason: clockReason, open: null, last_closed: null,
                 auto_clock_out_minutes: 10, server_now: "2026-10-14T15:01:00Z" };
      }
      if (path !== "/admin/shifts/me") throw new Error(`unmocked GET ${path}`);
      return {
        accounts: [{ account_id: "1000001", display_name: "creator_one", time_tracking_enabled: true,
                     clock_in_reminder: true }],
        occurrences: [REMINDER], open_clocks: [], reminder,
      };
    });
  });

  async function renderReminder() {
    const Comp = await loadComponent();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0, staleTime: 0 } } });
    const utils = render(<QueryClientProvider client={qc}><Comp /></QueryClientProvider>);
    const poll = () => act(async () => { await qc.refetchQueries({ queryKey: ["shifts", "me"] }); });
    return { ...utils, poll };
  }

  it("a chatter gets one toast per occurrence, across polls and a reload", async () => {
    const { poll, unmount } = await renderReminder();
    expect(await screen.findByText(TEXT)).toBeInTheDocument();
    await poll();
    await poll();
    expect(screen.getAllByText(TEXT)).toHaveLength(1);
    expect(mockRelayGet.mock.calls.filter(([p]) => p === "/admin/shifts/me").length).toBeGreaterThanOrEqual(3);

    unmount();
    const before = mockRelayGet.mock.calls.length;
    const again = await renderReminder();
    await again.poll();
    await waitFor(() => expect(mockRelayGet.mock.calls.length).toBeGreaterThan(before));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(screen.queryByText(TEXT)).toBeNull();

    reminder = { ...REMINDER, occurrence_start: "2026-10-15T15:00:00Z", occurrence_end: "2026-10-15T19:00:00Z" };
    await again.poll();
    expect(await screen.findByText(TEXT)).toBeInTheDocument();
  });

  it("two chatters sharing a browser are each reminded of the same occurrence", async () => {
    const first = await renderReminder();
    expect(await screen.findByText(TEXT)).toBeInTheDocument();
    first.unmount();

    mockSession = { user: null, chatter: { chatter_id: "c-2", username: "chatter_two" } };
    await renderReminder();
    expect(await screen.findByText(TEXT)).toBeInTheDocument();
  });

  it("its Clock in action clocks in at once on the agency-wide clock and says so", async () => {
    await renderReminder();
    await screen.findByText(TEXT);
    await waitFor(() => expect(mockRelayGet).toHaveBeenCalledWith("/admin/shifts/clock-status"));
    fireEvent.click(screen.getByRole("button", { name: "Clock in" }));
    expect(await screen.findByText("Clock in successful")).toBeInTheDocument();
    expect(mockRelayPost.mock.calls).toEqual([["/admin/shifts/clock-in", {}]]);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByText(TEXT)).toBeNull();
  });

  it("its Clock in action opens the clock dialog for a chatter in two Agencies", async () => {
    clockReason = "pick_creator";
    await renderReminder();
    await screen.findByText(TEXT);
    await waitFor(() => expect(mockRelayGet).toHaveBeenCalledWith("/admin/shifts/clock-status"));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    fireEvent.click(screen.getByRole("button", { name: "Clock in" }));
    expect(await screen.findByRole("dialog", { name: "Clock in and out" })).toBeInTheDocument();
    expect(mockRelayPost).not.toHaveBeenCalled();
  });

  it("no reminder from the Relay, no toast", async () => {
    reminder = null;
    const { poll } = await renderReminder();
    await poll();
    expect(mockRelayGet).toHaveBeenCalledWith("/admin/shifts/me");
    expect(screen.queryByText(TEXT)).toBeNull();
  });

  it("an owner session never reads the chatter's shifts", async () => {
    mockSession = { user: { user_id: "owner-1" }, chatter: { username: "chatter_one" } };
    await renderReminder();
    await act(async () => { await Promise.resolve(); });
    expect(mockRelayGet).not.toHaveBeenCalled();
    expect(screen.queryByText(TEXT)).toBeNull();
  });
});

describe("NotificationToaster — platform switcher", () => {
  it("an OnlyFans DM still toasts while the shell is in Fansly mode", async () => {
    mockAccountId = null;
    mockSettings = settingsWith({ toastMessage: true, bubbleMessage: false });
    window.localStorage.setItem("chatterly:platform", "fansly");
    mockRelayGet = vi.fn(async (path: string) => {
      if (path === "/admin/accounts") {
        return {
          active_account_id: null,
          accounts: [
            { id: "of-200", nickname: "OF model", has_session: true, platform: "onlyfans" },
            { id: "fy-200", nickname: "Fansly model", has_session: true, platform: "fansly" },
          ],
        };
      }
      throw new Error(`unmocked GET ${path}`);
    });
    const Comp = await loadComponent({ realAccounts: true });
    const { container } = renderToaster(Comp);

    await waitFor(() => {
      fire("api2_chat_message", {
        __account_id: "of-200",
        api2_chat_message: { createdAt: nowIso(), id: 2001, text: "of dm in fansly mode", fromUser: { id: 790, name: "OfFan" } },
      });
      expect(findToastByText(container, "of dm in fansly mode")).not.toBeNull();
    });
  });
});

describe("NotificationToaster — Web Push", () => {
  const dm = (id: number, text: string) => ({
    __account_id: "900",
    api2_chat_message: { createdAt: nowIso(), id, text, fromUser: { id: 777, name: "Pushy" } },
  });
  const notice = (id: number, text: string) => ({
    v: 1, tag: `900:m${id}`, title: "Pushy", body: text,
    href: "/messages-pro/900/777?fanTab=Pushy", type: "message", account_id: "900",
  });
  const count = (c: HTMLElement, text: string) =>
    Array.from(c.querySelectorAll("[data-testid$=notif-toast]")).filter((d) => d.textContent?.includes(text)).length;

  beforeEach(() => {
    mockAccountId = "900";
    mockSettings = { ...settingsWith({ toastMessage: true, bubbleMessage: false }), osPing: true };
    window.localStorage.setItem("chatterly:notif-settings:v1", JSON.stringify(mockSettings));
  });

  it.each([
    [false, 1],
    [true, 0],
  ])("unfocused tab, push live=%s → in-page OS pings: %i", async (live, pings) => {
    mockPushLive = live;
    const focus = vi.spyOn(document, "hasFocus").mockReturnValue(false);
    try {
      const Comp = await loadComponent();
      const { container } = renderToaster(Comp);
      fire("api2_chat_message", dm(9001, "ping me"));
      expect(count(container, "ping me")).toBe(1);
      expect(mockOsNotify).toHaveBeenCalledTimes(pings);
    } finally {
      focus.mockRestore();
    }
  });

  function offer(raw: unknown): boolean {
    if (!pushNotice) throw new Error("no push-notice listener");
    let took = false;
    act(() => { took = pushNotice!(raw); });
    return took;
  }

  it("the SW's push-notice after the lane's frame → one toast, still acked (no OS notification)", async () => {
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);
    fire("api2_chat_message", dm(9002, "lane first"));
    expect(offer(notice(9002, "lane first"))).toBe(true);
    expect(count(container, "lane first")).toBe(1);
  });

  it("the push-notice before a sale's frame (idle mode's replay) → one toast; the frame still plays the sale sound, keyed once", async () => {
    mockSettings = { ...mockSettings, sounds: { ...mockSettings.sounds, sale: { on: true, sound: "s12" } } };
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);
    const ppv = { v: 1, tag: "900:9060", title: "Buyer", body: "Unlocked your PPV — $5", type: "purchases", account_id: "900", href: "/messages-pro/900/778?refresh=media&fanTab=Buyer" };
    expect(offer(ppv)).toBe(true);
    expect(mockPlayAlertOnce).not.toHaveBeenCalled();
    const buy = { __account_id: "900", purchase_notified: { notif_id: "9060", fan_id: 778, amount_cents: 500, name: "Buyer" } };
    fire("purchase_notified", buy);
    fire("purchase_notified", buy);
    expect(count(container, "Unlocked your PPV")).toBe(1);
    expect(mockPlayAlertOnce.mock.calls).toEqual([["900:9060", "s12", SALE_SOUND_FRESH_MS]]);
  });

  it("sale sound ignores a replayed old purchase and plays a fresh purchase once", async () => {
    mockSettings = { ...mockSettings, sounds: { ...mockSettings.sounds, sale: { on: true, sound: "s12" } } };
    renderToaster(await loadComponent());
    const buy = (notif_id: string, created_at: string) => ({
      __account_id: "900", purchase_notified: { notif_id, fan_id: 778, amount_cents: 500, created_at },
    });
    fire("purchase_notified", buy("9061", new Date(Date.now() - 45 * 60_000).toISOString()));
    expect(mockPlayAlertOnce).not.toHaveBeenCalled();
    const fresh = buy("9062", new Date().toISOString());
    fire("purchase_notified", fresh);
    fire("purchase_notified", fresh);
    expect(mockPlayAlertOnce.mock.calls).toEqual([["900:9062", "s12", SALE_SOUND_FRESH_MS]]);
  });

  it("sale sound: a tip plays it, a DM does not", async () => {
    mockSettings = { ...mockSettings, sounds: { ...mockSettings.sounds, sale: { on: true, sound: "s3" } } };
    const Comp = await loadComponent();
    renderToaster(Comp);
    fire("api2_chat_message", dm(9070, "just a dm"));
    expect(mockPlayAlertOnce).not.toHaveBeenCalled();
    fire("toasts", { __account_id: "900", toasts: [{ id: 9071, type: "tip", text: "tipped you $10", data: { relatedUser: { id: 779, name: "Tipper" } } }] });
    expect(mockPlayAlertOnce.mock.calls).toEqual([["900:9071", "s3", SALE_SOUND_FRESH_MS]]);
  });

  it("sale sound off by the master switch → silent tip", async () => {
    mockSettings = { ...mockSettings, enabled: false, sounds: { ...mockSettings.sounds, sale: { on: true, sound: "s3" } } };
    const Comp = await loadComponent();
    renderToaster(Comp);
    fire("toasts", { __account_id: "900", toasts: [{ id: 9072, type: "tip", text: "tipped you $10", data: { relatedUser: { id: 779, name: "Tipper" } } }] });
    expect(mockPlayAlertOnce).not.toHaveBeenCalled();
  });

  it("the push-notice before the lane's frame → the bell's history row is the lane's (avatar, username, OF's time), not the push's", async () => {
    const Comp = await loadComponent();
    renderToaster(Comp);
    expect(offer(notice(9005, "rich row"))).toBe(true);
    expect(readNotifHistory()["900"] ?? []).toEqual([]);
    fire("api2_chat_message", {
      __account_id: "900",
      api2_chat_message: {
        id: 9005, text: "rich row", createdAt: RECENT_OF_TS,
        fromUser: { id: 777, name: "Pushy", username: "pushy_u", avatar: "https://cdn.example/a.jpg" },
      },
    });
    const rows = readNotifHistory()["900"] ?? [];
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({
      id: "m9005",
      user: { id: 777, name: "Pushy", username: "pushy_u", avatar: "https://cdn.example/a.jpg" },
      createdAt: RECENT_OF_TS_UTC,
    });
  });

  it("the push-notice before a money frame → one toast; the frame still seeds the rail's list", async () => {
    const Comp = await loadComponent();
    const { container, qc } = renderToaster(Comp);
    qc.setQueryData(["notif-list", "900", "purchases"], [{ id: 1, type: "purchases", text: "older", createdAt: "2026-01-01T00:00:00.000Z" }]);
    const ppv = { v: 1, tag: "900:9050", title: "Buyer", body: "Unlocked your PPV — $5", type: "purchases", account_id: "900", href: "/messages-pro/900/778?refresh=media&fanTab=Buyer" };
    expect(offer(ppv)).toBe(true);
    fire("purchase_notified", {
      __account_id: "900",
      purchase_notified: { notif_id: "9050", fan_id: 778, amount_cents: 500, name: "Buyer" },
    });
    expect(count(container, "Unlocked your PPV")).toBe(1);
    const list = qc.getQueryData<{ id: unknown }[]>(["notif-list", "900", "purchases"]);
    expect(list?.map((r) => String(r.id))).toEqual(["9050", "1"]);
  });

  it("a notice for a Creator out of this page's scope → no toast, not acked (the worker shows it)", async () => {
    const Comp = await loadComponent();
    const { container } = renderToaster(Comp);
    expect(offer({ ...notice(9004, "elsewhere"), tag: "901:m9004", account_id: "901" })).toBe(false);
    expect(count(container, "elsewhere")).toBe(0);
  });
});

describe("PopNotif on Messages Pro / Focus", () => {
  let openChat: number | undefined;
  let screenOn = true;
  async function loadScreen(): Promise<() => ReactElement> {
    const Toaster = await loadComponent();
    const { useMsgNotif } = await import("@/hooks/useMsgNotif");
    const { MsgNotifSwitch } = await import("@/components/chat/MsgNotifSwitch");
    const { useInboxNotificationPick } = await import("@/hooks/useInboxPickGate");
    const { useQuery } = await import("@tanstack/react-query");
    function Screen({ openFan }: { openFan?: number }) {
      useMsgNotif(useInboxNotificationPick());
      useQuery({ queryKey: ["messages", "100", openFan ?? 0], queryFn: () => new Promise<never>(() => {}), enabled: openFan != null });
      return null;
    }
    return function ScreenWithToaster() {
      return <><Toaster />{screenOn && <><Screen openFan={openChat} /><MsgNotifSwitch /></>}</>;
    };
  }
  const bump = (mid: string, fan = "777") =>
    fire("chat_bumped", { __account_id: "100", chat_bumped: { fan_id: fan, message_id: mid, was_unread: false, created_at: nowIso() } });
  const msg = (mid: number, text: string, fan = 777) => fire("api2_chat_message", {
    __account_id: "100", api2_chat_message: { createdAt: nowIso(), id: mid, text, fromUser: { id: fan, name: "Flinty" } },
  });
  const cards = (c: HTMLElement) => Array.from(c.querySelectorAll<HTMLElement>('[data-testid="msg-notif-toast"]'));
  const plain = (c: HTMLElement) => Array.from(c.querySelectorAll<HTMLElement>('[data-testid="notif-toast"]'));

  beforeEach(() => {
    openChat = undefined;
    screenOn = true;
    mockGroup = null;
    mockActive = [{ id: "100", has_session: true }];
    mockSettings = settingsWith({ toastMessage: false, bubbleMessage: false });
    window.localStorage.setItem("chatterly:notif-settings:v1", JSON.stringify({
      ...DEFAULT_NOTIF_SETTINGS, defaultsRound: 4, pro: { message: true, purchases: true, tip: true, subscribed: true },
    }));
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  });

  describe("on/off invariant: PopNotif never changes the bell channel", () => {
    const fireAny = (type: string, env: unknown) => act(() => { for (const fn of handlers.get(type) ?? []) fn(env); });
    const offerPush = (raw: unknown) => {
      let took: boolean | undefined;
      act(() => { took = pushNotice?.(raw); });
      return took;
    };
    const steps = (at: string): [string, () => unknown][] => [
      ["sale", () => fire("purchase_notified", { __account_id: "100", purchase_notified: { notif_id: "8901", fan_id: 777, amount_cents: 500, created_at: at, name: "Buyer" } })],
      ["PPV toasts frame", () => fire("toasts", { __account_id: "100", toasts: [{ id: 8902, type: "paided_message", text: "bought your PPV", createdAt: at, data: { relatedUser: { id: 778, name: "Payer" } } }] })],
      ["tip chat_bumped", () => fireAny("chat_bumped", { __account_id: "100", chat_bumped: { fan_id: "779", message_id: "8903", was_unread: false, created_at: at, is_tip: true } })],
      ["chat tip", () => fire("api2_chat_message", { __account_id: "100", api2_chat_message: { createdAt: at, id: 8903, text: "", isTip: true, price: 10, tipAmount: 10, fromUser: { id: 779, name: "Tipper" } } })],
      ["tip toasts frame", () => fire("toasts", { __account_id: "100", toasts: [{ id: 8904, type: "tip", text: "tipped you $10", createdAt: at, messageId: 8903, data: { relatedUser: { id: 779, name: "Tipper" } } }] })],
      ["new subscriber", () => fire("toasts", { __account_id: "100", toasts: [{ id: 8905, type: "subscribed", subType: "new_subscriber", text: "subscribed to you", createdAt: at, data: { relatedUser: { id: 780, name: "Newbie" } } }] })],
      ["returning subscriber", () => fire("toasts", { __account_id: "100", toasts: [{ id: 8906, type: "subscribed", subType: "returning_subscriber", text: "came back", createdAt: at, data: { relatedUser: { id: 781, name: "Again" } } }] })],
      ["subscriber with no subtype", () => fire("toasts", { __account_id: "100", toasts: [{ id: 8912, type: "subscribed", text: "joined", createdAt: at, data: { relatedUser: { id: 784, name: "Plain" } } }] })],
      ["Luna new subscriber", () => fire("toasts", { __account_id: "200", toasts: [{ id: 8907, type: "subscribed", subType: "new_subscriber", text: "joined Luna", createdAt: at, data: { relatedUser: { id: 782, name: "LunaFan" } } }] })],
      ["sale push", () => offerPush({ v: 1, tag: "100:8908", title: "Buyer", body: "Unlocked your PPV — $9", type: "purchases", account_id: "100" })],
      ["Luna subscriber push", () => offerPush({ v: 1, tag: "200:8909", title: "Subby", body: "subscribed", type: "subscribed", account_id: "200" })],
      ["tip push", () => offerPush({ v: 1, tag: "100:m8910", title: "Tipper", body: "Tipped you $3", type: "tip", account_id: "100" })],
      ["Luna sale", () => fire("purchase_notified", { __account_id: "200", purchase_notified: { notif_id: "8911", fan_id: 783, amount_cents: 700, created_at: at, name: "LunaBuyer" } })],
    ];

    async function run(on: boolean) {
      window.localStorage.setItem("chatterly:msg-notif:v1", on ? "1" : "0");
      const plain = new Map<string, string>();
      const red = new Map<string, string>();
      const bell: (string | null)[] = [];
      const acks: [string, unknown][] = [];
      const Screen = await loadScreen();
      const { useToastStack } = await import("./toastStore");
      const { NOTIF_ARRIVED_EVENT } = await import("@/lib/notifSettings");
      function Probe() {
        const ts = useToastStack();
        for (const t of ts) (t.msgNotif ? red : plain).set(`${t.accountId}:${t.id}`, t.msgNotif?.creator ?? t.text);
        return null;
      }
      const onArrived = (e: Event) => { bell.push((e as CustomEvent).detail); };
      window.addEventListener(NOTIF_ARRIVED_EVENT, onArrived);
      try {
        renderToaster(() => <><Screen /><Probe /></>);
        for (const [label, step] of steps(nowIso())) {
          const took = step();
          if (typeof took === "boolean") acks.push([label, took]);
        }
      } finally {
        window.removeEventListener(NOTIF_ARRIVED_EVENT, onArrived);
      }
      const out = {
        plain: [...plain].sort(), red: [...red].sort(), bell,
        os: mockOsNotify.mock.calls.map((c) => (c as unknown as [{ id: string }])[0].id),
        sounds: mockPlayAlertOnce.mock.calls.map((c) => c[0]), acks,
      };
      cleanup();
      vi.clearAllMocks();
      return out;
    }

    it("one event table, PopNotif on vs off → same plain toasts, bell bumps, OS pings, sounds and push acks; on adds only red cards", async () => {
      mockActive = [{ id: "100", nickname: "Ava", has_session: true }, { id: "200", nickname: "Luna", has_session: true }];
      mockSettings = { ...settingsWith({ toastMessage: false, bubbleMessage: false }), osPing: true, sounds: { ...DEFAULT_NOTIF_SETTINGS.sounds, sale: { on: true, sound: "s12" } } };
      vi.spyOn(document, "hasFocus").mockReturnValue(false);
      const off = await run(false);
      const on = await run(true);
      expect(off.red).toEqual([]);
      expect(off.plain.map(([k]) => k)).toEqual(
        ["100:8901", "100:8902", "100:8905", "100:8906", "100:8908", "100:8912", "100:m8903", "100:m8910", "200:8907", "200:8911"]);
      expect(off.acks).toEqual([["sale push", true], ["Luna subscriber push", false], ["tip push", true]]);
      expect(off.sounds.length).toBeGreaterThan(0);
      expect(off.os.length).toBeGreaterThan(0);
      expect(on.plain).toEqual(off.plain);
      expect(on.bell).toEqual(off.bell);
      expect(on.os).toEqual(off.os);
      expect(on.sounds).toEqual(off.sounds);
      expect(on.acks).toEqual(off.acks);
      expect(on.red).toEqual([
        ["100:pop:8901", "Ava"], ["100:pop:8902", "Ava"], ["100:pop:8905", "Ava"], ["100:pop:m8903", "Ava"], ["200:pop:8907", "Luna"], ["200:pop:8911", "Luna"]]);
    });
  });

  describe("a new sub on another top-bar Creator, in a window scoped to one", () => {
    const subOn = (aid: string, id: number, fan: number, subType = "new_subscriber", type = "subscribed") =>
      fire("toasts", { __account_id: aid, toasts: [{ id, type, subType, text: `sub ${id}`, createdAt: nowIso(), data: { relatedUser: { id: fan, name: "Newbie" } } }] });

    beforeEach(() => {
      mockActive = [{ id: "100", nickname: "Ava", has_session: true }, { id: "200", nickname: "Luna", has_session: true }];
      window.localStorage.setItem("chatterly:msg-notif:v1", "1");
    });

    it("assigned Creator, fan in the picked split → card; no sale sound", async () => {
      setInboxPicks({ "200": 1 });
      const { container, qc } = renderToaster(await loadScreen());
      qc.setQueryData(["split-inbox", "200"], splitOf("200"));
      subOn("200", 9601, 790);
      await waitFor(() => expect(cards(container).map((c) => c.textContent)).toEqual([expect.stringContaining("Luna")]));
      expect(mockPlayAlertOnce).not.toHaveBeenCalled();
    });

    it.each([["0", "Turn off with PopNotif (top right)"], ["1", "Turn off in Settings → Preferences"]])(
      "chat toggles in Settings %s: the card's title names where to turn it off", async (flag, title) => {
        vi.stubEnv("NEXT_PUBLIC_CHAT_TOGGLES_IN_SETTINGS", flag);
        setInboxPicks({ "200": 1 });
        const { container, qc } = renderToaster(await loadScreen());
        qc.setQueryData(["split-inbox", "200"], splitOf("200"));
        subOn("200", 9603, 790);
        await waitFor(() => expect(cards(container).map((c) => c.title)).toEqual([title]));
      });

    it.each([
      ["a fan outside the picked split", () => setInboxPicks({ "200": 1 }), 791],
      ["a Creator outside the chatter's model group", () => setModelGroup("100"), 790],
    ])("%s → no card, still recorded", async (_l, assign, fan) => {
      assign();
      const { container, qc } = renderToaster(await loadScreen());
      qc.setQueryData(["split-inbox", "200"], splitOf("200"));
      subOn("200", 9602, fan);
      await new Promise((r) => setTimeout(r, 0));
      expect(cards(container)).toHaveLength(0);
      expect(readNotifHistory()["200"]?.map((e) => e.id)).toEqual(["9602"]);
    });

    it("a returning sub, a like or a follow on the other Creator keep today's scope: dropped", async () => {
      const { container } = renderToaster(await loadScreen());
      subOn("200", 9603, 790, "returning_subscriber");
      subOn("200", 9604, 790, "", "favorited");
      subOn("200", 9605, 790, "", "followed");
      expect(cards(container)).toHaveLength(0);
      expect(plain(container)).toHaveLength(0);
      expect(readNotifHistory()["200"] ?? []).toEqual([]);
    });

    const push200 = (id: string, href: string) => {
      let took: boolean | undefined;
      act(() => { took = pushNotice?.({ v: 1, tag: `200:${id}`, title: "Newbie", body: "subscribed to your profile!", type: "subscribed",
        account_id: "200", at: Date.now(), sub: 1, href }); });
      return took;
    };

    it("pushed new sub, fan known → one red card + the usual one plain toast; its stream frame adds none", async () => {
      setInboxPicks({ "200": 1 });
      const { container, qc } = renderToaster(await loadScreen());
      qc.setQueryDefaults(["split-inbox"], { gcTime: Infinity });
      qc.setQueryData(["split-inbox", "200"], splitOf("200"));
      expect(push200("9606", "/messages-pro/200/790?fanTab=Newbie")).toBe(true);
      await waitFor(() => expect(cards(container).map((c) => c.textContent)).toEqual([expect.stringContaining("Luna")]));
      expect(plain(container)).toHaveLength(1);
      subOn("200", 9606, 790);
      await new Promise((r) => setTimeout(r, 0));
      expect([cards(container).length, plain(container).length]).toEqual([1, 1]);
    });

    it("username-only new sub: push left to the service worker, its stream frame shows nothing and looks nobody up", async () => {
      const { container } = renderToaster(await loadScreen());
      expect(push200("9607", "/u/newbie")).toBe(false);
      fire("toasts", { __account_id: "200", toasts: [{ id: 9607, type: "subscribed", subType: "new_subscriber", text: "sub",
        createdAt: nowIso(), data: { relatedUser: { username: "newbie" } } }] });
      await new Promise((r) => setTimeout(r, 0));
      expect(cards(container)).toHaveLength(0);
      expect(plain(container)).toHaveLength(0);
      expect(mockRelayGet.mock.calls.filter(([path]) => String(path).includes("newbie"))).toEqual([]);
    });
  });

  it("badge frame then message frame → one red toast, text filled, no OS ping or sound", async () => {
    const { container } = renderToaster(await loadScreen());
    bump("5001");
    expect(cards(container)).toHaveLength(1);
    expect(cards(container)[0].textContent).toContain("New message");
    msg(5001, "hi from fan");
    expect(cards(container)).toHaveLength(1);
    expect(cards(container)[0].textContent).toContain("hi from fan");
    expect(container.querySelectorAll("[data-testid$=notif-toast]")).toHaveLength(1);
    expect(mockOsNotify).not.toHaveBeenCalled();
    expect(mockPlayAlertOnce).not.toHaveBeenCalled();
  });

  it.each([["message frame", false], ["badge frame first", true]])(
    "%s: names the fan as the chat list does (his nickname), not his OF name", async (_label, badgeFirst) => {
      const { container, qc } = renderToaster(await loadScreen());
      qc.setQueryData(["of-user", "100", 777], { id: 777, name: "Easton", customNickname: "Patrick" });
      if (badgeFirst) bump("5010");
      fire("api2_chat_message", {
        __account_id: "100", api2_chat_message: { createdAt: nowIso(), id: 5010, text: "yo", fromUser: { id: 777, name: "Easton" } },
      });
      expect(cards(container)).toHaveLength(1);
      expect(cards(container)[0].textContent).toContain("Patrick");
      expect(cards(container)[0].textContent).not.toContain("Easton");
      const entry = (readNotifHistory()["100"] ?? []).find((e) => e.id === "m5010");
      expect(entry?.user?.name).toBe("Patrick");
    });

  it("global message toasts on: still one toast, the red one", async () => {
    mockSettings = settingsWith({ toastMessage: true, bubbleMessage: true });
    const { container } = renderToaster(await loadScreen());
    msg(5002, "only once");
    expect(container.querySelectorAll("[data-testid$=notif-toast]")).toHaveLength(1);
    expect(cards(container)).toHaveLength(1);
  });

  it("preserves the OS ping when PopNotif owns an unfocused window", async () => {
    mockSettings = { ...settingsWith({ toastMessage: true, bubbleMessage: false }), osPing: true };
    vi.spyOn(document, "hasFocus").mockReturnValue(false);
    const { container } = renderToaster(await loadScreen());
    msg(5012, "background message");
    expect(cards(container)).toHaveLength(1);
    expect(mockOsNotify).toHaveBeenCalledTimes(1);
  });

  it("upgrades a push-first message to the red toast", async () => {
    mockSettings = settingsWith({ toastMessage: true, bubbleMessage: true });
    const { container } = renderToaster(await loadScreen());
    act(() => pushNotice?.({ tag: "100:m5013", account_id: "100", type: "message", body: "push first" }));
    expect(findToastByText(container, "push first")).not.toBeNull();
    msg(5013, "full message");
    expect(container.querySelectorAll("[data-testid$=notif-toast]")).toHaveLength(1);
    expect(cards(container)[0]?.textContent).toContain("full message");
  });

  it.each([true, false])("applies the PopNotif rate cap with Push first: %s", async (pushFirst) => {
    mockSettings = settingsWith({ toastMessage: true, bubbleMessage: true });
    const { container } = renderToaster(await loadScreen());
    const { dismissToast } = await import("./toastStore");
    for (const id of [5020, 5021, 5022]) {
      bump(String(id));
      expect(cards(container)).toHaveLength(1);
      act(() => dismissToast("100", `m${id}`));
    }
    const push = () => act(() => pushNotice?.({
      tag: "100:m5023", account_id: "100", type: "message", body: "capped message",
    }));
    if (pushFirst) push();
    msg(5023, "capped message");
    if (!pushFirst) push();
    expect(findToastByText(container, "capped message")).toBeNull();
  });

  it("keeps a red toast when the same group gets a new gate", async () => {
    const Comp = await loadScreen();
    const { container, rerender, qc } = renderToaster(Comp);
    bump("5016");
    expect(cards(container)).toHaveLength(1);
    rerender(<QueryClientProvider client={qc}><Comp /></QueryClientProvider>);
    expect(cards(container)).toHaveLength(1);
    bump("5017", "778");
    expect(cards(container)[0].textContent).toContain("+1 more");
  });

  it("clears the old red toast when the effective group changes", async () => {
    const Comp = await loadScreen();
    const { container, rerender, qc } = renderToaster(Comp);
    bump("5014", "777");
    expect(cards(container)).toHaveLength(1);
    mockGroup = 1;
    mockPicked = (_aid, fanId) => String(fanId) === "778";
    rerender(<QueryClientProvider client={qc}><Comp /></QueryClientProvider>);
    bump("5015", "778");
    expect(cards(container)).toHaveLength(1);
    expect(cards(container)[0].textContent).not.toContain("+1 more");
    expect(cards(container)[0].closest("a")?.getAttribute("href")).toContain("778");
    mockPicked = () => true;
  });

  it.each([
    ["message undated", () => fire("api2_chat_message", {
      __account_id: "100", api2_chat_message: { id: 5030, text: "old head", fromUser: { id: 777, name: "Flinty" } } })],
    ["message 6 min old", () => fire("api2_chat_message", {
      __account_id: "100", api2_chat_message: { id: 5031, text: "old head", fromUser: { id: 777, name: "Flinty" },
        createdAt: new Date(Date.now() - 6 * 60_000).toISOString() } })],
    ["badge without created_at", () => fire("chat_bumped", {
      __account_id: "100", chat_bumped: { fan_id: "777", message_id: "5032", was_unread: false } })],
    ["badge 6 min old", () => fire("chat_bumped", {
      __account_id: "100", chat_bumped: { fan_id: "777", message_id: "5033", was_unread: false,
        created_at: new Date(Date.now() - 6 * 60_000).toISOString() } })],
  ])("%s → no red toast", async (_label, send) => {
    const { container } = renderToaster(await loadScreen());
    send();
    expect(cards(container)).toHaveLength(0);
  });

  it("an account whose platform switch is off → no red toast; others still pop", async () => {
    mockActive = [{ id: "100", platform: "fansly", has_session: true }, { id: "101", platform: "onlyfans", has_session: true }];
    mockSettings = { ...mockSettings, platforms: { ...DEFAULT_NOTIF_SETTINGS.platforms, fansly: false } };
    const { container } = renderToaster(await loadScreen());
    bump("5040");
    expect(cards(container)).toHaveLength(0);
    fire("chat_bumped", { __account_id: "101", chat_bumped: { fan_id: "777", message_id: "5041", created_at: nowIso() } });
    expect(cards(container)).toHaveLength(1);
  });

  it("busy creator collapses into +N more", async () => {
    const { container } = renderToaster(await loadScreen());
    bump("5003");
    bump("5004", "778");
    bump("5005", "779");
    expect(cards(container)).toHaveLength(1);
    expect(cards(container)[0].textContent).toContain("+2 more");
  });

  const ago = (min: number) => new Date(Date.now() - min * 60_000).toISOString();
  const sale = (notif: string, fan = 777, created_at: string | null = nowIso(), aid = "100") => fire("purchase_notified", {
    __account_id: aid, purchase_notified: { notif_id: notif, fan_id: fan, amount_cents: 500, created_at, name: "Buyer" },
  });
  const rows = (aid: string, ...toasts: unknown[]) => fire("toasts", { __account_id: aid, __st: Date.now(), toasts });
  const tipRow = (id: number, messageId?: number, createdAt = nowIso()) =>
    ({ id, type: "tip", text: `tipped you $${id}`, createdAt, messageId, data: { relatedUser: { id: 777, name: "Tipper" } } });
  const subRow = (id: number, subType: string | null = "new_subscriber", createdAt = nowIso()) =>
    ({ id, type: "subscribed", subType, text: "subscribed to you", createdAt, data: { relatedUser: { id: 790, name: "Newbie" } } });
  const chatTip = (mid: number, fan = 777, aid = "100") => fire("api2_chat_message", {
    __account_id: aid, __st: Date.now(), api2_chat_message: { createdAt: nowIso(), id: mid, text: "", isTip: true, price: 10, tipAmount: 10, fromUser: { id: fan, name: "Tipper" } },
  });
  const tipBump = (mid: string, fan = "777") =>
    fire("chat_bumped", { __account_id: "100", __st: Date.now(), chat_bumped: { fan_id: fan, message_id: mid, was_unread: false, created_at: nowIso(), is_tip: true } });
  const push = (tag: string, type: string, body: string) => {
    let took: boolean | undefined;
    act(() => { took = pushNotice?.({ v: 1, tag, title: "Buyer", body, type, account_id: tag.split(":")[0] }); });
    return took;
  };
  const withSaleSound = () => { mockSettings = { ...mockSettings, sounds: { ...mockSettings.sounds, sale: { on: true, sound: "s12" } } }; };
  const mute = (...keys: ("purchases" | "tip" | "subscribed")[]) => {
    mockSettings = { ...mockSettings, toast: { ...mockSettings.toast, ...Object.fromEntries(keys.map((k) => [k, false])) } };
  };

  it("a burst of sales past the message rate cap: every plain toast stays on screen, every sale gets its own card", async () => {
    const { container } = renderToaster(await loadScreen());
    for (const [i, id] of ["8011", "8012", "8013", "8014", "8015", "8016"].entries()) sale(id, 780 + i);
    expect(plain(container)).toHaveLength(6);
    expect(cards(container)).toHaveLength(6);
    expect(container.textContent).not.toContain("more");
  });

  it("a sale still pops while a DM's red card is live, without counting as +1 more", async () => {
    const { container } = renderToaster(await loadScreen());
    bump("5060");
    sale("8003");
    expect(cards(container)).toHaveLength(2);
    expect(container.textContent).not.toContain("+1 more");
  });

  it.each([["names its chat message", 5201], ["names none (a post tip)", undefined]])(
    "a tip's toasts frame that %s → one red card named by its Creator", async (_label, mid) => {
      mockActive = [{ id: "100", nickname: "Marisol", has_session: true }];
      mute("tip");
      const { container } = renderToaster(await loadScreen());
      rows("100", tipRow(8201, mid));
      expect(cards(container)).toHaveLength(1);
      expect(cards(container)[0].textContent).toContain("Marisol");
    });

  it.each([
    ["chat frame, then toasts frame", () => { chatTip(5300); rows("100", tipRow(8300, 5300)); }],
    ["toasts frame, then chat frame", () => { rows("100", tipRow(8300, 5300)); chatTip(5300); }],
    ["badge, chat frame, toasts frame", () => { tipBump("5300"); chatTip(5300); rows("100", tipRow(8300, 5300)); }],
    ["toasts frame, badge, chat frame", () => { rows("100", tipRow(8300, 5300)); tipBump("5300"); chatTip(5300); }],
  ])("one tip on every lane (%s) → one plain toast, one red card, one sound", async (_label, send) => {
    withSaleSound();
    const { container } = renderToaster(await loadScreen());
    send();
    expect(plain(container)).toHaveLength(1);
    expect(cards(container)).toHaveLength(1);
    expect(mockPlayAlertOnce.mock.calls).toEqual([["100:m5300", "s12", SALE_SOUND_FRESH_MS]]);
  });

  describe("a tip: one identity across the chat frame, the toasts frame and Web Push", () => {
    const TIP_LIST = ["notif-list", "100", "tip"];
    const railRows = async (qc: QueryClient) => {
      const { mergeMoneyRows } = await import("./useMoneyRailFeed");
      return mergeMoneyRows([{ aid: "100", type: "tip", rows: qc.getQueryData(TIP_LIST) }], readNotifHistory(), ["100"]);
    };
    const unlinked = (id: number, fan = 777) => ({
      id, type: "tip", text: `sent you a <a href="https://onlyfans.com/my/chats/chat/${fan}/">$10.00 tip</a>`, data: { relatedUser: { id: fan, name: "Tipper" } },
    });
    const postTip = (id: number, fan = 777) =>
      ({ id, type: "tip", text: `sent you a <a href="https://onlyfans.com/${id}/tipper">$10.00 tip</a>`, data: { relatedUser: { id: fan, name: "Tipper" } } });
    const ofFeedRow = (id: number, mid?: number) => ({
      id, type: "tip", createdAt: nowIso(), user: { id: 777, name: "Tipper" },
      text: `sent you a <a href="https://onlyfans.com/my/chats/chat/777/${mid == null ? "" : `?firstId=${mid}`}">$10.00 tip</a>`,
    });
    async function once(send: () => void, chatOpen = false, setup?: () => Promise<void>, listLoaded = true) {
      if (chatOpen) openChat = 777;
      withSaleSound();
      const Screen = await loadScreen();
      await setup?.();
      const { NOTIF_ARRIVED_EVENT } = await import("@/lib/notifSettings");
      const arrived = vi.fn();
      window.addEventListener(NOTIF_ARRIVED_EVENT, arrived);
      const r = renderToaster(Screen);
      if (listLoaded) r.qc.setQueryData(TIP_LIST, []);
      try { send(); } finally { window.removeEventListener(NOTIF_ARRIVED_EVENT, arrived); }
      return { ...r, bell: arrived.mock.calls.length };
    }

    const chat = () => chatTip(5300);
    const frame = () => rows("100", tipRow(8300, 5300));
    const tipPush = (tag: string, at?: number) => {
      let took: boolean | undefined;
      act(() => { took = pushNotice?.({ v: 1, tag, title: "Tipper", body: "Tipped you $10", type: "tip", account_id: "100", href: "/messages-pro/100/777?refresh=media&fanTab=Tipper", at }); });
      expect(took).toBe(true);
    };
    const pushM = () => tipPush("100:m5300");
    const orders: [string, (() => void)[]][] = [
      ["chat, toasts, push", [chat, frame, pushM]], ["chat, push, toasts", [chat, pushM, frame]],
      ["toasts, chat, push", [frame, chat, pushM]], ["toasts, push, chat", [frame, pushM, chat]],
      ["push, chat, toasts", [pushM, chat, frame]], ["push, toasts, chat", [pushM, frame, chat]],
    ];
    it.each(orders)("a tip naming its message (%s) → one plain toast, one card, one sound, one BoxNotif row, one bell bump", async (_label, steps) => {
      const { container, qc, bell } = await once(() => { for (const s of steps) s(); });
      expect(plain(container)).toHaveLength(1);
      expect(cards(container)).toHaveLength(1);
      expect(mockPlayAlertOnce).toHaveBeenCalledTimes(1);
      expect(await railRows(qc)).toHaveLength(1);
      expect(bell).toBe(1);
      qc.setQueryData(TIP_LIST, [ofFeedRow(8300, 5300)]);
      expect(await railRows(qc)).toHaveLength(1);
    });

    const uChat = () => chatTip(5700);
    const uFrame = () => rows("100", unlinked(8700));
    const uPush = () => tipPush("100:8700");
    const uChatPush = () => tipPush("100:m5700");
    const lateBy = (ms: number) => { const t = Date.now() + ms; vi.spyOn(Date, "now").mockReturnValue(t); };
    const oldChat = () => fire("api2_chat_message", {
      __account_id: "100", api2_chat_message: { createdAt: nowIso(), id: 5700, text: "", isTip: true, tipAmount: 10, fromUser: { id: 777, name: "Tipper" } },
    });
    const oldFrame = () => fire("toasts", { __account_id: "100", toasts: [unlinked(8700)] });
    const ONE = [1, 1, 1, 1, 1];
    it.each([
      ["chat, toasts, both pushes", [uChat, uFrame, uPush, uChatPush], ONE],
      ["chat, push, toasts", [uChat, uPush, uFrame, uChatPush], ONE],
      ["chat, toasts frame the relay stamped 3 min later", [uChat, () => lateBy(180_000), uFrame], ONE],
      ["toasts, chat, both pushes", [uFrame, uChat, uChatPush, uPush], ONE],
      ["toasts, push, chat", [uFrame, uPush, uChat, uChatPush], ONE],
      ["toasts, chat push, chat", [uFrame, uChatPush, uChat, uPush], ONE],
      ["push, toasts, chat", [uPush, uFrame, uChat, uChatPush], ONE],
      ["toasts, chat frame the relay stamped 3 min later", [uFrame, () => lateBy(180_000), uChat], ONE],
      ["badge, toasts, chat", [() => tipBump("5700"), uFrame, uChat], ONE],
      ["toasts, badge, chat", [uFrame, () => tipBump("5700"), uChat], ONE],
      ["push, chat, toasts", [uPush, uChat, uFrame, uChatPush], [2, 1, 1, 1, 2]],
    ] as [string, (() => void)[], number[]][])(
      "a tip whose chat link names no message (%s) → exact [toasts, cards, sounds, rail rows, bell]",
      async (_label, steps, want) => {
        const { container, qc, bell } = await once(() => { for (const s of steps) s(); });
        expect([plain(container).length, cards(container).length, mockPlayAlertOnce.mock.calls.length, (await railRows(qc)).length, bell]).toEqual(want);
        qc.setQueryData(TIP_LIST, [ofFeedRow(8700)]);
        expect(await railRows(qc)).toHaveLength(1);
      });

    const atPush = (tag: string) => () => tipPush(tag, Date.now());
    it.each([
      ...orders.map(([l, st]) => [`linked: ${l}`, st.map((f) => (f === pushM ? atPush("100:m5300") : f))]),
      ["unlinked: push, toasts, chat", [atPush("100:8700"), uFrame, uChat, atPush("100:m5700")]],
      ["unlinked: push, chat, toasts", [atPush("100:8700"), uChat, uFrame, atPush("100:m5700")]],
      ["unlinked: chat push, chat, toasts", [atPush("100:m5700"), uChat, uFrame, atPush("100:8700")]],
      ["unlinked: chat, toasts, both pushes", [uChat, uFrame, atPush("100:8700"), atPush("100:m5700")]],
      ["unlinked: toasts, push, chat", [uFrame, atPush("100:8700"), uChat, atPush("100:m5700")]],
    ] as [string, (() => void)[]][])("a tip whose push carries its time (%s) → one card, one sound", async (_label, steps) => {
      const { container } = await once(() => { for (const s of steps) s(); });
      expect([cards(container).length, mockPlayAlertOnce.mock.calls.length]).toEqual([1, 1]);
    });

    it("a post tip known only by its push (toast id, no chat message) → plain toast, no card, no sound", async () => {
      const { container } = await once(atPush("100:8700"));
      expect([plain(container).length, cards(container).length, mockPlayAlertOnce.mock.calls.length]).toEqual([1, 0, 0]);
    });

    it.each([
      ["post tip, then a same-amount chat tip", () => { rows("100", postTip(8700)); uChat(); }],
      ["post tip, the chat tip's badge, then the chat tip", () => { rows("100", postTip(8700)); tipBump("5700"); uChat(); }],
      ["chat tip, then a same-amount post tip", () => { uChat(); rows("100", postTip(8700)); }],
    ])("money list not loaded yet: %s → both alert at once, two rail rows, two bell counts", async (_label, send) => {
      const { container, qc, bell } = await once(send, false, undefined, false);
      expect(qc.getQueryData(TIP_LIST)).toBeUndefined();
      expect(plain(container)).toHaveLength(2);
      expect(cards(container)).toHaveLength(2);
      expect(mockPlayAlertOnce).toHaveBeenCalledTimes(2);
      expect(await railRows(qc)).toHaveLength(2);
      expect(bell).toBe(2);
    });

    it.each([["chat, toasts", [uChat, uFrame]], ["toasts, chat", [uFrame, uChat]]] as [string, (() => void)[]][])(
      "money list not loaded yet: one tip, its toasts frame linking the chat (%s) → one of each", async (_label, steps) => {
        const { container, qc, bell } = await once(() => { for (const s of steps) s(); }, false, undefined, false);
        expect([plain(container).length, cards(container).length, mockPlayAlertOnce.mock.calls.length, (await railRows(qc)).length, bell]).toEqual(ONE);
      });

    it.each([
      ["chat, toasts", [oldChat, oldFrame]], ["toasts, chat", [oldFrame, oldChat]],
    ] as [string, (() => void)[]][])("an old relay stamps no `__st` (%s) → never paired by a guess, each alerts", async (_label, steps) => {
      const { container, bell } = await once(() => { for (const s of steps) s(); });
      expect(plain(container)).toHaveLength(2);
      expect(cards(container)).toHaveLength(2);
      expect(mockPlayAlertOnce).toHaveBeenCalledTimes(2);
      expect(bell).toBe(2);
    });

    it("the browser clock 15 min ahead of the relay: chat tip, its push, its toasts frame → one of each", async () => {
      const SKEW = 15 * 60_000;
      const relayT = Date.now();
      const { container, qc, bell } = await once(() => {
        lateBy(SKEW);
        fire("api2_chat_message", {
          __account_id: "100", __st: relayT,
          api2_chat_message: { createdAt: new Date(relayT).toISOString(), id: 5700, text: "", isTip: true, tipAmount: 10, fromUser: { id: 777, name: "Tipper" } },
        });
        uPush();
        fire("toasts", { __account_id: "100", __st: relayT, toasts: [unlinked(8700)] });
      }, false, async () => (await import("@/lib/ageClock")).setRelayOffset(SKEW));
      expect([plain(container).length, cards(container).length, mockPlayAlertOnce.mock.calls.length, (await railRows(qc)).length, bell]).toEqual(ONE);
    });

    it("a replayed old tip toast, then a new chat tip from that fan for the same amount → the new tip alerts in full", async () => {
      const { qc, bell } = await once(() => {
        fire("toasts", { __account_id: "100", __st: Date.now() - 60 * 60_000, toasts: [unlinked(8800)] });
        chatTip(5800);
      });
      expect(mockPlayAlertOnce.mock.calls.map((c) => c[0])).toContain("100:m5800");
      expect((qc.getQueryData<{ id: unknown }[]>(TIP_LIST) ?? []).map((r) => String(r.id))).toContain("m5800");
      expect(bell).toBe(2);
    });

    it.each([
      ["chat tip, a toasts frame naming none, the chat tip's own toasts frame", () => { chatTip(5900); rows("100", unlinked(8900)); rows("100", tipRow(8901, 5900)); }],
      ["a toasts frame naming none, chat tip, the chat tip's own toasts frame", () => { rows("100", unlinked(8900)); chatTip(5900); rows("100", tipRow(8901, 5900)); }],
      ["post tip, chat tip, the chat tip's own toasts frame", () => { rows("100", postTip(8900)); chatTip(5900); rows("100", tipRow(8901, 5900)); }],
    ])("a same-amount tip naming no message is another tip once the chat tip's own frame names it (%s) → two of each", async (_label, send) => {
      const { container, qc, bell } = await once(send);
      expect(plain(container)).toHaveLength(2);
      expect(cards(container)).toHaveLength(2);
      expect(mockPlayAlertOnce).toHaveBeenCalledTimes(2);
      expect(await railRows(qc)).toHaveLength(2);
      expect(bell).toBe(2);
      qc.setQueryData(TIP_LIST, [ofFeedRow(8900), ofFeedRow(8901, 5900)]);
      expect(await railRows(qc)).toHaveLength(2);
    });

    it("a chat tip on an open chat page, no toasts frame → plays the sale sound once and lands in the rail", async () => {
      const { container, qc } = await once(() => chatTip(5400), true);
      expect(plain(container)).toHaveLength(1);
      expect(mockPlayAlertOnce).toHaveBeenCalledTimes(1);
      expect((qc.getQueryData<{ id: unknown }[]>(TIP_LIST) ?? []).map((r) => String(r.id))).toEqual(["m5400"]);
      expect(await railRows(qc)).toHaveLength(1);
    });

    it("a normal chat message still follows Msg notif: one red card, no sale sound, no rail row", async () => {
      const { container, qc } = await once(() => msg(5500, "just saying hi"));
      expect(cards(container)).toHaveLength(1);
      expect(mockPlayAlertOnce).not.toHaveBeenCalled();
      expect(await railRows(qc)).toHaveLength(0);
    });

    it.each([
      ["naming their messages", () => { chatTip(5600); chatTip(5601); rows("100", tipRow(8600, 5600)); rows("100", tipRow(8601, 5601)); }],
      ["naming none", () => { chatTip(5600); chatTip(5601); rows("100", unlinked(8600)); rows("100", unlinked(8601)); }],
      ["toasts frames first, naming none", () => { rows("100", unlinked(8600)); rows("100", unlinked(8601)); chatTip(5600); chatTip(5601); }],
    ])("two different tips from one fan within a second, %s → two of each", async (_label, send) => {
      const { container, qc, bell } = await once(send);
      expect([plain(container).length, cards(container).length, mockPlayAlertOnce.mock.calls.length, (await railRows(qc)).length, bell]).toEqual([2, 2, 2, 2, 2]);
      qc.setQueryData(TIP_LIST, [ofFeedRow(8600), ofFeedRow(8601)]);
      expect(await railRows(qc)).toHaveLength(2);
    });
  });

  describe("live OF WS toasts as the relay slims them (no createdAt, subtype from data.code)", () => {
    const [, sub, trial, tipLinked, tipUnlinked] = wsToasts.slim;
    const MOSS = 470702192;
    const mossChatTip = (mid: number) => fire("api2_chat_message", {
      __account_id: "100", __st: Date.now(), api2_chat_message: { createdAt: nowIso(), id: mid, text: "", isTip: true, price: 15, tipAmount: 15, fromUser: { id: MOSS, name: "Moss" } },
    });
    const bellBumps = async (send: () => void) => {
      const { NOTIF_ARRIVED_EVENT } = await import("@/lib/notifSettings");
      const arrived = vi.fn();
      window.addEventListener(NOTIF_ARRIVED_EVENT, arrived);
      try { send(); } finally { window.removeEventListener(NOTIF_ARRIVED_EVENT, arrived); }
      return arrived.mock.calls.length;
    };

    it("a new subscriber, a trial subscriber and a tip → one card each, arrival time as their age", async () => {
      const { container } = renderToaster(await loadScreen());
      rows("100", sub, trial, tipUnlinked);
      expect(cards(container)).toHaveLength(3);
      expect(plain(container)).toHaveLength(3);
    });

    it.each([["replayed 2 h after the relay first sent it → no card, no sound", 2 * 3_600_000, 0], ["live → a card each, one sound", 0, 2]])(
      "a new subscriber and a tip with no createdAt, %s", async (_label, age, n) => {
        const { container } = renderToaster(await loadScreen());
        fire("toasts", { __account_id: "100", __st: Date.now() - age, toasts: [sub, tipUnlinked] });
        expect(cards(container)).toHaveLength(n);
        expect(mockPlayAlertOnce).toHaveBeenCalledTimes(n / 2);
      });

    it.each([["toasts frame first", false], ["push first", true]])(
      "%s: a tip naming its message and its own push (raw toast id) → one plain toast, one bell bump", async (_label, pushFirst) => {
        const { container } = renderToaster(await loadScreen());
        const bumps = await bellBumps(() => {
          if (pushFirst) expect(push("100:516903", "tip", "Tipped you $15")).toBe(true);
          rows("100", tipLinked);
          if (!pushFirst) expect(push("100:516903", "tip", "Tipped you $15")).toBe(true);
        });
        expect(plain(container)).toHaveLength(1);
        expect(cards(container)).toHaveLength(1);
        expect(bumps).toBe(1);
      });

    it.each([
      ["chat frame, then the toasts frame", () => { mossChatTip(7700200); rows("100", tipUnlinked); }],
      ["toasts frame, then badge and chat frame", () => {
        rows("100", tipUnlinked);
        fire("chat_bumped", { __account_id: "100", __st: Date.now(), chat_bumped: { fan_id: String(MOSS), message_id: "7700200", was_unread: false, created_at: nowIso(), is_tip: true } });
        mossChatTip(7700200);
      }],
    ])("a tip whose chat link names no message: %s → one card, one sound", async (_label, send) => {
      withSaleSound();
      const { container } = renderToaster(await loadScreen());
      send();
      expect(cards(container)).toHaveLength(1);
      expect(mockPlayAlertOnce).toHaveBeenCalledTimes(1);
    });
  });

  it("cards for a sale, a tip and a new subscriber the bell mutes → cards only, the bell count stays 0", async () => {
    const { NOTIF_ARRIVED_EVENT } = await import("@/lib/notifSettings");
    const arrived = vi.fn();
    window.addEventListener(NOTIF_ARRIVED_EVENT, arrived);
    mute("purchases", "tip", "subscribed");
    try {
      const { container } = renderToaster(await loadScreen());
      sale("8401");
      chatTip(8402);
      rows("100", subRow(8403));
      expect(cards(container)).toHaveLength(3);
      expect(plain(container)).toHaveLength(0);
      expect(arrived).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener(NOTIF_ARRIVED_EVENT, arrived);
    }
  });

  describe("a sale that reaches the window only by push (stream idle-paused or down)", () => {
    const pushAt = (tag: string, at: number | undefined) => {
      let took: boolean | undefined;
      act(() => { took = pushNotice?.({ v: 1, tag, title: "Buyer", body: "Unlocked your PPV — $5", type: "purchases", account_id: "100", href: "/messages-pro/100/777?refresh=media&fanTab=Buyer", ...(at === undefined ? {} : { at }) }); });
      return took;
    };
    beforeEach(() => { withSaleSound(); });

    it("fresh (its sale time from the relay's `at`): one card and the sale sound once; the late frame adds neither", async () => {
      const { container } = renderToaster(await loadScreen());
      expect(pushAt("100:8601", Date.now() - 5_000)).toBe(true);
      expect(cards(container)).toHaveLength(1);
      expect(mockPlayAlertOnce.mock.calls).toEqual([["100:8601", "s12", SALE_SOUND_FRESH_MS]]);
      sale("8601");
      expect(pushAt("100:8601", Date.now() - 5_000)).toBe(true);
      expect(cards(container)).toHaveLength(1);
      expect(plain(container)).toHaveLength(1);
      expect(mockPlayAlertOnce).toHaveBeenCalledTimes(1);
    });

    it("stream frame first, then the push of the same sale: one card, the sound once", async () => {
      const { container } = renderToaster(await loadScreen());
      sale("8603");
      expect(pushAt("100:8603", Date.now() - 5_000)).toBe(true);
      expect(cards(container)).toHaveLength(1);
      expect(plain(container)).toHaveLength(1);
      expect(mockPlayAlertOnce.mock.calls).toEqual([["100:8603", "s12", SALE_SOUND_FRESH_MS]]);
    });

    it.each([["2 min fast", 2 * 60_000], ["2 min slow", -2 * 60_000]])(
      "this window's clock %s against the relay's `at`: still inside the ±10 min sale-sound window, rings once", async (_l, skew) => {
        const { container } = renderToaster(await loadScreen());
        expect(pushAt("100:8604", Date.now() - skew - 5_000)).toBe(true);
        expect(cards(container)).toHaveLength(1);
        expect(mockPlayAlertOnce).toHaveBeenCalledTimes(1);
      });

    it.each([["old (45 min)", Date.now() - 45 * 60_000], ["no `at` (older relay)", undefined]])(
      "%s: the toast, but no card and no sound", async (_l, at) => {
        const { container } = renderToaster(await loadScreen());
        expect(pushAt("100:8602", at)).toBe(true);
        expect(plain(container)).toHaveLength(1);
        expect(cards(container)).toHaveLength(0);
        expect(mockPlayAlertOnce).not.toHaveBeenCalled();
      });
  });

  describe("a window scoped to Ava, events on Luna", () => {
    beforeEach(() => {
      mockActive = [{ id: "100", nickname: "Ava", has_session: true }, { id: "200", nickname: "Luna", has_session: true }];
      withSaleSound();
    });

    it.each([["push first", true], ["live first", false]])(
      "%s: a Luna sale → one plain toast, one card named Luna, one sound, push claimed, no OS notification", async (_label, pushFirst) => {
        const { container } = renderToaster(await loadScreen());
        if (pushFirst) expect(push("200:8501", "purchases", "Unlocked your PPV — $5")).toBe(true);
        sale("8501", 777, nowIso(), "200");
        if (!pushFirst) expect(push("200:8501", "purchases", "Unlocked your PPV — $5")).toBe(true);
        expect(cards(container)).toHaveLength(1);
        expect(cards(container)[0].textContent).toContain("Luna");
        expect(plain(container)).toHaveLength(1);
        expect(mockPlayAlertOnce.mock.calls).toEqual([["200:8501", "s12", SALE_SOUND_FRESH_MS]]);
        expect(mockOsNotify).not.toHaveBeenCalled();
      });

    it("a Luna chat tip, Luna in the group and the fan in her picked split → one plain toast, one bell bump, one card", async () => {
      const { NOTIF_ARRIVED_EVENT } = await import("@/lib/notifSettings");
      const arrived = vi.fn();
      window.addEventListener(NOTIF_ARRIVED_EVENT, arrived);
      setModelGroup("100", "200");
      setInboxPicks({ "200": 1 });
      try {
        const { container, qc } = renderToaster(await loadScreen());
        qc.setQueryData(["split-inbox", "200"], { account_id: "200", config: { group_count: 2, assignments: { "777": 1 } }, my_group: null });
        chatTip(5401, 777, "200");
        expect(plain(container)).toHaveLength(1);
        expect(cards(container)).toHaveLength(1);
        expect(cards(container)[0].textContent).toContain("Luna");
        expect(arrived).toHaveBeenCalledTimes(1);
      } finally {
        window.removeEventListener(NOTIF_ARRIVED_EVENT, arrived);
      }
    });
  });

  it("fan outside the picked split, no fan list → no card, no plain toast, recorded", async () => {
    setInboxPicks({ "100": 1 });
    const { container, qc } = renderToaster(await loadScreen());
    qc.setQueryData(["split-inbox", "100"], { account_id: "100", config: { group_count: 2, assignments: { "777": 2 } }, my_group: null });
    sale("8601");
    expect(cards(container)).toHaveLength(0);
    expect(plain(container)).toHaveLength(0);
    expect(readNotifHistory()["100"]?.some((e) => e.id === "8601")).toBe(true);
  });

  it("a chat tip from a fan outside the picked split → no plain toast, no bell bump, no card, recorded", async () => {
    const { NOTIF_ARRIVED_EVENT } = await import("@/lib/notifSettings");
    const arrived = vi.fn();
    window.addEventListener(NOTIF_ARRIVED_EVENT, arrived);
    setInboxPicks({ "100": 1 });
    try {
      const { container, qc } = renderToaster(await loadScreen());
      qc.setQueryData(["split-inbox", "100"], { account_id: "100", config: { group_count: 2, assignments: { "777": 2 } }, my_group: null });
      chatTip(5402);
      expect(plain(container)).toHaveLength(0);
      expect(cards(container)).toHaveLength(0);
      expect(arrived).not.toHaveBeenCalled();
      expect(readNotifHistory()["100"]?.some((e) => e.id === "m5402")).toBe(true);
    } finally {
      window.removeEventListener(NOTIF_ARRIVED_EVENT, arrived);
    }
  });

  it("the screen's own pick does not gate money: plain toast and red card", async () => {
    mockPicked = () => false;
    const { container } = renderToaster(await loadScreen());
    sale("8602");
    expect(cards(container)).toHaveLength(1);
    expect(plain(container)).toHaveLength(1);
  });

  describe("a sale waiting on its split read", () => {
    let settle: () => Promise<void>;
    beforeEach(() => {
      setInboxPicks({ "100": 1 });
      let release: (v: unknown) => void = () => {};
      mockRelayGet.mockImplementation((path: string) => (String(path).startsWith("/admin/split-inbox")
        ? new Promise((r) => { release = r; }) : Promise.reject(new Error(String(path)))));
      settle = () => act(async () => {
        release({ account_id: "100", config: { group_count: 2, assignments: { "777": 1 } }, my_group: null });
        await new Promise((r) => setTimeout(r, 0));
      });
    });

    it.each([["the screen closes", "close"], ["PopNotif is switched off", "off"], ["the screen's group changes", "group"]])(
      "%s before it resolves → its plain toast, no card", async (_label, how) => {
        const Comp = await loadScreen();
        const { container, rerender, qc } = renderToaster(Comp);
        sale("8901");
        expect(plain(container)).toHaveLength(0);
        if (how === "off") fireEvent.click(screen.getByRole("switch", { name: "Pop notifications" }));
        if (how === "close") screenOn = false;
        if (how === "group") mockGroup = 1;
        rerender(<QueryClientProvider client={qc}><Comp /></QueryClientProvider>);
        await settle();
        expect(plain(container)).toHaveLength(1);
        expect(cards(container)).toHaveLength(0);
      });

    it("left alone, it resolves into its card", async () => {
      const { container } = renderToaster(await loadScreen());
      sale("8902");
      await settle();
      expect(cards(container)).toHaveLength(1);
    });
  });

  describe("a window scoped to Ava, Luna's gate changes", () => {
    const LUNA_SPLIT = { account_id: "200", config: { group_count: 2, assignments: { "777": 1 } }, my_group: null };
    const changeGate = async (how: string, qc: QueryClient) => {
      const { writeStored } = await import("@/lib/storageSync");
      const { MODEL_GROUP_EVENT } = await import("@/lib/modelGroups");
      const { INBOX_GROUP_EVENT } = await import("@/lib/inboxGroupPicks");
      act(() => {
        if (how === "group") writeStored(`chatterly:modelGroups:${EMPLOYEE}`, JSON.stringify({ groups: [{ id: "g", name: "G", accountIds: ["100"] }], active: "g" }), MODEL_GROUP_EVENT);
        if (how === "pick") writeStored(`chatterly:inboxGroup:${EMPLOYEE}`, JSON.stringify({ "200": 2 }), INBOX_GROUP_EVENT);
        if (how === "split") qc.setQueryData(["split-inbox", "200"], { ...LUNA_SPLIT, config: { group_count: 2, assignments: { "777": 2 } } });
      });
    };
    beforeEach(() => {
      mockActive = [{ id: "100", nickname: "Ava", has_session: true }, { id: "200", nickname: "Luna", has_session: true }];
      setModelGroup("100", "200");
      setInboxPicks({ "200": 1 });
    });

    it.each([["Luna leaves the Model Group", "group"], ["Luna's picked split changes", "pick"], ["Luna's split is reassigned", "split"]])(
      "%s → her live card is dismissed, the plain toast stays", async (_label, how) => {
        const { container, qc } = renderToaster(await loadScreen());
        qc.setQueryData(["split-inbox", "200"], LUNA_SPLIT);
        sale("8920", 777, nowIso(), "200");
        expect(cards(container)).toHaveLength(1);
        await changeGate(how, qc);
        expect(cards(container)).toHaveLength(0);
        expect(plain(container)).toHaveLength(1);
      });

    it.each([["Luna leaves the Model Group", "group"], ["Luna's picked split changes", "pick"]])(
      "%s while her sale waits on its split read → no card when it resolves", async (_label, how) => {
        let release: (v: unknown) => void = () => {};
        mockRelayGet.mockImplementation((path: string) => (String(path).startsWith("/admin/split-inbox")
          ? new Promise((r) => { release = r; }) : Promise.reject(new Error(String(path)))));
        const { container, qc } = renderToaster(await loadScreen());
        sale("8921", 777, nowIso(), "200");
        await changeGate(how, qc);
        await act(async () => {
          release(LUNA_SPLIT);
          await new Promise((r) => setTimeout(r, 0));
        });
        expect(cards(container)).toHaveLength(0);
      });
  });

  it.each([["leaving the screen", "close"], ["a group change", "group"], ["switching PopNotif off", "off"]])("%s dismisses its live cards, not the plain toasts", async (_label, how) => {
    const Comp = await loadScreen();
    const { container, rerender, qc } = renderToaster(Comp);
    sale("8910");
    expect(cards(container)).toHaveLength(1);
    if (how === "close") screenOn = false;
    if (how === "group") mockGroup = 1;
    if (how === "off") fireEvent.click(screen.getByRole("switch", { name: "Pop notifications" }));
    rerender(<QueryClientProvider client={qc}><Comp /></QueryClientProvider>);
    expect(cards(container)).toHaveLength(0);
    expect(plain(container)).toHaveLength(1);
  });

  it("an odd row in a toasts batch does not stop the rows after it", async () => {
    const { container } = renderToaster(await loadScreen());
    rows("100", null, tipRow(8950));
    expect(cards(container)).toHaveLength(1);
  });

  it("clicking a red card opens its chat and leaves the bell's arrivals alone", async () => {
    const { NOTIF_CLEARED_EVENT } = await import("@/lib/notifSettings");
    const link = await import("@/lib/notificationLink");
    const cleared = vi.fn();
    window.addEventListener(NOTIF_CLEARED_EVENT, cleared);
    const unregister = link.setFanTabOpener(vi.fn());
    try {
      const { container } = renderToaster(await loadScreen());
      sale("8960");
      fireEvent.click(cards(container)[0]);
      expect(cleared).not.toHaveBeenCalled();
      expect(cards(container)).toHaveLength(0);
      fireEvent.click(plain(container)[0]);
      expect(cleared).toHaveBeenCalledTimes(1);
    } finally {
      unregister();
      window.removeEventListener(NOTIF_CLEARED_EVENT, cleared);
    }
  });

  it("a chat tip pops its own card beside a live DM card: never +1 more, not dismissed", async () => {
    const { container } = renderToaster(await loadScreen());
    bump("5070");
    msg(5070, "hello");
    tipBump("5071");
    chatTip(5071);
    expect(cards(container)).toHaveLength(2);
    expect(container.textContent).not.toContain("more");
    expect(cards(container).some((c) => c.textContent?.includes("Tipped you"))).toBe(true);
  });

  it("chat tips past the DM rate cap each pop; a tip push makes no card and is still acked", async () => {
    mute("tip");
    const { container } = renderToaster(await loadScreen());
    expect(push("100:m5080", "tip", "Tipped you $10")).toBe(true);
    expect(cards(container)).toHaveLength(0);
    for (const [i, mid] of [5080, 5081, 5082, 5083, 5084].entries()) {
      tipBump(String(mid), String(780 + i));
      chatTip(mid, 780 + i);
    }
    expect(cards(container)).toHaveLength(5);
    expect(container.textContent).not.toContain("more");
  });

  it("a chat tip pops while that fan's chat is open", async () => {
    openChat = 777;
    const { container } = renderToaster(await loadScreen());
    tipBump("5090");
    chatTip(5090);
    expect(cards(container)).toHaveLength(1);
  });

  it("tip catch-up: a tip badge frame alone pops a card; its later chat frame fills the amount in, no second card", async () => {
    mute("tip");
    const { container } = renderToaster(await loadScreen());
    tipBump("5310");
    expect(cards(container)).toHaveLength(1);
    expect(cards(container)[0].textContent).toContain("Sent you a tip");
    chatTip(5310);
    expect(cards(container)).toHaveLength(1);
    expect(cards(container)[0].textContent).toContain("Tipped you $10");
  });

  describe("tip catch-up gate: a tip badge frame alone", () => {
    const outOfSplit = { account_id: "100", config: { group_count: 2, assignments: { "777": 2 } }, my_group: null };

    it.each([
      ["its Creator is outside the model group", "200", () => {
        mockActive = [{ id: "100", nickname: "Ava", has_session: true }, { id: "200", nickname: "Luna", has_session: true }];
        setModelGroup("100");
      }],
      ["its fan is outside the picked split", "100", () => setInboxPicks({ "100": 1 })],
    ])("%s → no card", async (_label, aid, arrange) => {
      arrange();
      const { container, qc } = renderToaster(await loadScreen());
      qc.setQueryData(["split-inbox", "100"], outOfSplit);
      fire("chat_bumped", { __account_id: aid, chat_bumped: { fan_id: "777", message_id: "5340", was_unread: false, created_at: nowIso(), is_tip: true } });
      expect(cards(container)).toHaveLength(0);
    });

    it("in the group and split → one card; no plain toast, sound, OS ping or bell bump", async () => {
      const { NOTIF_ARRIVED_EVENT } = await import("@/lib/notifSettings");
      const arrived = vi.fn();
      window.addEventListener(NOTIF_ARRIVED_EVENT, arrived);
      withSaleSound();
      mockSettings = { ...mockSettings, osPing: true };
      vi.spyOn(document, "hasFocus").mockReturnValue(false);
      try {
        const { container } = renderToaster(await loadScreen());
        tipBump("5341");
        expect(cards(container)).toHaveLength(1);
        expect(plain(container)).toHaveLength(0);
        expect(arrived).not.toHaveBeenCalled();
        expect(mockPlayAlertOnce).not.toHaveBeenCalled();
        expect(mockOsNotify).not.toHaveBeenCalled();
      } finally {
        window.removeEventListener(NOTIF_ARRIVED_EVENT, arrived);
      }
    });
  });

  it("a tip's red card never claims its push: the push is still acked and its plain toast shows", async () => {
    const { container } = renderToaster(await loadScreen());
    tipBump("5320");
    expect(push("100:m5320", "tip", "Tipped you $4")).toBe(true);
    expect(cards(container)).toHaveLength(1);
    expect(plain(container)).toHaveLength(1);
  });

  it.each([
    ["no created_at", 0, null],
    ["a malformed created_at", 0, "not a date"],
    ["31 min old", 0, ago(31)],
    ["6 min old, as the slow purchase poll can catch it", 1, ago(6)],
  ])("a sale with %s → plain toast as base, %i red cards", async (_label, want, createdAt) => {
    const { container } = renderToaster(await loadScreen());
    sale("8330", 777, createdAt);
    expect(cards(container)).toHaveLength(want);
    expect(plain(container)).toHaveLength(1);
  });

  it("a replayed old tip or new-subscriber frame → recorded, bell as base, no card, no sound", async () => {
    withSaleSound();
    const { container } = renderToaster(await loadScreen());
    rows("100", tipRow(8701, undefined, ago(31)), subRow(8702, "new_subscriber", ago(31)));
    expect(cards(container)).toHaveLength(0);
    expect(plain(container)).toHaveLength(2);
    expect(mockPlayAlertOnce).not.toHaveBeenCalled();
    expect(readNotifHistory()["100"]?.map((e) => e.id).sort()).toEqual(["8701", "8702"]);
  });

  it("switch off → no red toast; the global setting decides", async () => {
    window.localStorage.setItem("chatterly:msg-notif:v1", "0");
    mockSettings = settingsWith({ toastMessage: true, bubbleMessage: false });
    const { container } = renderToaster(await loadScreen());
    bump("5006");
    tipBump("5011");
    msg(5007, "plain one");
    expect(cards(container)).toHaveLength(0);
    expect(findToastByText(container, "plain one")).not.toBeNull();
  });

  it("chat already open → no toast", async () => {
    openChat = 777;
    const { container } = renderToaster(await loadScreen());
    bump("5008");
    msg(5008, "seen already");
    expect(container.querySelectorAll("[data-testid$=notif-toast]")).toHaveLength(0);
  });

  it("window in background → no red toast", async () => {
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const { container } = renderToaster(await loadScreen());
    bump("5009");
    expect(cards(container)).toHaveLength(0);
  });

  it("other page (screen not mounted) → badge frames pop no card", async () => {
    const { container } = renderToaster(await loadComponent());
    bump("5018");
    tipBump("5019");
    expect(cards(container)).toHaveLength(0);
  });
});

describe("NotificationToaster — a bad toast never kills the realtime listeners", () => {
  it("one throwing toast card leaves later toasts and the inbox listener alive", async () => {
    mockAccountId = "120";
    const Comp = await loadComponent();
    const { ErrorBoundary } = await import("@/components/ErrorBoundary");
    const store = await import("@/components/toastStore");
    const errSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const Wrapped = () => <ErrorBoundary scope="notification-toaster" fallback={null}><Comp /></ErrorBoundary>;
    const { container } = renderToaster(Wrapped);

    act(() => {
      store.pushToast({
        id: "bad", accountId: "120", typeKey: null, rawType: "x",
        user: { id: 1, name: { boom: true } as unknown as string },
        text: "bad toast", createdAt: Date.now(), bubble: false, href: null, expiresAt: Date.now() + 60_000,
      });
    });

    fire("api2_chat_message", {
      __account_id: "120",
      api2_chat_message: { createdAt: nowIso(), id: 1200, text: "after the bad one", fromUser: { id: 781, name: "Okay" } },
    });
    expect(findToastByText(container, "after the bad one")).not.toBeNull();
    errSpy.mockRestore();
  });
});

describe("purchase.toast + tab.alerts telemetry", () => {
  type Row = { kind: string; meta?: Record<string, unknown> };
  let rows: Row[];
  let unsub = () => {};
  const ON: NotifSettings = { ...DEFAULT_NOTIF_SETTINGS, enabled: true, osPing: false };
  const of = (kind: string) => rows.filter((r) => r.kind === kind).map(({ meta = {} }) => {
    const { docId, seq, ...rest } = meta;
    void docId; void seq;
    return rest;
  });
  const sale = (aid: string, notif: string, fan: number, extra: Record<string, unknown> = {}, env: Record<string, unknown> = {}) =>
    fire("purchase_notified", { __account_id: aid, ...env,
      purchase_notified: { notif_id: notif, fan_id: fan, message_id: 9, amount_cents: 500, created_at: nowIso(), name: "Buyer", ...extra } });
  async function load(screenOn = false): Promise<() => ReactElement> {
    const Toaster = await loadComponent();
    unsub = (await import("@/lib/perfLog")).perfLogSubscribe((e) => { rows.push(e as Row); });
    if (!screenOn) return Toaster;
    const { useMsgNotif } = await import("@/hooks/useMsgNotif");
    function Screen() {
      useMsgNotif();
      return null;
    }
    return function WithScreen() { return <><Toaster /><Screen /></>; };
  }

  beforeEach(() => {
    rows = [];
    mockAccountId = "100";
    mockActive = [{ id: "100", platform: "onlyfans", has_session: true }];
    mockSettings = ON;
  });

  afterEach(() => {
    unsub();
    unsub = () => {};
  });

  describe("purchase.toast", () => {
    it("carries announceMs from __st, ageMs from created_at, source, tier, idle, focus, skew", async () => {
      mockIdle = true;
      vi.spyOn(document, "hasFocus").mockReturnValue(false);
      renderToaster(await load());
      (await import("@/lib/ageClock")).setRelayOffset(0);
      sale("100", "31001", 777, { created_at: new Date(Date.now() - 30_000).toISOString(), source: "live", tier: "fast" },
        { __st: Date.now() - 1_200 });
      const [m, ...more] = of("purchase.toast");
      expect(more).toEqual([]);
      const { announceMs, ageMs, ...rest } = m;
      expect(rest).toEqual({ accountId: "100", source: "live", tier: "fast", idlePaused: true, focused: false,
        skewKnown: true, outcome: "toast" });
      expect(announceMs).toBeGreaterThanOrEqual(1_200);
      expect(announceMs).toBeLessThan(3_000);
      expect(ageMs).toBeGreaterThanOrEqual(30_000);
      expect(ageMs).toBeLessThan(32_000);
    });

    it("no source / tier / __st / created_at → source poll, the rest omitted, skew unknown", async () => {
      vi.spyOn(document, "hasFocus").mockReturnValue(true);
      renderToaster(await load());
      sale("100", "31002", 777, { created_at: null });
      expect(of("purchase.toast")).toEqual([{ accountId: "100", source: "poll", idlePaused: false, focused: true,
        skewKnown: false, outcome: "toast" }]);
    });

    it("a deduped repeat emits none", async () => {
      renderToaster(await load());
      sale("100", "31003", 777, { source: "live" });
      sale("100", "31003", 777, { source: "poll" });
      mockSettings = { ...ON, enabled: false };
      sale("100", "31003", 777);
      expect(of("purchase.toast").map((m) => [m.source, m.outcome])).toEqual([["live", "toast"]]);
    });

    it("a PopNotif card alone counts as toast", async () => {
      mockSettings = { ...ON, toast: { ...ON.toast, purchases: false } };
      vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
      const { container } = renderToaster(await load(true));
      sale("100", "31004", 777);
      expect(container.querySelectorAll('[data-testid="msg-notif-toast"]')).toHaveLength(1);
      expect(container.querySelectorAll('[data-testid="notif-toast"]')).toHaveLength(0);
      expect(of("purchase.toast").map((m) => [m.outcome, m.why])).toEqual([["toast", undefined]]);
    });

    it.each([
      ["alerts off", { ...DEFAULT_NOTIF_SETTINGS, enabled: false }],
      ["purchases box off", { ...DEFAULT_NOTIF_SETTINGS, toast: { ...DEFAULT_NOTIF_SETTINGS.toast, purchases: false } }],
      ["platform off", { ...DEFAULT_NOTIF_SETTINGS, platforms: { ...DEFAULT_NOTIF_SETTINGS.platforms, onlyfans: false } }],
    ])("%s, no card → rail / off", async (_l, s) => {
      mockSettings = { ...s, osPing: false };
      const { container } = renderToaster(await load());
      sale("100", "31005", 777);
      expect(container.querySelector("[data-testid$=notif-toast]")).toBeNull();
      expect(of("purchase.toast").map((m) => [m.outcome, m.why])).toEqual([["rail", "off"]]);
    });

    it("model group leaves the Creator out → rail / inbox", async () => {
      mockAccountId = "720";
      mockActive = [{ id: "720", has_session: true }, { id: "721", has_session: true }];
      setModelGroup("720");
      const { container } = renderToaster(await load());
      sale("721", "31006", 790);
      await waitFor(() => expect(of("purchase.toast").map((m) => [m.outcome, m.why])).toEqual([["rail", "inbox"]]));
      expect(container.querySelector("[data-testid$=notif-toast]")).toBeNull();
    });

    it("picked split leaves the fan out → rail / inbox; the fan in it → toast", async () => {
      setInboxPicks({ "100": 1 });
      const { container, qc } = renderToaster(await load());
      qc.setQueryData(["split-inbox", "100"], splitOf("100"));
      sale("100", "31007", 791);
      sale("100", "31008", 790);
      await waitFor(() => expect(of("purchase.toast")).toHaveLength(2));
      expect(of("purchase.toast").map((m) => [m.outcome, m.why])).toEqual([["rail", "inbox"], ["toast", undefined]]);
      expect(container.querySelectorAll("[data-testid$=notif-toast]")).toHaveLength(1);
    });

    it("a split read still loading: emits once it settles", async () => {
      setInboxPicks({ "100": 1 });
      let release: (v: unknown) => void = () => {};
      mockRelayGet.mockImplementation(() => new Promise((r) => { release = r; }));
      renderToaster(await load());
      sale("100", "31009", 791);
      expect(of("purchase.toast")).toEqual([]);
      await act(async () => { release(splitOf("100")); await new Promise((r) => setTimeout(r, 0)); });
      expect(of("purchase.toast").map((m) => [m.outcome, m.why])).toEqual([["rail", "inbox"]]);
    });

    const buyPush = (notif: string, fan: number) => ({ v: 1, tag: `100:${notif}`, title: "Buyer", body: "Unlocked your PPV — $5",
      type: "purchases", account_id: "100", href: `/messages-pro/100/${fan}?refresh=media&fanTab=Buyer` });

    it("push first, then the frame → one row: push's toast, the frame's source / tier / announceMs", async () => {
      const { container } = renderToaster(await load());
      (await import("@/lib/ageClock")).setRelayOffset(0);
      let took = false;
      act(() => { took = !!pushNotice?.(buyPush("31010", 777)); });
      expect(took).toBe(true);
      expect(of("purchase.toast")).toEqual([]);
      sale("100", "31010", 777, { source: "live", tier: "slow" }, { __st: Date.now() - 500 });
      sale("100", "31010", 777, { source: "poll" });
      expect(container.querySelectorAll("[data-testid$=notif-toast]")).toHaveLength(1);
      const rowsOut = of("purchase.toast");
      expect(rowsOut.map((m) => [m.outcome, m.why, m.source, m.tier])).toEqual([["toast", undefined, "live", "slow"]]);
      expect(rowsOut[0].announceMs).toBeGreaterThanOrEqual(500);
    });

    it("push first with purchase toasts off → the frame emits rail / off, nothing replayed", async () => {
      mockSettings = { ...ON, toast: { ...ON.toast, purchases: false } };
      const { container } = renderToaster(await load());
      act(() => { pushNotice?.(buyPush("31011", 777)); });
      sale("100", "31011", 777, { source: "poll", tier: "fast" });
      expect(container.querySelector("[data-testid$=notif-toast]")).toBeNull();
      expect(of("purchase.toast").map((m) => [m.outcome, m.why, m.tier])).toEqual([["rail", "off", "fast"]]);
    });

    it("frame first, then the push → one row from the frame", async () => {
      const { container } = renderToaster(await load());
      sale("100", "31012", 777, { source: "live" });
      act(() => { pushNotice?.(buyPush("31012", 777)); });
      expect(container.querySelectorAll("[data-testid$=notif-toast]")).toHaveLength(1);
      expect(of("purchase.toast").map((m) => [m.outcome, m.source])).toEqual([["toast", "live"]]);
    });
  });

  describe("tab.alerts", () => {
    const paint = () => act(() => { vi.advanceTimersByTime(50); });
    const settle = (ms: number) => act(async () => { await Promise.resolve(); vi.advanceTimersByTime(ms); });

    it("once after first paint, settings via notifSettings; missing Notification → unsupported", async () => {
      vi.useFakeTimers();
      mockPushLive = true;
      window.history.pushState({}, "", "/messages-pro");
      try {
        renderToaster(await load());
        expect(of("tab.alerts")).toEqual([]);
        paint();
      } finally {
        window.history.pushState({}, "", "/");
      }
      expect(of("tab.alerts")).toEqual([{ enabled: true, toastBuy: true, toastTip: true, saleSound: true, osPing: true,
        perm: "unsupported", push: true, rail: true, msgNotif: true }]);
    });

    it("Notification.permission when the API exists", async () => {
      vi.useFakeTimers();
      vi.stubGlobal("Notification", { permission: "denied" });
      renderToaster(await load());
      paint();
      expect(of("tab.alerts").map((m) => [m.perm, m.rail])).toEqual([["denied", false]]);
    });

    it("a saved settings change re-emits, at most once a minute, latest state wins", async () => {
      vi.useFakeTimers();
      renderToaster(await load());
      paint();
      const { writeNotifSettings, readNotifSettings } = await import("@/lib/notifSettings");
      writeNotifSettings({ ...readNotifSettings(), enabled: false });
      await settle(1_000);
      expect(of("tab.alerts").map((m) => m.enabled)).toEqual([true]);
      writeNotifSettings({ ...readNotifSettings(), toast: { ...readNotifSettings().toast, tip: false } });
      await settle(58_000);
      expect(of("tab.alerts")).toHaveLength(1);
      await settle(2_000);
      expect(of("tab.alerts").map((m) => [m.enabled, m.toastTip])).toEqual([[true, true], [false, false]]);
      writeNotifSettings({ ...readNotifSettings(), osPing: false });
      await settle(30_000);
      expect(of("tab.alerts")).toHaveLength(2);
      await settle(30_000);
      expect(of("tab.alerts").map((m) => m.osPing)).toEqual([true, true, false]);
    });

    it("push going live after paint re-emits push:true; unmount unsubscribes", async () => {
      vi.useFakeTimers();
      const { unmount } = renderToaster(await load());
      paint();
      expect(of("tab.alerts").map((m) => m.push)).toEqual([false]);
      mockPushLive = true;
      act(() => { for (const fn of pushStateFns) fn(); });
      await settle(60_000);
      expect(of("tab.alerts").map((m) => m.push)).toEqual([false, true]);
      unmount();
      expect(pushStateFns.size).toBe(0);
    });

    it("a change event with nothing changed emits none", async () => {
      vi.useFakeTimers();
      renderToaster(await load());
      paint();
      act(() => { window.dispatchEvent(new CustomEvent("chatterly:notif-settings")); });
      await settle(120_000);
      expect(of("tab.alerts")).toHaveLength(1);
    });
  });
});
