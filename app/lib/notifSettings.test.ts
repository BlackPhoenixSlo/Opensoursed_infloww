import { afterEach, describe, expect, it, vi } from "vitest";

import { runIdentityResets } from "@/lib/identityReset";
import {
  DEFAULT_NOTIF_SETTINGS, appendNotifHistory, clearNotifHistory, markNotifHistoryResponded, platformOn, readNotifHistory, readNotifResponded,
  mapOfTypeToKey, readNotifSettings, respondedAfter, writeNotifSettings,
} from "./notifSettings";

const KEY = "chatterly:notif-settings:v1";
const OLD_SAVE = {
  ...DEFAULT_NOTIF_SETTINGS, enabled: false,
  toast: { ...DEFAULT_NOTIF_SETTINGS.toast, message: false, subscribed: false, tip: false, commented: true },
};

afterEach(() => { window.localStorage.clear(); clearNotifHistory(); });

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

describe("markNotifHistoryResponded", () => {
  const T = Date.now() - 60_000;
  const row = (id: string, typeKey: "message" | "tip" | "subscribed", fan: number, at: number) => appendNotifHistory({
    id, accountId: "a1", type: typeKey, typeKey, user: { id: fan, name: `Fan ${fan}` }, text: "x", createdAt: new Date(at).toISOString(),
  });

  it("marks every type of that Fan's rows up to the reply, not later ones or other Fans", () => {
    row("m", "message", 7, T);
    row("t", "tip", 7, T + 1);
    row("late", "subscribed", 7, T + 10_000);
    row("other", "tip", 8, T);
    markNotifHistoryResponded("a1", 7, "Kim", T + 5_000);
    const by = Object.fromEntries(readNotifHistory().a1.map((n) => [n.id, n.respondedBy]));
    expect(by).toEqual({ m: "Kim", t: "Kim", late: undefined, other: undefined });
  });

  it("notifies listeners without rewriting unchanged history", async () => {
    row("m", "message", 7, T);
    markNotifHistoryResponded("a1", 7, "First", T + 1);
    await Promise.resolve();
    const changed = vi.fn();
    const writes = vi.spyOn(Storage.prototype, "setItem");
    window.addEventListener("chatterly:notif-history", changed);
    try {
      markNotifHistoryResponded("a1", 7, "Latest", T + 2);
      await Promise.resolve();
      expect(writes.mock.calls.map(([key]) => key)).not.toContain("chatterly:notif-history:v1");
      expect(changed).toHaveBeenCalledOnce();
      expect(respondedAfter(readNotifResponded(), "a1", 7, T)).toBe("Latest");
    } finally {
      writes.mockRestore();
      window.removeEventListener("chatterly:notif-history", changed);
    }
  });

  it("keeps the reply for feed rows: only rows that arrived before it count as responded", () => {
    markNotifHistoryResponded("a1", 7, "Kim", T);
    const map = readNotifResponded();
    expect(respondedAfter(map, "a1", 7, T - 1)).toBe("Kim");
    expect(respondedAfter(map, "a1", "7" as unknown as number, T)).toBe("Kim");
    expect(respondedAfter(map, "a1", 7, T + 1)).toBeUndefined();
    expect(respondedAfter(map, "a1", 8, T - 1)).toBeUndefined();
    expect(respondedAfter(map, "a1", undefined, T - 1)).toBeUndefined();
  });
});

describe("notif history memory store", () => {
  const append = (aid: string, i: number) => appendNotifHistory({
    id: `n${i}`, accountId: aid, type: "message", typeKey: "message", user: { id: i }, text: "x",
    createdAt: new Date(Date.now() - 60_000 + i).toISOString(),
  });

  it("appends and marks responded with zero localStorage reads or writes", () => {
    const sets = vi.spyOn(Storage.prototype, "setItem");
    const gets = vi.spyOn(Storage.prototype, "getItem");
    try {
      for (let i = 0; i < 100; i++) append("a1", i);
      for (let i = 0; i < 100; i++) markNotifHistoryResponded("a1", i, "Kim");
      readNotifHistory();
      readNotifResponded();
      expect(sets).not.toHaveBeenCalled();
      expect(gets).not.toHaveBeenCalled();
    } finally {
      sets.mockRestore();
      gets.mockRestore();
    }
  });

  it("caps each account at 100 newest rows, keeps order, leaves other accounts alone", () => {
    for (let i = 0; i < 250; i++) append("a1", i);
    append("a2", 0);
    const h = readNotifHistory();
    expect(h.a1).toHaveLength(100);
    expect(h.a1[0].id).toBe("n249");
    expect(h.a1[99].id).toBe("n150");
    expect(h.a2.map((n) => n.id)).toEqual(["n0"]);
  });

  it("drops rows older than 7 days and inserts late arrivals in time order", () => {
    appendNotifHistory({ id: "old", accountId: "a1", type: "tip", typeKey: "tip", user: {}, text: "x", createdAt: new Date(Date.now() - 8 * 86_400_000).toISOString() });
    append("a1", 5);
    append("a1", 1);
    append("a1", 9);
    expect(readNotifHistory().a1.map((n) => n.id)).toEqual(["n9", "n5", "n1"]);
  });

  it.each<[string, [string, string[]][], [string, string[]]]>([
    ["a raw toast id, then the tip under its chat id naming it", [["900", []], ["m1", ["900"]]], ["900", ["m1"]]],
    ["the chat id, then a row naming it among others", [["m1", []], ["900", ["m1"]]], ["m1", ["900"]]],
    ["the same tip under two canonical ids", [["m1", ["900"]], ["900", ["m1"]]], ["m1", ["900"]]],
  ])("one tip, %s → one history row holding every id", (_l, rows, want) => {
    for (const [id, alsoIds] of rows) {
      appendNotifHistory({ id, ...(alsoIds.length ? { alsoIds } : {}), accountId: "a1", type: "tip", typeKey: "tip", user: { id: 7 }, text: "x", createdAt: new Date().toISOString() });
    }
    expect(readNotifHistory().a1.map((n) => [n.id, n.alsoIds ?? []])).toEqual([want]);
  });

  it("identity reset clears history and responded marks", () => {
    append("a1", 1);
    markNotifHistoryResponded("a1", 1, "Kim");
    runIdentityResets();
    expect(readNotifHistory()).toEqual({});
    expect(readNotifResponded()).toEqual({});
  });
});

describe("platformOn", () => {
  const fanslyOff = { platforms: { ...DEFAULT_NOTIF_SETTINGS.platforms, fansly: false } };
  const ofOff = { platforms: { ...DEFAULT_NOTIF_SETTINGS.platforms, onlyfans: false } };
  it.each<[string, { platforms: typeof DEFAULT_NOTIF_SETTINGS.platforms }, { platform?: string } | undefined, boolean]>([
    ["no account = OnlyFans", DEFAULT_NOTIF_SETTINGS, undefined, true],
    ["no account, OnlyFans off", ofOff, undefined, false],
    ["no platform field = OnlyFans", DEFAULT_NOTIF_SETTINGS, {}, true],
    ["no platform field, OnlyFans off", ofOff, {}, false],
    ["Fansly on", DEFAULT_NOTIF_SETTINGS, { platform: "fansly" }, true],
    ["Fansly off", fanslyOff, { platform: "fansly" }, false],
    ["Fansly off leaves OnlyFans on", fanslyOff, { platform: "onlyfans" }, true],
    ["unrecognised platform = off", DEFAULT_NOTIF_SETTINGS, { platform: "myspace" }, false],
  ])("%s", (_n, s, account, want) => {
    expect(platformOn(s, account as never)).toBe(want);
  });
});

describe("mapOfTypeToKey paid types", () => {
  it.each(["paided_message", "paided_post", "purchases"])("%s → purchases", (t) => {
    expect(mapOfTypeToKey(t)).toBe("purchases");
  });
});
