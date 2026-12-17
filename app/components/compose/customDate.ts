import {
  dayAllowed, dayKey, joinValue, pad, setTimePart, shiftMonth, splitValue, timeKey,
} from "@/components/ui/ifDateValue";
import { isFutureSchedule } from "@/lib/scheduleHistory";

export type DateTab = "date" | "time";

export interface CustomDate {
  tab: DateTab;
  month: string;
  day: string;
  hour: number;
  minute: number;
  pm: boolean;
  min: string;
}

export type Action =
  | { type: "tab"; tab: DateTab }
  | { type: "month"; by: number }
  | { type: "day"; day: string }
  | { type: "hour"; hour: number }
  | { type: "minute"; minute: number }
  | { type: "meridiem"; pm: boolean };

export function initCustomDate(value: string, now: Date): CustomDate {
  const set = splitValue("datetime-local", value);
  const day = set.day || dayKey(now);
  const time = set.day ? set.time || "00:00" : timeKey(now);
  const h = Number(time.slice(0, 2));
  return { tab: "date", month: day.slice(0, 7), day, hour: h % 12 || 12, minute: Number(time.slice(3, 5)), pm: h >= 12, min: dayKey(now) };
}

export function customDateReducer(state: CustomDate, action: Action): CustomDate {
  switch (action.type) {
    case "tab":
      return { ...state, tab: action.tab };
    case "month":
      return { ...state, month: shiftMonth(state.month, action.by) };
    case "day":
      if (!dayAllowed(action.day, state.min)) return state;
      return { ...state, day: action.day, month: action.day.slice(0, 7) };
    case "hour":
      return { ...state, hour: action.hour };
    case "minute":
      return { ...state, minute: action.minute };
    case "meridiem":
      return { ...state, pm: action.pm };
  }
}

export function toSchedule(s: CustomDate): string {
  const time = setTimePart(setTimePart("", "h", (s.hour % 12) + (s.pm ? 12 : 0)), "m", s.minute);
  return joinValue("datetime-local", s.day, time);
}

export const canSubmit = (s: CustomDate, now: Date) => isFutureSchedule(toSchedule(s), now);

export const dateTabLabel = (s: CustomDate) => new Date(`${s.day}T00:00`).toLocaleString("en-US", { month: "long", day: "numeric" });
export const timeTabLabel = (s: Pick<CustomDate, "hour" | "minute" | "pm">) =>
  `${s.hour}:${pad(s.minute)} ${s.pm ? "PM" : "AM"}`;

export function scheduleLabel(value: string): string {
  const s = initCustomDate(value, new Date());
  return `${s.day} ${timeTabLabel(s)}`;
}
