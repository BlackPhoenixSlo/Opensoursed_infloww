import { can } from "@/lib/platformTable";
import { isFutureSchedule, localDatetimeToIso } from "@/lib/scheduleHistory";

import type { MassCtx, MassForm } from "./massMessageReducer";

export type MassSubmit = "publish" | "save";

export const MASS_SCHEDULE_ONLY = "Schedule it: this Creator's Live check covers scheduling only";
export const MASS_NO_SCHEDULE = "This Creator's Live check doesn't cover scheduling";
export const SCHEDULE_PAST = "Pick a time in the future";
export const SAVE_NO_DATE = "Save keeps no date: clear it, or Publish to schedule";
export const SAVE_NO_UNSEND = "Save keeps no auto-unsend: clear it, or Publish";

export const THRESHOLDS_ONLINE_LATER =
  "Thresholds with 'Only fans online right now' resolve the online list at send time: send now, or turn off online-only to schedule.";
export const THRESHOLDS_ONLINE_EXPIRED =
  "OnlyFans' online list holds active subscribers only, so 'Expired over' can't combine with online-only.";

export const UNREAD_MAX = 1000;
export const UNREAD_OVER_MAX = "Fans with unread messages: up to 1,000";
export const RECENT_SENT_BLANK = "Set how recent: days or hours for 'sent recently'";

export type GateForm = Pick<
  MassForm, "platform" | "schedule" | "onlineOnly" | "minTotalSpent" | "minTipped" | "subscribedOverMonths" | "expiredOverDays"
  | "unreadLimit" | "smartInclude" | "unsendAfterHours" | "recentSentOn" | "recentSentDays" | "excludeRepliedHours"
>;

export function filterNum(s: string): number | null {
  const n = Number(s);
  return s.trim() !== "" && Number.isFinite(n) && n > 0 ? n : null;
}

export function massFiltersApply(f: Pick<MassForm, "platform">): boolean {
  return can(f.platform, "online_subscribers");
}

export function addsFans(f: Pick<MassForm, "smartInclude">): boolean {
  return f.smartInclude.size === 0;
}

export function hasThresholds(f: Pick<GateForm, "minTotalSpent" | "minTipped" | "subscribedOverMonths" | "expiredOverDays">): boolean {
  return [f.minTotalSpent, f.minTipped, f.subscribedOverMonths, f.expiredOverDays].some((v) => filterNum(v) !== null);
}

const wholeNum = (s: string) => Math.floor(filterNum(s) ?? 0);

export function recentSentHours(f: Pick<MassForm, "recentSentDays" | "excludeRepliedHours">): number {
  return wholeNum(f.recentSentDays) * 24 + wholeNum(f.excludeRepliedHours);
}

export function disabledReason(
  f: GateForm, ctx: Pick<MassCtx, "sendNow" | "schedule">, action: MassSubmit, now: Date = new Date(),
): string | null {
  if (action === "publish") {
    if (!f.schedule && !ctx.sendNow) return MASS_SCHEDULE_ONLY;
    if (f.schedule && !ctx.schedule) return MASS_NO_SCHEDULE;
    if (f.schedule && !localDatetimeToIso(f.schedule)) return "Invalid schedule date";
    if (f.schedule && !isFutureSchedule(f.schedule, now)) return SCHEDULE_PAST;
  } else {
    if (!ctx.schedule) return MASS_NO_SCHEDULE;
    if (f.schedule) return SAVE_NO_DATE;
    if (massFiltersApply(f) && filterNum(f.unsendAfterHours) !== null) return SAVE_NO_UNSEND;
  }
  if (massFiltersApply(f) && f.onlineOnly && hasThresholds(f)) {
    if (f.schedule || action === "save") return THRESHOLDS_ONLINE_LATER;
    if (filterNum(f.expiredOverDays) !== null) return THRESHOLDS_ONLINE_EXPIRED;
  }
  if (massFiltersApply(f) && addsFans(f) && (filterNum(f.unreadLimit) ?? 0) > UNREAD_MAX) return UNREAD_OVER_MAX;
  if (massFiltersApply(f) && f.recentSentOn && recentSentHours(f) === 0) return RECENT_SENT_BLANK;
  return null;
}
