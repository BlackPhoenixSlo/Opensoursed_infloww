import { act, cleanup, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { NotifSettingsPane } from "@/components/NotifSettingsPane";
import PlatformSwitches from "@/components/settings/PlatformSwitches";
import { useNotificationSettings } from "@/hooks/useNotificationSettings";
import { DEFAULT_NOTIF_SETTINGS, readNotifSettings } from "@/lib/notifSettings";

vi.mock("@/lib/alertSounds", async (orig) => ({ ...await orig<typeof import("@/lib/alertSounds")>(), playAlertSound: vi.fn() }));

const KEY = "chatterly:notif-settings:v1";
const saved = () => JSON.parse(localStorage.getItem(KEY)!);

const otherWindowSaved = (s: object) => localStorage.setItem(KEY, JSON.stringify({ ...DEFAULT_NOTIF_SETTINGS, ...s, defaultsRound: 4 }));
const platform = (name: string) => screen.getAllByRole("switch", { name }).at(-1)!;
const { platforms, sounds, toast } = DEFAULT_NOTIF_SETTINGS;

beforeEach(() => localStorage.clear());
afterEach(() => { cleanup(); vi.restoreAllMocks(); localStorage.clear(); });

describe("useNotificationSettings keeps one client copy (NDC2)", () => {
  it("two picks made from the same render both land", () => {
    const { result } = renderHook(() => useNotificationSettings());
    const { setToast, setPro } = result.current;
    act(() => { setToast("tip", false); setPro("purchases", false); });
    expect(saved().toast.tip).toBe(false);
    expect(saved().pro.purchases).toBe(false);
    expect(result.current.settings.toast.tip).toBe(false);
    expect(result.current.settings.pro.purchases).toBe(false);
  });

  it("a pick keeps what another window saved a moment ago", () => {
    const { result } = renderHook(() => useNotificationSettings());
    const { setBubble } = result.current;
    localStorage.setItem(KEY, JSON.stringify({ ...DEFAULT_NOTIF_SETTINGS, osPing: false, defaultsRound: 4 }));
    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { key: KEY, storageArea: localStorage }));
      setBubble("tip", false);
    });
    expect(saved().osPing).toBe(false);
    expect(saved().bubble.tip).toBe(false);
  });

  it("every mounted reader shows the pick at once, and a reload reads it back", async () => {
    const a = renderHook(() => useNotificationSettings());
    const b = renderHook(() => useNotificationSettings());
    act(() => a.result.current.update({ enabled: false }));
    expect(b.result.current.settings).toBe(a.result.current.settings);
    expect(b.result.current.settings.enabled).toBe(false);
    cleanup();
    vi.resetModules();
    const fresh = await import("@/hooks/useNotificationSettings");
    expect(renderHook(() => fresh.useNotificationSettings()).result.current.settings.enabled).toBe(false);
  });

  it("a full localStorage keeps the pick for this tab", () => {
    const { result } = renderHook(() => useNotificationSettings());
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("quota", "QuotaExceededError"); });
    act(() => result.current.update({ osPing: false }));
    expect(result.current.settings.osPing).toBe(false);
    expect(readNotifSettings().osPing).toBe(false);
  });

  it("platform switches: two flips from one render both land, and another window's flip survives before its event arrives", () => {
    render(<PlatformSwitches />);
    act(() => { platform("Fansly").click(); platform("LoyalFans").click(); });
    expect(saved().platforms).toEqual({ ...platforms, fansly: false, loyalfans: false });
    otherWindowSaved({ platforms: { ...platforms, onlyfans: false } });
    fireEvent.click(platform("Fanvue"));
    expect(saved().platforms).toEqual({ ...platforms, onlyfans: false, fanvue: false });
  });

  it("sound picks: two from one render both land, and another window's pick survives before its event arrives", () => {
    render(<NotifSettingsPane />);
    act(() => { screen.getByRole("checkbox", { name: "New PPV sale or tip" }).click(); screen.getByRole("checkbox", { name: "Timed reminder" }).click(); });
    expect(saved().sounds).toEqual({ sale: { ...sounds.sale, on: false }, reminder: { ...sounds.reminder, on: false } });
    otherWindowSaved({ sounds: { ...sounds, sale: { on: false, sound: "s4" } } });
    fireEvent.change(screen.getByRole("combobox", { name: "Timed reminder sound" }), { target: { value: "s3" } });
    expect(saved().sounds).toEqual({ sale: { on: false, sound: "s4" }, reminder: { ...sounds.reminder, sound: "s3" } });
  });

  it("a toast pick keeps another window's toast pick before its event arrives", () => {
    const { result } = renderHook(() => useNotificationSettings());
    otherWindowSaved({ toast: { ...toast, commented: true } });
    act(() => result.current.setToast("tip", false));
    expect(saved().toast).toEqual({ ...toast, commented: true, tip: false });
  });
});
