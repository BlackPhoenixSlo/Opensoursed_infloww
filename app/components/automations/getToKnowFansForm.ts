import { sentState, withSent, type Saved, type SentState } from "@/components/automations/sentDraft";
import type { AutomationKind, AutomationRule, RuleDraft, RulePatch } from "@/hooks/useAutomations";
import type { VaultMedia } from "@/lib/relay";

import {
  buildTuning, draftOf, firstTuningError, tuningMetaOf, tuningReducer, type TuningAction, type TuningDraft, type TuningMeta,
} from "./welcomeTuning";

export interface OfferDraft { label: string; ref: string; caption: string }

export interface GtkfDraft {
  cutoff: string;
  media: VaultMedia[];
  caption: string;
  price: string;
  offers: OfferDraft[];
  prices: string;
  tuning: TuningDraft | null;
}

type FieldKey = Exclude<keyof GtkfDraft, "tuning" | "offers">;

export const OFFERS_MAX = 6;
export const PRICES_MAX = 4;
export const LABEL_MAX = 40;
export const OFFER_CAPTION_MAX = 500;
const REF = /^(vf|of):[1-9][0-9]*$/;

export type GtkfState = SentState<GtkfDraft>;

export type GtkfEdit =
  | { [K in FieldKey]: { type: "field"; k: K; v: GtkfDraft[K] } }[FieldKey]
  | { type: "tuning"; a: TuningAction }
  | { type: "offer_add" }
  | { type: "offer_del"; i: number }
  | { type: "offer_set"; i: number; k: keyof OfferDraft; v: string };

export type GtkfAction = GtkfEdit | Saved;

export interface RuleLimits { cutMin: number; cutMax: number; priceMin: number; priceMax: number; tuning: TuningMeta | null }

const toCents = (dollars: number) => Math.round(dollars * 100);
const toDollars = (cents: number) => Math.round(cents) / 100;

const knobOf = (meta: AutomationKind, key: string) => meta.knobs.find((k) => k.key === key);

export function limitsOf(meta: AutomationKind): RuleLimits {
  const cut = knobOf(meta, "max_fan_messages");
  const price = knobOf(meta, "closing_ppv_price_cents");
  return {
    cutMin: cut?.min ?? 3, cutMax: cut?.max ?? 100,
    priceMin: toDollars(price?.min ?? 300), priceMax: toDollars(price?.max ?? 20_000),
    tuning: tuningMetaOf(knobOf(meta, "tuning")),
  };
}

const str = (v: unknown) => (typeof v === "string" ? v : "");

function offersOf(raw: unknown): OfferDraft[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter((r): r is Record<string, unknown> => !!r && typeof r === "object")
    .map((r) => ({ label: str(r.label), ref: str(r.ref), caption: str(r.caption) }));
}

export function parsePrices(text: string, l: Pick<RuleLimits, "priceMin" | "priceMax">): number[] | null {
  const parts = text.split(/[\s,]+/).filter(Boolean);
  const nums = parts.map(Number);
  if (parts.length > PRICES_MAX || new Set(nums).size !== nums.length) return null;
  return nums.every((n) => Number.isInteger(n) && n >= l.priceMin && n <= l.priceMax) ? nums : null;
}

export function initState(stored: Record<string, unknown> | undefined, meta: AutomationKind): GtkfState {
  const p = stored ?? {};
  const tuning = limitsOf(meta).tuning;
  return sentState({
    cutoff: String(p.max_fan_messages ?? knobOf(meta, "max_fan_messages")?.default ?? 10),
    media: (Array.isArray(p.closing_ppv_media_ids) ? p.closing_ppv_media_ids : [])
      .map((id) => ({ id: Number(id), type: "photo" }) as VaultMedia),
    caption: String(p.closing_ppv_text ?? knobOf(meta, "closing_ppv_text")?.default ?? ""),
    price: String(toDollars(Number(p.closing_ppv_price_cents ?? knobOf(meta, "closing_ppv_price_cents")?.default ?? 1000))),
    offers: offersOf(p.closing_offers),
    prices: Array.isArray(p.closing_prices) ? p.closing_prices.join(", ") : "",
    tuning: tuning && draftOf(p.tuning, p.history_tail, tuning),
  });
}

export function invalidReason(d: GtkfDraft, l: RuleLimits): string | null {
  const cutoffN = Number(d.cutoff);
  const priceN = Number(d.price);
  if (!Number.isInteger(cutoffN) || cutoffN < l.cutMin || cutoffN > l.cutMax) return `Message cutoff: ${l.cutMin} to ${l.cutMax}.`;
  if (d.price.trim() === "" || !Number.isFinite(priceN) || priceN < l.priceMin || priceN > l.priceMax) {
    return `Price: $${l.priceMin} to $${l.priceMax}.`;
  }
  if (parsePrices(d.prices, l) === null) {
    return `Price arms: up to ${PRICES_MAX} different whole-dollar prices, $${l.priceMin} to $${l.priceMax}.`;
  }
  if (d.offers.length > OFFERS_MAX) return `Offers: at most ${OFFERS_MAX}.`;
  const labels = d.offers.map((o) => o.label.trim().toLowerCase());
  for (const [i, o] of d.offers.entries()) {
    if (!labels[i] || labels[i].length > LABEL_MAX) return `Offer ${i + 1}: a label, 1 to ${LABEL_MAX} characters.`;
    if (!REF.test(o.ref)) return `Offer ${i + 1}: pick a folder.`;
    if (o.caption.length > OFFER_CAPTION_MAX) return `Offer ${i + 1}: caption at most ${OFFER_CAPTION_MAX} characters.`;
  }
  if (new Set(labels).size !== labels.length) return "Offers: labels must be different.";
  return d.tuning && l.tuning ? firstTuningError(d.tuning, l.tuning) : null;
}

// The PATCH replaces the payload, so send the stored one back with only this page's fields changed.
export function buildPayload(d: GtkfDraft, payload: Record<string, unknown>, tuning: TuningMeta | null): Record<string, unknown> {
  const t = d.tuning && tuning ? buildTuning(d.tuning, tuning) : null;
  const drop = new Set(["closing_offers", "closing_prices", ...(t ? ["tuning", "history_tail"] : [])]);
  const kept = Object.fromEntries(Object.entries(payload).filter(([k]) => !drop.has(k)));
  const prices = d.prices.split(/[\s,]+/).filter(Boolean).map(Number);
  return {
    ...kept,
    max_fan_messages: Number(d.cutoff),
    closing_ppv_media_ids: d.media.map((m) => m.id),
    closing_ppv_text: d.caption,
    closing_ppv_price_cents: toCents(Number(d.price)),
    ...(d.offers.length ? { closing_offers: d.offers.map((o) => ({ label: o.label.trim(), ref: o.ref, caption: o.caption.trim() })) } : {}),
    ...(prices.length ? { closing_prices: prices } : {}),
    ...(t && Object.keys(t).length ? { tuning: t } : {}),
  };
}

export type RuleSave = { id: number; patch: RulePatch } | { create: RuleDraft };

// A Save with no rule yet creates it parked, so Save never turns the automation on.
export function ruleSave(d: GtkfDraft, rule: AutomationRule | null, meta: AutomationKind, accountId: string): RuleSave {
  const tuning = limitsOf(meta).tuning;
  if (rule) return { id: rule.id, patch: { payload: buildPayload(d, rule.payload ?? {}, tuning) } };
  return { create: {
    account_id: accountId, kind: meta.kind, name: meta.label || meta.kind,
    every_seconds: meta.cadence_default_s ?? 300, payload: buildPayload(d, {}, tuning), is_enabled: false,
  } };
}

export const gtkfReducer = withSent((d: GtkfDraft, a: GtkfEdit): GtkfDraft => {
  switch (a.type) {
    case "tuning": return d.tuning ? { ...d, tuning: tuningReducer(d.tuning, a.a) } : d;
    case "offer_add":
      return d.offers.length >= OFFERS_MAX ? d : { ...d, offers: [...d.offers, { label: "", ref: "", caption: "" }] };
    case "offer_del": return { ...d, offers: d.offers.filter((_, i) => i !== a.i) };
    case "offer_set": return { ...d, offers: d.offers.map((o, i) => (i === a.i ? { ...o, [a.k]: a.v } : o)) };
    case "field": return { ...d, [a.k]: a.v };
  }
});
