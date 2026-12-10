import { describe, expect, it } from "vitest";

import { unsaved } from "@/components/automations/sentDraft";
import type { AutomationKind, AutomationRule } from "@/hooks/useAutomations";
import {
  buildPayload, FOLDERS_MAX, gtkfReducer, initState, invalidReason, limitsOf, OFFERS_MAX, parsePrices, ruleSave,
  type GtkfAction, type GtkfDraft, type OfferDraft, type RuleSave,
} from "./getToKnowFansForm";
import { defaultDraft, tuningMetaOf, type TuningJson } from "./welcomeTuning";

const TUNING_DEFAULTS: TuningJson = {
  max_turns: 30, reply_temperature: 0.85, reply_max_chars: 600, history_tail: 20,
  questions: [{ key: "name", on: true, wording: ["ask name"] }, { key: "age", on: true, wording: ["ask age"] }],
  style_variants: ["short"], breather_variants: ["breathe"],
  pace_on: true, read_wpm: 200, think_s: { simple: [0.2, 1], standard: [1, 3], complex: [3, 10], sensitive: [10, 30] },
  gifs_on: true, gif_pct: null, emojis_on: true, emoji_pct: null,
  rate_pic: true, rate_after_exchanges: 2, rate_discount_pct: 60, rate_ask_line: "send a pic", rate_discount_caption: "{pct}% off", rate_unclear_line: "clearer pls", bot_opener_pct: 50, gif_ladder: [0.7, 0.8, 0.9], gif_only_pct: 5, bot_opener_lines: ["im a bot", "rate it"], bot_rated_lines: ["rated already", "face too"], welcome_line: "hey bb",
};
const LIMITS = { max_turns: [1, 60], reply_temperature: [0, 1.5], reply_max_chars: [100, 1000], history_tail: [1, 40],
  read_wpm: [60, 1000], rate_after_exchanges: [1, 10], rate_discount_pct: [10, 90], bot_opener_pct: [0, 100], gif_only_pct: [0, 100], variants_max: 8, text_max: 300, think_max: 60, ladder_max: 5, kinds: ["simple", "standard", "complex", "sensitive"] };

const META: AutomationKind = {
  kind: "welcome_chatter_for_info", label: "Get to know fans", recurring: true, summary: "", cadence_default_s: 60,
  knobs: [
    { key: "max_fan_messages", default: 10, min: 3, max: 100 },
    { key: "closing_ppv_price_cents", default: 1000, min: 300, max: 20_000 },
    { key: "closing_ppv_text", default: "one more for you" },
    { key: "tuning", type: "json", hint: "", default: TUNING_DEFAULTS as unknown as Record<string, unknown>, limits: LIMITS },
  ],
} as AutomationKind;
const LIM = limitsOf(META);
const TM = tuningMetaOf({ default: TUNING_DEFAULTS, limits: LIMITS })!;
const T0 = defaultDraft(TM);
const BUNDLE_DEFAULTS = { offers: [], prices: "95, 145", photos: "25", videos: "7" };
const BUNDLE_PAYLOAD = { closing_prices: [95, 145], bundle_photos: 25, bundle_videos: 7 };

describe("initState", () => {
  it.each<[string, Record<string, unknown> | undefined, GtkfDraft]>([
    ["no rule yet: the catalog defaults", undefined,
      { cutoff: "10", media: [], caption: "one more for you", price: "10", ...BUNDLE_DEFAULTS, tuning: T0 }],
    ["empty payload: the catalog defaults", {},
      { cutoff: "10", media: [], caption: "one more for you", price: "10", ...BUNDLE_DEFAULTS, tuning: T0 }],
    ["stored payload", { max_fan_messages: 7, closing_ppv_media_ids: [5, "6"], closing_ppv_text: "hi",
      closing_ppv_price_cents: 1250 },
    { cutoff: "7", media: [{ id: 5, type: "photo" }, { id: 6, type: "photo" }] as GtkfDraft["media"], caption: "hi",
      price: "12.5", ...BUNDLE_DEFAULTS, tuning: T0 }],
    ["stored bundle settings + a legacy one-folder offer", { closing_prices: [], bundle_photos: 0, bundle_videos: 3,
      closing_offers: [{ label: "feet", ref: "vf:7", caption: "" }] },
    { cutoff: "10", media: [], caption: "one more for you", price: "10", offers: [{ label: "feet", refs: ["vf:7"], caption: "" }],
      prices: "", photos: "0", videos: "3", tuning: T0 }],
  ])("%s", (_name, p, want) => {
    expect(initState(p, META)).toEqual({ draft: want, sent: null });
  });
});

describe("buildPayload: the rule's payload with only the page's fields set", () => {
  it("round trips a stored payload and keeps the rest", () => {
    const p = { max_fan_messages: 7, closing_ppv_media_ids: [5], closing_ppv_text: "hi",
      closing_ppv_price_cents: 1250, every_other_knob: "x" };
    expect(buildPayload(initState(p, META).draft, p, TM)).toEqual({ ...p, ...BUNDLE_PAYLOAD });
  });
  it("sends the typed values (cents)", () => {
    const d: GtkfDraft = { cutoff: "12", media: [], caption: "c", price: "4.99", offers: [], prices: "", photos: "30",
      videos: "0", tuning: T0 };
    expect(buildPayload(d, { keep: 1 }, TM)).toEqual({
      keep: 1, max_fan_messages: 12, closing_ppv_media_ids: [], closing_ppv_text: "c", closing_ppv_price_cents: 499,
      closing_prices: [], bundle_photos: 30, bundle_videos: 0,
    });
  });
});

describe("invalidReason", () => {
  const ok: GtkfDraft = { cutoff: "10", media: [], caption: "", price: "10", ...BUNDLE_DEFAULTS, tuning: T0 };
  it.each<[string, Partial<GtkfDraft>, string | null]>([
    ["valid", {}, null],
    ["bundle off", { photos: "0", videos: "0" }, null],
    ["bundle at the cap", { photos: "33", videos: "7" }, null],
    ["photos over max", { photos: "41" }, "Bundle photos: 0 to 40."],
    ["photos blank", { photos: "" }, "Bundle photos: 0 to 40."],
    ["photos fraction", { photos: "2.5" }, "Bundle photos: 0 to 40."],
    ["videos negative", { videos: "-1" }, "Bundle videos: 0 to 10."],
    ["over the bundle cap", { photos: "35", videos: "7" }, "Bundle: photos + videos at most 40."],
    ["cutoff under min", { cutoff: "2" }, "Message cutoff: 3 to 100."],
    ["cutoff not an integer", { cutoff: "4.5" }, "Message cutoff: 3 to 100."],
    ["cutoff blank", { cutoff: "" }, "Message cutoff: 3 to 100."],
    ["price blank", { price: " " }, "Price: $3 to $200."],
    ["price over max", { price: "201" }, "Price: $3 to $200."],
    ["price at min", { price: "3" }, null],
    ["a tuning error", { tuning: { ...T0, max_turns: "61" } }, "Max replies: 1 to 60."],
  ])("%s", (_name, patch, want) => {
    expect(invalidReason({ ...ok, ...patch }, LIM)).toBe(want);
  });
});

describe("unsaved: 'Saved' only while nothing changed since the last Save sent", () => {
  const cutoff: GtkfAction = { type: "field", k: "cutoff", v: "12" };
  const caption: GtkfAction = { type: "field", k: "caption", v: "new" };
  const price: GtkfAction = { type: "field", k: "price", v: "15" };
  const media: GtkfAction = { type: "field", k: "media", v: [] };
  it.each<[string, GtkfAction[], boolean]>([
    ["no Save yet", [], true],
    ["Save", [{ type: "saved" }], false],
    ["edit then Save", [cutoff, { type: "saved" }], false],
    ["cutoff edited while the save is in flight", [{ type: "saved" }, cutoff], true],
    ["caption edited while the save is in flight", [{ type: "saved" }, caption], true],
    ["price edited while the save is in flight", [{ type: "saved" }, price], true],
    ["media changed while the save is in flight", [{ type: "saved" }, media], true],
    ["Save, an edit, Save again", [{ type: "saved" }, price, { type: "saved" }], false],
  ])("%s", (_name, actions, want) => {
    expect(unsaved(actions.reduce(gtkfReducer, initState({}, META)))).toBe(want);
  });
});

describe("ruleSave: PATCH the rule, or with none yet a create that stays OFF", () => {
  const d: GtkfDraft = { cutoff: "9", media: [{ id: 4, type: "photo" }] as GtkfDraft["media"], caption: "c", price: "7",
    ...BUNDLE_DEFAULTS, tuning: T0 };
  const fields = { max_fan_messages: 9, closing_ppv_media_ids: [4], closing_ppv_text: "c", closing_ppv_price_cents: 700,
    ...BUNDLE_PAYLOAD };
  const rule = (on: boolean) => ({ id: 3, is_enabled: on, payload: { limit: 5 } }) as unknown as AutomationRule;
  it.each<[string, AutomationRule | null, RuleSave]>([
    ["no rule: parked create, the switch's name and cadence", null, { create: {
      account_id: "a1", kind: "welcome_chatter_for_info", name: "Get to know fans", every_seconds: 60,
      payload: fields, is_enabled: false } }],
    ["rule off: PATCH payload only (never touches is_enabled)", rule(false), { id: 3, patch: { payload: { limit: 5, ...fields } } }],
    ["rule on: PATCH payload only", rule(true), { id: 3, patch: { payload: { limit: 5, ...fields } } }],
  ])("%s", (_name, r, want) => {
    expect(ruleSave(d, r, META, "a1")).toEqual(want);
  });
});

describe("tuning rides the payload: only what differs from the defaults, history comes from tuning", () => {
  it("defaults: no tuning key", () => {
    expect(buildPayload(initState({}, META).draft, { tuning: { max_turns: 9 } }, TM))
      .not.toHaveProperty("tuning");
  });
  it.each([
    ["legacy rule", { history_tail: 40 }, 40],
    ["legacy rule with partial tuning", { history_tail: 33, tuning: { max_turns: 9 } }, 33],
    ["nested history takes precedence", { history_tail: 40, tuning: { history_tail: 33 } }, 33],
    ["legacy history uses the effective limit", { history_tail: 100 }, 40],
  ] as const)("%s shows and saves effective history after a cutoff edit", (_name, stored, history) => {
    const s0 = initState(stored, META);
    expect(s0.draft.tuning?.history_tail).toBe(String(history));
    const changed = gtkfReducer(s0, { type: "field", k: "cutoff", v: "12" });
    const out = buildPayload(changed.draft, stored, TM);
    expect(out).not.toHaveProperty("history_tail");
    expect(out.tuning).toMatchObject({ history_tail: history });
  });
  it("resetting legacy history clears the saved override", () => {
    const stored = { history_tail: 40 };
    const reset = gtkfReducer(initState(stored, META), {
      type: "tuning", a: { type: "reset", field: "history_tail", defaults: defaultDraft(TM) },
    });
    const out = buildPayload(reset.draft, stored, TM);
    expect(out).not.toHaveProperty("history_tail");
    expect(out).not.toHaveProperty("tuning");
  });
  it("a tuning edit goes through the page reducer", () => {
    const s1 = gtkfReducer(initState({}, META), { type: "tuning", a: { type: "q_move", key: "age", dir: -1 } });
    expect(buildPayload(s1.draft, {}, TM).tuning).toEqual({ questions: [{ key: "age", on: true }, { key: "name", on: true }] });
    expect(unsaved(s1)).toBe(true);
  });
});

describe("no tuning knob (older backend): page fields only, payload untouched", () => {
  const OLD = { ...META, knobs: META.knobs.filter((k) => k.key !== "tuning") } as AutomationKind;
  it("draft has no tuning and validates", () => {
    const s = initState({ history_tail: 33 }, OLD);
    expect(s.draft.tuning).toBeNull();
    expect(invalidReason(s.draft, limitsOf(OLD))).toBeNull();
  });
  it("stored tuning + history_tail pass through", () => {
    const out = buildPayload(initState({}, OLD).draft, { history_tail: 33, tuning: { max_turns: 9 } }, null);
    expect(out).toMatchObject({ history_tail: 33, tuning: { max_turns: 9 } });
  });
});

describe("closing offers + price arms", () => {
  const FEET: OfferDraft = { label: "feet", refs: ["vf:7"], caption: "for u" };
  const base = initState({}, META);
  const run = (actions: GtkfAction[]) => actions.reduce(gtkfReducer, base).draft;
  const add: GtkfAction = { type: "offer_add" };
  const set = (i: number, k: "label" | "caption", v: string): GtkfAction => ({ type: "offer_set", i, k, v });
  const addRef = (i: number, ref: string): GtkfAction => ({ type: "offer_ref_add", i, ref });
  const blank: OfferDraft = { label: "", refs: [], caption: "" };

  it.each<[string, GtkfAction[], OfferDraft[]]>([
    ["add makes a blank row", [add], [blank]],
    ["set edits only that row's field", [add, add, set(1, "label", "ass"), addRef(1, "of:9")],
      [blank, { label: "ass", refs: ["of:9"], caption: "" }]],
    ["folders add in order, once each", [add, addRef(0, "vf:7"), addRef(0, "of:9"), addRef(0, "vf:7")],
      [{ ...blank, refs: ["vf:7", "of:9"] }]],
    ["a folder comes off", [add, addRef(0, "vf:7"), addRef(0, "of:9"), { type: "offer_ref_del", i: 0, ref: "vf:7" }],
      [{ ...blank, refs: ["of:9"] }]],
    ["folders stop at the cap", [add, ...Array.from({ length: FOLDERS_MAX + 1 }, (_, n) => addRef(0, `vf:${n + 1}`))],
      [{ ...blank, refs: Array.from({ length: FOLDERS_MAX }, (_, n) => `vf:${n + 1}`) }]],
    ["delete drops the row", [add, set(0, "label", "a"), add, set(1, "label", "b"), { type: "offer_del", i: 0 }],
      [{ ...blank, label: "b" }]],
    ["add stops at the cap", Array(OFFERS_MAX + 2).fill(add), Array(OFFERS_MAX).fill(blank)],
  ])("reducer: %s", (_name, actions, want) => {
    expect(run(actions).offers).toEqual(want);
  });

  it("an offer edit marks the page unsaved", () => {
    expect(unsaved([{ type: "saved" } as GtkfAction, add].reduce(gtkfReducer, base))).toBe(true);
  });

  it.each<[string, string, number[] | null]>([
    ["blank = single price", "", []],
    ["comma list", "95, 145", [95, 145]],
    ["spaces", " 95 145 ", [95, 145]],
    ["under min", "2", null],
    ["over max", "201", null],
    ["cents", "9.5", null],
    ["duplicate", "95, 95", null],
    ["too many", "10 20 30 40 50", null],
    ["text", "abc", null],
  ])("parsePrices: %s", (_name, text, want) => {
    expect(parsePrices(text, LIM)).toEqual(want);
  });

  const ok: GtkfDraft = { ...base.draft, offers: [FEET], prices: "95, 145" };
  it.each<[string, Partial<GtkfDraft>, string | null]>([
    ["valid", {}, null],
    ["bad prices", { prices: "95, 2" }, "Price arms: up to 4 different whole-dollar prices, $3 to $200."],
    ["blank label", { offers: [{ ...FEET, label: " " }] }, "Offer 1: a label, 1 to 40 characters."],
    ["no folder", { offers: [{ ...FEET, refs: [] }] }, "Offer 1: pick a folder."],
    ["a bad folder ref", { offers: [{ ...FEET, refs: ["vf:7", "x"] }] }, "Offer 1: pick a folder."],
    ["too many folders", { offers: [{ ...FEET, refs: Array.from({ length: 7 }, (_, n) => `vf:${n + 1}`) }] },
      "Offer 1: at most 6 folders."],
    ["long caption", { offers: [{ ...FEET, caption: "x".repeat(501) }] }, "Offer 1: caption at most 500 characters."],
    ["same label", { offers: [FEET, { ...FEET, label: "Feet ", refs: ["of:2"] }] }, "Offers: labels must be different."],
  ])("invalidReason: %s", (_name, patch, want) => {
    expect(invalidReason({ ...ok, ...patch }, LIM)).toBe(want);
  });

  it("payload carries offers + prices; cleared offers drop, cleared prices save as [] (single price)", () => {
    const stored = { keep: 1, closing_offers: [{ label: "old", ref: "vf:1", caption: "" }], closing_prices: [50] };
    expect(buildPayload({ ...ok, offers: [{ ...FEET, label: " feet " }] }, stored, TM)).toMatchObject({
      keep: 1, closing_offers: [FEET], closing_prices: [95, 145] });
    const cleared = buildPayload({ ...ok, offers: [], prices: "" }, stored, TM);
    expect(cleared).not.toHaveProperty("closing_offers");
    expect(cleared.closing_prices).toEqual([]);
  });

  it("stored offers + prices round trip", () => {
    const p = { closing_offers: [FEET], closing_prices: [95, 145], max_fan_messages: 10, closing_ppv_media_ids: [],
      closing_ppv_text: "one more for you", closing_ppv_price_cents: 1000, bundle_photos: 20, bundle_videos: 5 };
    const s0 = initState(p, META);
    expect(s0.draft.offers).toEqual([FEET]);
    expect(s0.draft.prices).toBe("95, 145");
    expect(buildPayload(s0.draft, p, TM)).toEqual(p);
  });
});
