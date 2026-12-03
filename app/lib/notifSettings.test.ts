import { afterEach, describe, expect, it } from "vitest";

import { DEFAULT_NOTIF_SETTINGS, readNotifSettings, writeNotifSettings } from "./notifSettings";

const KEY = "chatterly:notif-settings:v1";
const OLD_SAVE = {
  ...DEFAULT_NOTIF_SETTINGS, enabled: false,
  toast: { ...DEFAULT_NOTIF_SETTINGS.toast, message: false, subscribed: false, tip: false, commented: true },
};

afterEach(() => window.localStorage.clear());

const SALES_ONLY = { message: false, purchases: true, tip: true, subscribed: false };

describe("notif settings defaults round 3", () => {
  it.each<[string, unknown, Record<string, boolean>, boolean]>([
    ["nothing saved → sales only", null, { ...SALES_ONLY, commented: false }, true],
    ["saved before round 2 → sales only once, re-enabled, other choices kept", OLD_SAVE,
      { ...SALES_ONLY, commented: true }, true],
    ["saved in round 2 → sales only once, off stays off", { ...OLD_SAVE, toast: { ...OLD_SAVE.toast, message: true }, defaultsRound: 2 },
      { ...SALES_ONLY, commented: true }, false],
    ["saved in round 3 → the user's choice stays", { ...OLD_SAVE, defaultsRound: 3 },
      { message: false, purchases: true, tip: false, subscribed: false, commented: true }, false],
  ])("%s", (_n, stored, toast, enabled) => {
    if (stored) window.localStorage.setItem(KEY, JSON.stringify(stored));
    const s = readNotifSettings();
    expect(s.enabled).toBe(enabled);
    expect(s.toast).toMatchObject(toast);
    expect(s.bubble).toMatchObject(SALES_ONLY);
  });

  it("a save after the migration keeps a turned-on toast on", () => {
    window.localStorage.setItem(KEY, JSON.stringify(OLD_SAVE));
    const s = readNotifSettings();
    writeNotifSettings({ ...s, toast: { ...s.toast, message: true } });
    expect(readNotifSettings().toast.message).toBe(true);
  });
});

describe("sale sound", () => {
  it.each([
    ["old new-message pick carries over", { message: { on: true, sound: "s12" } }, { on: true, sound: "s12" }],
    ["a saved sale pick wins", { message: { on: true, sound: "s12" }, sale: { on: false, sound: "s4" } }, { on: false, sound: "s4" }],
    ["nothing saved → default", undefined, DEFAULT_NOTIF_SETTINGS.sounds.sale],
  ])("%s", (_name, sounds, want) => {
    window.localStorage.setItem(KEY, JSON.stringify({ defaultsRound: 4, sounds }));
    expect(readNotifSettings().sounds.sale).toEqual(want);
  });

  it.each<[string, unknown, boolean]>([
    ["nothing saved → on", null, true],
    ["saved off before round 4 → on once, sound kept", { defaultsRound: 3, sounds: { sale: { on: false, sound: "s4" } } }, true],
    ["saved off in round 4 → stays off", { defaultsRound: 4, sounds: { sale: { on: false, sound: "s4" } } }, false],
  ])("default on: %s", (_name, stored, on) => {
    if (stored) window.localStorage.setItem(KEY, JSON.stringify(stored));
    expect(readNotifSettings().sounds.sale.on).toBe(on);
    if (stored) expect(readNotifSettings().sounds.sale.sound).toBe("s4");
  });
});
