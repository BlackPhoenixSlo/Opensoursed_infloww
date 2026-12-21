import { afterEach, describe, expect, it, vi } from "vitest";

import { relayNow, setRelayOffset } from "@/lib/ageClock";

import { MONEY_ROWS_CAP, MONEY_TYPES, actionText, fmtMoneyAge, fmtNotifDate, fmtTime, isMoney, moneyArrivalOf, noteMoneyArrival, labelFor, moneyListKey, notifPath, notifTextParts, parseList, renderText, stickerFor, stripLeadingFanName, stripLeadingFanNameParts } from "@/lib/notifText";

describe("renderText", () => {
  const html = 'Hi <a href="x">{NAME}</a><b>sent</b>  you   a <i>$5</i> tip';
  const pairs = { "{NAME}": "Jim" };
  it.each([
    ["", "Hi Jimsent you a $5 tip"],
    [" ", "Hi Jim sent you a $5 tip"],
  ])("tagSep %j", (sep, want) => {
    expect(renderText(html, pairs, sep)).toBe(want);
  });
  it("defaults to the spaced form", () => {
    expect(renderText(html, pairs)).toBe("Hi Jim sent you a $5 tip");
  });
  it("replaces every occurrence of a pair and trims", () => {
    expect(renderText("  {A} and {A} ", { "{A}": "x" })).toBe("x and x");
    expect(renderText("")).toBe("");
  });
});

describe("fmtTime", () => {
  afterEach(() => { vi.useRealTimers(); });
  const now = Date.parse("2026-10-31T12:00:00Z");
  it.each([
    [undefined, ""],
    ["not a date", ""],
    ["2026-10-31T11:59:30Z", "30s ago"],
    ["2026-10-31T11:55:00Z", "5m ago"],
    ["2026-10-31T09:00:00Z", "3h ago"],
    ["2026-10-02T12:00:00Z", "29d ago"],
    ["2026-10-31T12:00:20Z", "0s ago"],
  ])("%s → %j", (iso, want) => {
    vi.useFakeTimers();
    vi.setSystemTime(now);
    expect(fmtTime(iso)).toBe(want);
  });
  it("past 30 days is the date", () => {
    vi.useFakeTimers();
    vi.setSystemTime(now);
    const iso = "2026-09-01T12:00:00Z";
    expect(fmtTime(iso)).toBe(new Date(iso).toLocaleDateString([], { month: "short", day: "numeric" }));
  });
});

describe("fmtMoneyAge", () => {
  const t0 = Date.parse("2026-10-31T12:00:00Z");
  const iso = (ms: number) => new Date(ms).toISOString();
  it.each([
    ["live: createdAt 43s old, arrived 1s ago", iso(t0 - 43_000), t0 - 1_000, "now"],
    ["live: arrived 90s ago", iso(t0 - 120_000), t0 - 90_000, "1m ago"],
    ["live: arrived at T0+60s, clock T0+65s", iso(t0 - 65_000), t0 - 5_000, "now"],
    ["live late: arrived at T0+240s, clock T0+245s", iso(t0 - 245_000), t0 - 5_000, "3m ago"],
    ["feed: createdAt 43s old", iso(t0 - 43_000), undefined, "now"],
    ["feed: createdAt 59s old", iso(t0 - 59_000), undefined, "now"],
    ["feed: createdAt 60s old", iso(t0 - 60_000), undefined, "1m ago"],
    ["feed: createdAt T0, clock T0+65s", iso(t0 - 65_000), undefined, "1m ago"],
    ["feed: createdAt 5m old", iso(t0 - 300_000), undefined, "5m ago"],
    ["feed: createdAt ahead of this clock", iso(t0 + 20_000), undefined, "now"],
    ["no date", undefined, undefined, ""],
  ])("%s", (_n, created, arrived, want) => {
    expect(fmtMoneyAge(created, arrived, t0)).toBe(want);
  });
  it("counts on the relay clock: a PC 5 min ahead still reads a 10s-old feed row as now", () => {
    setRelayOffset(5 * 60_000);
    try {
      expect(fmtMoneyAge(iso(relayNow() - 10_000))).toBe("now");
    } finally {
      setRelayOffset(0);
    }
  });
});

describe("money arrival time", () => {
  afterEach(() => { vi.restoreAllMocks(); });
  it("keeps the first arrival in memory only", () => {
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    const idb = globalThis.indexedDB ? vi.spyOn(globalThis.indexedDB, "open") : null;
    noteMoneyArrival("a1", "n1", 1_000);
    noteMoneyArrival("a1", "n1", 2_000);
    expect(moneyArrivalOf("a1", "n1")).toBe(1_000);
    expect(moneyArrivalOf("a1", 1)).toBeUndefined();
    expect(setItem).not.toHaveBeenCalled();
    if (idb) expect(idb).not.toHaveBeenCalled();
  });
  it("matches numeric and string ids", () => {
    noteMoneyArrival("a2", 42, 5);
    expect(moneyArrivalOf("a2", "42")).toBe(5);
  });
});

describe("fmtNotifDate", () => {
  const local = (...p: [number, number, number, number, number]) => new Date(...p).toISOString();
  it.each([
    [undefined, ""],
    ["not a date", ""],
    [local(2026, 11, 3, 23, 56), "Dec. 3, 2026 at 11:56 PM"],
    [local(2026, 0, 15, 0, 5), "Jan. 15, 2026 at 12:05 AM"],
    [local(2025, 6, 4, 12, 0), "Jul. 4, 2025 at 12:00 PM"],
  ])("%s → %j", (iso, want) => {
    expect(fmtNotifDate(iso)).toBe(want);
  });
});

describe("notifTextParts", () => {
  it.each<[string, string, Record<string, string> | undefined, { text: string; link: boolean }[]]>([
    ["plain", "subscribed to your profile", undefined, [{ text: "subscribed to your profile", link: false }]],
    ["an anchor becomes a link part, its href dropped",
      'has purchased your <a href="/my/chats/chat/1">message</a> for $7.00!', undefined,
      [{ text: "has purchased your ", link: false }, { text: "message", link: true }, { text: " for $7.00!", link: false }]],
    ["other tags are stripped, spaces collapsed", "  sent <b>you</b>\n a tip  ", undefined, [{ text: "sent you a tip", link: false }]],
    ["replace pairs apply first", "tipped {AMOUNT}", { "{AMOUNT}": "$5" }, [{ text: "tipped $5", link: false }]],
    ["an empty anchor leaves no part", 'hi <a href="x"></a>', undefined, [{ text: "hi", link: false }]],
    ["nothing", "", undefined, []],
  ])("%s", (_n, raw, pairs, want) => {
    expect(notifTextParts(raw, pairs)).toEqual(want);
  });
});

describe("notifPath / parseList", () => {
  it.each([
    [null, 0, "/api/of/v2/users/notifications?limit=20&offset=0"],
    ["purchases", 0, "/api/of/v2/users/notifications?limit=20&offset=0&type=purchases"],
    ["tip", 40, "/api/of/v2/users/notifications?limit=20&offset=40&type=tip"],
  ])("notifPath(%j, %j)", (type, offset, want) => {
    expect(notifPath(type, offset)).toBe(want);
  });
  it.each([
    [[{ id: 1 }], [{ id: 1 }]],
    [{ list: [{ id: 2 }] }, [{ id: 2 }]],
    [{ list: "no" }, []],
    [null, []],
    ["x", []],
  ])("parseList(%j)", (raw, want) => {
    expect(parseList(raw)).toEqual(want);
  });
});

describe("stickerFor / labelFor", () => {
  it.each([
    ["message", "💬", "New message"],
    ["purchases", "💰", "Purchase"],
    ["tip", "💸", "Tip received"],
    ["subscribed", "⭐", "New subscriber"],
    ["mentioned", "@", "Mentioned you"],
    ["commented", "💭", "Commented"],
    ["favorited", "♡", "Liked"],
  ] as const)("%s", (k, sticker, label) => {
    expect(stickerFor(k)).toBe(sticker);
    expect(labelFor(k, "raw")).toBe(label);
  });
  it("an unknown type keeps OF's raw type, else a generic label", () => {
    expect(stickerFor(null)).toBe("🔔");
    expect(labelFor(null, "Shift reminder")).toBe("Shift reminder");
    expect(labelFor(null, "")).toBe("Notification");
  });
});

describe("money types", () => {
  it.each([
    ["tip", true, ["notif-list", "acc", "tip"]],
    ["purchases", true, ["notif-list", "acc", "purchases"]],
    ["message", false, null],
    [null, false, null],
  ] as const)("%s", (k, money, key) => {
    expect(isMoney(k)).toBe(money);
    expect(moneyListKey("acc", k)).toEqual(key);
  });
  it("MONEY_TYPES is exactly the money keys; the cap is 50", () => {
    expect([...MONEY_TYPES].sort()).toEqual(["purchases", "tip"]);
    expect(MONEY_ROWS_CAP).toBe(50);
  });
});

describe("actionText", () => {
  it.each([
    ["Juan juan @u207252302 subscribed to your profile!", { name: "Juan juan", username: "u207252302" }, "subscribed to your profile!"],
    ["Juan juan subscribed", { name: "Juan juan" }, "subscribed"],
    ["hey there", { name: "Juan" }, "hey there"],
    ["Ann", { name: "Ann" }, "Ann"],
    ["tipped you $5", null, "tipped you $5"],
    ["A.b (x) liked", { name: "A.b (x)" }, "liked"],
  ])("%s", (text, user, want) => expect(actionText(text, user)).toBe(want));
});

describe("stripLeadingFanName", () => {
  it.each([
    ["Quartz Pilot purchased your content for $20.00", "Quartz Pilot", "purchased your content for $20.00"],
    ["Orchid Wanderer\u00a0sent you a $3.00 tip", " Orchid Wanderer ", "sent you a $3.00 tip"],
    ["Alice sent a tip", "Al", "Alice sent a tip"],
    ["subscribed to your profile", "Sean N.", "subscribed to your profile"],
    ["Quartz Pilot", "Quartz Pilot", "Quartz Pilot"],
    ["sent you a tip", "", "sent you a tip"],
    ["sent you a tip", null, "sent you a tip"],
  ])("%s / %j → %s", (text, name, want) => expect(stripLeadingFanName(text, name)).toBe(want));
});

describe("stripLeadingFanNameParts", () => {
  const t = (text: string, link = false) => ({ text, link });
  it.each([
    ["name then text", [t("Anna sent you a tip")], "Anna", [t("sent you a tip")]],
    ["prefix of a word kept", [t("Anna sent you a tip")], "Ann", [t("Anna sent you a tip")]],
    ["nbsp after the name", [t("Anna\u00a0bought "), t("a post", true)], "Anna", [t("bought "), t("a post", true)]],
    ["empty name", [t("Anna sent")], "", [t("Anna sent")]],
    ["null name", [t("Anna sent")], null, [t("Anna sent")]],
    ["text equal to the name kept", [t("Anna")], "Anna", [t("Anna")]],
    ["name-only first part dropped", [t("Anna "), t("bought your post", true)], "Anna", [t("bought your post", true)]],
    ["link first part untouched", [t("Anna", true), t(" sent")], "Anna", [t("Anna", true), t(" sent")]],
    ["no parts", [], "Anna", []],
  ])("%s", (_label, parts, name, want) => expect(stripLeadingFanNameParts(parts, name)).toEqual(want));
});
