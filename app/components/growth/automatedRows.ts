import { type NudgeSlots } from "@/hooks/useNudgeConfig";
import { fmtPrice } from "@/lib/format";

import { dayKey } from "./frameDates";
import { extrasOfPayload } from "./SmartMessageFields";
import { SM, SM_AUTOMATED_COLUMNS } from "./smartMessagesControls";

export type ColumnLabel = (typeof SM_AUTOMATED_COLUMNS)[number]["label"];

export function statusOf(on: boolean, payload?: Record<string, unknown>, now: number = Date.now()): string {
  if (!on) return SM.statusCanceled.label;
  const { starts_at, ends_at } = extrasOfPayload(payload);
  if (starts_at && Date.parse(starts_at) > now) return SM.statusScheduled.label;
  if (ends_at && Date.parse(ends_at) <= now) return SM.statusCompleted.label;
  return SM.statusActive.label;
}

export function slotLines(slots: NudgeSlots | undefined): string[] {
  return Object.values(slots ?? {})
    .flatMap((bucket) => Object.values(bucket ?? {}).flatMap((entry) => entry?.text ?? []))
    .map((t) => t.trim())
    .filter(Boolean);
}

const textOf = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v.trim() : null);

const strings = (xs: unknown): string[] =>
  (Array.isArray(xs) ? xs : [xs]).map(textOf).filter((t): t is string => t !== null);

const followUpTexts = (xs: unknown): string[] =>
  (Array.isArray(xs) ? xs : [])
    .map((f) => textOf(f && typeof f === "object" ? (f as Record<string, unknown>).text : f))
    .filter((t): t is string => t !== null);

export function welcomeLines(message: unknown, fallback: string, followUps?: unknown): string[] {
  const lines = strings(message);
  return [...(lines.length > 0 ? lines : [fallback]), ...followUpTexts(followUps)];
}

export function payloadLines(payload: Record<string, unknown> | undefined, fallback: string): string[] {
  const msgs = Array.isArray(payload?.messages) ? payload.messages : [];
  const lines = msgs.flatMap((m) => {
    if (!m || typeof m !== "object") return [];
    const rec = m as Record<string, unknown>;
    return [...(Array.isArray(rec.variants) ? strings(rec.variants) : []), ...followUpTexts(rec.follow_ups)];
  });
  return lines.length > 0 ? lines : [textOf(payload?.text) ?? fallback];
}

export function extrasCells(payload: Record<string, unknown>, timeZone: string | null): Partial<Record<ColumnLabel, string>> {
  const x = extrasOfPayload(payload);
  const n = x.media_ids?.length ?? 0;
  return {
    "Attachment(s)": n ? `${n} media` : "--",
    Price: x.price_cents ? fmtPrice(x.price_cents) : "--",
    "Start date": shortDate(x.starts_at ?? null, timeZone) ?? "--",
    "End date": shortDate(x.ends_at ?? null, timeZone) ?? "--",
  };
}

export function shortDate(iso: string | null, timeZone: string | null): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? null
    : d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: timeZone ?? undefined });
}

export function dayOf(iso: string | null, timeZone: string | null): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : dayKey(d, timeZone);
}
