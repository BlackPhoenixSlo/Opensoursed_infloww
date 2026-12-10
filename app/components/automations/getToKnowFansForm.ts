import { sentState, withSent, type Saved, type SentState } from "@/components/automations/sentDraft";
import type { AutomationKind, AutomationRule, RuleDraft, RulePatch } from "@/hooks/useAutomations";
import type { VaultMedia } from "@/lib/relay";

import {
  buildTuning, draftOf, firstTuningError, tuningMetaOf, tuningReducer, type TuningAction, type TuningDraft, type TuningMeta,
} from "./welcomeTuning";

export interface OfferDraft { label: string; refs: string[]; explicit: boolean }

export interface GtkfDraft {
  cutoff: string;
  media: VaultMedia[];
  caption: string;
  price: string;
  offers: OfferDraft[];
  allFolders: boolean;
  prices: string;
  photos: string;
  videos: string;
  tuning: TuningDraft | null;
}

type FieldKey = Exclude<keyof GtkfDraft, "tuning" | "offers" | "allFolders">;

export const OFFERS_MAX = 6;
export const FOLDERS_MAX = 6;
export const PRICES_MAX = 4;
export const LABEL_MAX = 40;
const REF = /^(vf|of):[1-9][0-9]*$/;

export type GtkfState = SentState<GtkfDraft>;

export type GtkfEdit =
  | { [K in FieldKey]: { type: "field"; k: K; v: GtkfDraft[K] } }[FieldKey]
  | { type: "tuning"; a: TuningAction }
  | { type: "offer_add"; ref: string; label: string }
  | { type: "offer_del"; i: number }
  | { type: "offer_explicit"; i: number; v: boolean }
  | { type: "all_set"; v: boolean };

export type GtkfAction = GtkfEdit | Saved;

export interface RuleLimits {
  cutMin: number; cutMax: number; priceMin: number; priceMax: number;
  photosMax: number; videosMax: number; bundleMax: number; tuning: TuningMeta | null;
}

const toCents = (dollars: number) => Math.round(dollars * 100);
const toDollars = (cents: number) => Math.round(cents) / 100;

const knobOf = (meta: AutomationKind, key: string) => meta.knobs.find((k) => k.key === key);

export function limitsOf(meta: AutomationKind): RuleLimits {
  const cut = knobOf(meta, "max_fan_messages");
  const price = knobOf(meta, "closing_ppv_price_cents");
  return {
    cutMin: cut?.min ?? 3, cutMax: cut?.max ?? 100,
    priceMin: toDollars(price?.min ?? 300), priceMax: toDollars(price?.max ?? 20_000),
    photosMax: knobOf(meta, "bundle_photos")?.max ?? 40, videosMax: knobOf(meta, "bundle_videos")?.max ?? 10,
    bundleMax: BUNDLE_MAX,
    tuning: tuningMetaOf(knobOf(meta, "tuning")),
  };
}

export const BUNDLE_MAX = 40;
const PHOTOS_DEFAULT = 25;
const VIDEOS_DEFAULT = 7;
const PRICES_DEFAULT = [95, 145];

const str = (v: unknown) => (typeof v === "string" ? v : "");

function refsOf(r: Record<string, unknown>): string[] {
  if (Array.isArray(r.refs)) return r.refs.filter((x): x is string => typeof x === "string");
  return str(r.ref) ? [str(r.ref)] : [];
}

function offersOf(raw: unknown): OfferDraft[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter((r): r is Record<string, unknown> => !!r && typeof r === "object")
    .map((r) => ({ label: str(r.label), refs: refsOf(r), explicit: r.explicit === true }));
}

const countOf = (v: unknown, dflt: unknown) => String(typeof v === "number" ? v : typeof dflt === "number" ? dflt : "");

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
    allFolders: stored === undefined || p.closing_all_folders === true,
    prices: (Array.isArray(p.closing_prices) ? p.closing_prices
      : (knobOf(meta, "closing_prices")?.default as number[] | undefined) ?? PRICES_DEFAULT).join(", "),
    photos: countOf(p.bundle_photos, knobOf(meta, "bundle_photos")?.default ?? PHOTOS_DEFAULT),
    videos: countOf(p.bundle_videos, knobOf(meta, "bundle_videos")?.default ?? VIDEOS_DEFAULT),
    tuning: tuning && draftOf(p.tuning, tuning, p.history_tail),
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
  const photosN = Number(d.photos);
  const videosN = Number(d.videos);
  if (d.photos.trim() === "" || !Number.isInteger(photosN) || photosN < 0 || photosN > l.photosMax) {
    return `Bundle photos: 0 to ${l.photosMax}.`;
  }
  if (d.videos.trim() === "" || !Number.isInteger(videosN) || videosN < 0 || videosN > l.videosMax) {
    return `Bundle videos: 0 to ${l.videosMax}.`;
  }
  if (photosN + videosN > l.bundleMax) return `Bundle: photos + videos at most ${l.bundleMax}.`;
  if (d.offers.length > OFFERS_MAX) return `Offers: at most ${OFFERS_MAX}.`;
  const labels = d.offers.map((o) => o.label.trim().toLowerCase());
  for (const [i, o] of d.offers.entries()) {
    if (!labels[i] || labels[i].length > LABEL_MAX) return `Offer ${i + 1}: a label, 1 to ${LABEL_MAX} characters.`;
    if (o.refs.length === 0 || !o.refs.every((r) => REF.test(r))) return `Offer ${i + 1}: pick a folder.`;
    if (o.refs.length > FOLDERS_MAX) return `Offer ${i + 1}: at most ${FOLDERS_MAX} folders.`;
  }
  if (new Set(labels).size !== labels.length) return "Offers: labels must be different.";
  return d.tuning && l.tuning ? firstTuningError(d.tuning, l.tuning) : null;
}

// The PATCH replaces the payload, so send the stored one back with only this page's fields changed.
export function buildPayload(d: GtkfDraft, payload: Record<string, unknown>, tuning: TuningMeta | null): Record<string, unknown> {
  const t = d.tuning && tuning ? buildTuning(d.tuning, tuning) : null;
  const drop = new Set(["closing_offers", ...(t ? ["tuning", "history_tail"] : [])]);
  const kept = Object.fromEntries(Object.entries(payload).filter(([k]) => !drop.has(k)));
  const prices = d.prices.split(/[\s,]+/).filter(Boolean).map(Number);
  return {
    ...kept,
    max_fan_messages: Number(d.cutoff),
    closing_ppv_media_ids: d.media.map((m) => m.id),
    closing_ppv_text: d.caption,
    closing_ppv_price_cents: toCents(Number(d.price)),
    ...(d.offers.length ? { closing_offers: d.offers.map((o) => ({ label: o.label.trim(), refs: o.refs, explicit: o.explicit })) } : {}),
    closing_all_folders: d.allFolders,
    closing_prices: prices,
    bundle_photos: Number(d.photos),
    bundle_videos: Number(d.videos),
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
    case "offer_add": {
      if (d.offers.some((o) => o.refs.includes(a.ref))) return d;
      const label = a.label.trim().slice(0, LABEL_MAX).trim() || a.ref;
      const same = d.offers.findIndex((o) => o.label.trim().toLowerCase() === label.toLowerCase());
      if (same >= 0) {
        return d.offers[same].refs.length >= FOLDERS_MAX ? d
          : { ...d, offers: d.offers.map((o, i) => (i === same ? { ...o, refs: [...o.refs, a.ref], explicit: false } : o)) };
      }
      return d.offers.length >= OFFERS_MAX ? d : { ...d, offers: [...d.offers, { label, refs: [a.ref], explicit: false }] };
    }
    case "offer_del": return { ...d, offers: d.offers.filter((_, i) => i !== a.i) };
    case "offer_explicit": return { ...d, offers: d.offers.map((o, i) => (i === a.i ? { ...o, explicit: a.v } : o)) };
    case "all_set": return { ...d, allFolders: a.v };
    case "field": return { ...d, [a.k]: a.v };
  }
});
