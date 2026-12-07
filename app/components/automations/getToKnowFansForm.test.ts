import { describe, expect, it } from "vitest";

import { unsaved } from "@/components/automations/sentDraft";
import type { AutomationKind, AutomationRule } from "@/hooks/useAutomations";
import {
  buildPayload, gtkfReducer, initState, invalidReason, limitsOf, ruleSave, type GtkfAction, type GtkfDraft, type RuleSave,
} from "./getToKnowFansForm";
import { defaultDraft, tuningMetaOf, type TuningJson } from "./welcomeTuning";

const TUNING_DEFAULTS: TuningJson = {
  max_turns: 30, reply_temperature: 0.85, reply_max_chars: 600, history_tail: 20,
  questions: [{ key: "name", on: true, wording: ["ask name"] }, { key: "age", on: true, wording: ["ask age"] }],
  style_variants: ["short"], breather_variants: ["breathe"],
  pace_on: true, read_wpm: 200, think_s: { simple: [0.2, 1], standard: [1, 3], complex: [3, 10], sensitive: [10, 30] },
};
const LIMITS = { max_turns: [1, 60], reply_temperature: [0, 1.5], reply_max_chars: [100, 1000], history_tail: [1, 40],
  read_wpm: [60, 1000], variants_max: 8, text_max: 300, think_max: 60, kinds: ["simple", "standard", "complex", "sensitive"] };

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

describe("initState", () => {
  it.each<[string, Record<string, unknown> | undefined, GtkfDraft]>([
    ["no rule yet: the catalog defaults", undefined,
      { cutoff: "10", media: [], caption: "one more for you", price: "10", tuning: T0 }],
    ["empty payload: the catalog defaults", {},
      { cutoff: "10", media: [], caption: "one more for you", price: "10", tuning: T0 }],
    ["stored payload", { max_fan_messages: 7, closing_ppv_media_ids: [5, "6"], closing_ppv_text: "hi",
      closing_ppv_price_cents: 1250 },
    { cutoff: "7", media: [{ id: 5, type: "photo" }, { id: 6, type: "photo" }] as GtkfDraft["media"], caption: "hi",
      price: "12.5", tuning: T0 }],
  ])("%s", (_name, p, want) => {
    expect(initState(p, META)).toEqual({ draft: want, sent: null });
  });
});

describe("buildPayload: the rule's payload with only the page's fields set", () => {
  it("round trips a stored payload and keeps the rest", () => {
    const p = { max_fan_messages: 7, closing_ppv_media_ids: [5], closing_ppv_text: "hi",
      closing_ppv_price_cents: 1250, every_other_knob: "x" };
    expect(buildPayload(initState(p, META).draft, p, TM)).toEqual(p);
  });
  it("sends the typed values (cents)", () => {
    const d: GtkfDraft = { cutoff: "12", media: [], caption: "c", price: "4.99", tuning: T0 };
    expect(buildPayload(d, { keep: 1 }, TM)).toEqual({
      keep: 1, max_fan_messages: 12, closing_ppv_media_ids: [], closing_ppv_text: "c", closing_ppv_price_cents: 499,
    });
  });
});

describe("invalidReason", () => {
  const ok: GtkfDraft = { cutoff: "10", media: [], caption: "", price: "10", tuning: T0 };
  it.each<[string, Partial<GtkfDraft>, string | null]>([
    ["valid", {}, null],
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
    tuning: T0 };
  const fields = { max_fan_messages: 9, closing_ppv_media_ids: [4], closing_ppv_text: "c", closing_ppv_price_cents: 700 };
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

describe("tuning rides the payload: only what differs from the defaults, the old top-level history_tail folded in", () => {
  it("defaults: no tuning key, legacy history_tail dropped", () => {
    expect(buildPayload(initState({}, META).draft, { history_tail: 20, tuning: { max_turns: 9 } }, TM))
      .not.toHaveProperty("tuning");
  });
  it("legacy history_tail shows in the form and is saved into tuning", () => {
    const s0 = initState({ history_tail: 33 }, META);
    expect(s0.draft.tuning?.history_tail).toBe("33");
    const out = buildPayload(s0.draft, { history_tail: 33 }, TM);
    expect(out).not.toHaveProperty("history_tail");
    expect(out.tuning).toEqual({ history_tail: 33 });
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
