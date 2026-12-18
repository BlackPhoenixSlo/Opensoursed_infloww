import { describe, expect, it } from "vitest";

import { initMassForm, validateMass, type MassCtx, type MassForm } from "./massMessageReducer";
import {
  disabledReason, MASS_NO_SCHEDULE, RECENT_SENT_BLANK, SAVE_NO_DATE, SAVE_NO_UNSEND, SCHEDULE_PAST, THRESHOLDS_ONLINE_EXPIRED, THRESHOLDS_ONLINE_LATER, UNREAD_OVER_MAX,
  type MassSubmit,
} from "./massSendGate";

const ctx: MassCtx = { broadcastCount: 2, sensitive: false, sendNow: true, schedule: true, lists: "ready" };
const AT = "2030-01-01T10:00";
const FILTERS: Record<string, Partial<MassForm>> = {
  none: {},
  one: { minTipped: "20" },
  months: { subscribedOverMonths: "2" },
  expired: { expiredOverDays: "60" },
};

type Row = [keyof typeof FILTERS, boolean, boolean, MassSubmit, boolean, string | null];
const rows: Row[] = [];
for (const all of [false, true]) {
  rows.push(
    ["none", false, false, "publish", all, null],
    ["none", true, false, "publish", all, null],
    ["none", true, true, "publish", all, null],
    ["none", true, false, "save", all, null],
    ["one", false, false, "publish", all, null],
    ["one", false, true, "publish", all, null],
    ["one", false, false, "save", all, null],
    ["one", true, false, "publish", all, null],
    ["one", true, true, "publish", all, THRESHOLDS_ONLINE_LATER],
    ["one", true, false, "save", all, THRESHOLDS_ONLINE_LATER],
    ["months", true, true, "publish", all, THRESHOLDS_ONLINE_LATER],
    ["expired", false, true, "publish", all, null],
    ["expired", false, false, "save", all, null],
    ["expired", true, false, "publish", all, THRESHOLDS_ONLINE_EXPIRED],
    ["expired", true, true, "publish", all, THRESHOLDS_ONLINE_LATER],
    ["expired", true, false, "save", all, THRESHOLDS_ONLINE_LATER],
    ["none", false, true, "save", all, SAVE_NO_DATE],
    ["one", true, true, "save", all, SAVE_NO_DATE],
  );
}

describe("disabledReason mirrors threshold_refusal", () => {
  it.each(rows)("filters=%s online=%s schedule=%s %s allModels=%s -> %s", (filters, online, schedule, action, all, want) => {
    const f: MassForm = {
      ...initMassForm(all ? null : "acc1"), allModels: all, text: "hi",
      ...FILTERS[filters], onlineOnly: online, schedule: schedule ? AT : "",
    };
    expect(disabledReason(f, ctx, action)).toBe(want);
    if (action === "publish") expect(validateMass(f, ctx)).toBe(want);
  });

  it("wording is the server's, verbatim", () => {
    expect(THRESHOLDS_ONLINE_LATER).toBe(
      "Thresholds with 'Only fans online right now' resolve the online list at send time: send now, or turn off online-only to schedule.",
    );
    expect(THRESHOLDS_ONLINE_EXPIRED).toBe(
      "OnlyFans' online list holds active subscribers only, so 'Expired over' can't combine with online-only.",
    );
  });

  it("a sender without online lists sends neither, so nothing to refuse", () => {
    const f: MassForm = { ...initMassForm("fs1", "fansly"), text: "hi", minTipped: "20", onlineOnly: true, schedule: AT };
    expect(disabledReason(f, ctx, "publish")).toBeNull();
    expect(disabledReason({ ...f, schedule: "" }, ctx, "save")).toBeNull();
  });

  it.each<[string, Partial<MassForm>, string | null]>([
    ["auto-unsend set: Save refuses, the server never unsends a saved send", { unsendAfterHours: "2" }, SAVE_NO_UNSEND],
    ["auto-unsend empty: Save allowed", { unsendAfterHours: "" }, null],
    ["auto-unsend on fansly (never sent there): Save allowed", { platform: "fansly", unsendAfterHours: "2" }, null],
  ])("%s", (_n, over, want) => {
    const f: MassForm = { ...initMassForm("acc1"), text: "hi", ...over };
    expect(disabledReason(f, ctx, "save")).toBe(want);
    expect(disabledReason(f, ctx, "publish")).toBeNull();
  });

  it.each<[boolean, boolean, string | null]>([
    [false, false, MASS_NO_SCHEDULE],
    [true, false, MASS_NO_SCHEDULE],
    [false, true, null],
  ])("save is scheduling: sendNow=%s schedule=%s -> %s", (sendNow, schedule, want) => {
    const f: MassForm = { ...initMassForm("acc1"), text: "hi" };
    expect(disabledReason(f, { sendNow, schedule }, "save")).toBe(want);
  });

  it.each<[string, string | null]>([
    ["2026-12-17T10:01", null],
    ["2026-12-17T10:00", SCHEDULE_PAST],
    ["2026-12-16T23:00", SCHEDULE_PAST],
  ])("publish checks the schedule is still ahead of now: %s -> %s", (schedule, want) => {
    const f: MassForm = { ...initMassForm("acc1"), text: "hi", schedule };
    expect(disabledReason(f, ctx, "publish", new Date(2026, 11, 17, 10, 0, 30))).toBe(want);
  });

  it("zero or blank filters are unset", () => {
    const f: MassForm = { ...initMassForm("acc1"), text: "hi", minTipped: "0", minTotalSpent: "", onlineOnly: true, schedule: AT };
    expect(disabledReason(f, ctx, "publish")).toBeNull();
  });

  it.each<[string, Partial<MassForm>, string | null]>([
    ["on, blank: refused", { recentSentOn: true, recentSentDays: "", excludeRepliedHours: "" }, RECENT_SENT_BLANK],
    ["on, 0 d + 0 h: refused", { recentSentOn: true, recentSentDays: "0", excludeRepliedHours: "0" }, RECENT_SENT_BLANK],
    ["on, 1 d", { recentSentOn: true, recentSentDays: "1" }, null],
    ["on, 26 h", { recentSentOn: true, excludeRepliedHours: "26" }, null],
    ["off, blank", { recentSentOn: false }, null],
    ["on, blank on fansly (never sent there)", { platform: "fansly", recentSentOn: true }, null],
  ])("recently sent %s", (_n, over, want) => {
    const f: MassForm = { ...initMassForm("acc1"), text: "hi", ...over };
    expect(disabledReason(f, ctx, "publish")).toBe(want);
    expect(validateMass(f, ctx)).toBe(want);
  });

  it.each<[string, Partial<MassForm>, string | null]>([
    ["1", { unreadLimit: "1" }, null],
    ["1000", { unreadLimit: "1000" }, null],
    ["1001", { unreadLimit: "1001" }, UNREAD_OVER_MAX],
    ["1001 on fansly (no extras there)", { platform: "fansly", unreadLimit: "1001" }, null],
    ["1001 with a Smart List include (extras off)", { unreadLimit: "1001", smartInclude: new Set([1]) }, null],
  ])("unread limit %s", (_n, over, want) => {
    const f: MassForm = { ...initMassForm("acc1"), text: "hi", ...over };
    expect(disabledReason(f, ctx, "publish")).toBe(want);
    expect(disabledReason(f, ctx, "save")).toBe(want);
  });
});
