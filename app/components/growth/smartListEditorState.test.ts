import { describe, expect, it } from "vitest";

import {
  EDITOR_PRESETS, EMPTY_RULE, ENUM_VALUES, FIELD_DEFS, buildRules, failureOf, fieldHolds, initEditor, opsFor, rulesHold, rulesReducer, rulesValid, saveRefusal, validateRule,
  type Action, type CapabilityHolds, type EditorState, type FieldHolds, type RuleUI,
} from "@/components/growth/smartListEditorState";
import type { SmartField, SmartPreview } from "@/hooks/useSmartLists";
import type { AccountPlatform } from "@/lib/platformTable";
import { RelayError } from "@/lib/relay";

const P: SmartPreview = { count: 7, total_fans: 50, sample: [] };
const between = (value: string, value2: string): RuleUI => ({ ...EMPTY_RULE, op: "between", value, value2 });
const rule = (patch: Partial<RuleUI>): RuleUI => ({ ...EMPTY_RULE, ...patch });

describe("validateRule", () => {
  it.each<[string, RuleUI, string | null]>([
    ["a non-between rule", EMPTY_RULE, null],
    ["a between with both bounds", between("10", "50"), null],
    ["a between with equal bounds", between("10", "10"), null],
    ["a between missing the upper bound", between("10", ""), "Enter both bounds"],
    ["a between missing the lower bound", between(" ", "50"), "Enter both bounds"],
    ["a between with a non-number", between("10", "abc"), "Bounds must be numbers"],
    ["a between with upper < lower", between("50", "10"), "The upper bound must be at least the lower one"],
    ["money, empty", rule({ value: " " }), "Enter a value"],
    ["money, not a number", rule({ value: "abc" }), "The value must be a number"],
    ["days, empty", rule({ field: "last_active_days", value: "" }), "Enter a value"],
    ["days, a number", rule({ field: "last_active_days", value: "7" }), null],
    ["date, not a number", rule({ field: "last_purchase_at", op: "within_last", value: "x" }), "The value must be a number"],
    ["date, fractional days", rule({ field: "last_message_received_at", op: "within_last", value: "0.25" }), null],
    ["date, fractional between", rule({ field: "last_online_at", op: "between", value: "0.25", value2: "0.5" }), null],
    ["date, a between", rule({ field: "last_purchase_at", op: "between", value: "3", value2: "" }), "Enter both bounds"],
    ["recent spend, empty days", rule({ field: "recent_spend", days: "" }), "Enter the number of days"],
    ["recent spend, non-number days", rule({ field: "recent_spend", days: "abc" }), "Enter the number of days"],
    ["recent spend, days", rule({ field: "recent_spend", days: "14" }), null],
    ["count, valid", rule({ field: "ignored_ppvs", op: ">=", value: "3" }), null],
    ["count, zero", rule({ field: "ignored_ppvs", op: "==", value: "0" }), null],
    ["count, negative", rule({ field: "ignored_ppvs", op: ">=", value: "-1" }), "Count cannot be negative"],
    ["count, negative between", rule({ field: "ignored_ppvs", op: "between", value: "-1", value2: "3" }), "Count cannot be negative"],
    ["has_messaged_us enum", rule({ field: "has_messaged_us", op: "==", value: "no" }), null],
    ["last_ppv_purchased_at date", rule({ field: "last_ppv_purchased_at", op: "within_last", value: "30" }), null],
    ["last_tip_at date", rule({ field: "last_tip_at", op: "within_last", value: "2" }), null],
    ["enum, any value", rule({ field: "status", op: "==", value: "" }), null],
    ["unreplied enum", rule({ field: "unreplied", op: "==", value: "yes" }), null],
    ["tag, empty", rule({ field: "tag", op: "has", value: "" }), null],
  ])("%s", (_, r, want) => {
    expect(validateRule(r)).toBe(want);
  });
});

const previewed = (): EditorState =>
  rulesReducer(initEditor("Whales", null), { type: "previewed", rev: 0, data: P });

describe("rulesReducer", () => {
  it.each<[string, Action]>([
    ["a value edit", { type: "row", i: 0, patch: { value: "200" } }],
    ["an op edit", { type: "row", i: 0, patch: { op: "<=" } }],
    ["a field change", { type: "field", i: 0, field: "status" }],
    ["the match", { type: "match", match: "any" }],
    ["Add condition", { type: "add" }],
    ["Remove condition", { type: "remove", i: 0 }],
  ])("%s drops the preview and the error, bumps rev", (_, action) => {
    const s = rulesReducer({ ...previewed(), err: "boom" }, action);
    expect(s.preview).toBeNull();
    expect(s.err).toBeNull();
    expect(s.rev).toBe(1);
  });

  it.each<[string, Action, Partial<EditorState> | "same"]>([
    ["a preview error of the rules on screen shows", { type: "previewFailed", rev: 1, message: "x" }, { err: "x", errCode: null }],
    ["a preview refusal keeps its code", { type: "previewFailed", rev: 1, message: "x", code: "platform_lacks:y" },
      { err: "x", errCode: "platform_lacks:y" }],
    ["a preview error of older rules is dropped", { type: "previewFailed", rev: 0, message: "x" }, "same"],
    ["preview or save start clears the error", { type: "start" }, { err: null }],
    ["a save error shows", { type: "saveFailed", message: "x" }, { err: "x", errCode: null }],
    ["a save refusal keeps its code", { type: "saveFailed", message: "x", code: "not_built:y" }, { err: "x", errCode: "not_built:y" }],
    ["a preview answer clears the error", { type: "previewed", rev: 1, data: P }, { preview: P, err: null }],
  ])("%s", (_, action, want) => {
    const s0 = { ...rulesReducer(initEditor("", null), { type: "add" }), err: "old" };
    const s = rulesReducer(s0, action);
    if (want === "same") expect(s).toBe(s0);
    else expect(s).toMatchObject(want);
  });

  it("a name edit keeps the preview (the count does not depend on it) and clears the name error", () => {
    const s = rulesReducer(rulesReducer(previewed(), { type: "saveRefused", reason: "name" }), { type: "name", name: "W2" });
    expect(s).toMatchObject({ name: "W2", nameErr: false, preview: P, rev: 0 });
  });

  it("saveRefused flags only a missing name", () => {
    expect(rulesReducer(initEditor(" ", null), { type: "saveRefused", reason: "name" }).nameErr).toBe(true);
    const named = initEditor("W", null);
    expect(rulesReducer(named, { type: "saveRefused", reason: "rules" })).toBe(named);
  });

  it("the same match is a no-op", () => {
    const s = previewed();
    expect(rulesReducer(s, { type: "match", match: "all" })).toBe(s);
  });

  it("a preview answer for older rules is dropped, never shown", () => {
    const edited = rulesReducer(initEditor("", null), { type: "row", i: 0, patch: { value: "5" } });
    expect(rulesReducer(edited, { type: "previewed", rev: 0, data: P })).toBe(edited);
    expect(rulesReducer(edited, { type: "previewed", rev: 1, data: P }).preview).toBe(P);
  });

  it("a field change resets op, value and value2 to the field's defaults", () => {
    const s0 = rulesReducer(initEditor("", null), { type: "row", i: 0, patch: { op: "between", value2: "9" } });
    expect(rulesReducer(s0, { type: "field", i: 0, field: "status" }).rows[0])
      .toMatchObject({ field: "status", op: "==", value: "active", value2: "" });
    expect(rulesReducer(s0, { type: "field", i: 0, field: "has_messaged_us" }).rows[0])
      .toMatchObject({ field: "has_messaged_us", op: "==", value: "yes", value2: "" });
    expect(rulesReducer(s0, { type: "field", i: 0, field: "ignored_ppvs" }).rows[0])
      .toMatchObject({ field: "ignored_ppvs", op: ">=", value: "3", value2: "" });
    expect(rulesReducer(s0, { type: "field", i: 0, field: "last_tip_at" }).rows[0])
      .toMatchObject({ field: "last_tip_at", op: "within_last", value: "30", value2: "" });
  });

  it("applyPreset populates name and rules, clears nameErr/preview/err, bumps rev", () => {
    const s0 = rulesReducer(
      { ...previewed(), err: "boom" },
      { type: "saveRefused", reason: "name" },
    );
    const preset = EDITOR_PRESETS[0];
    const s = rulesReducer(s0, { type: "applyPreset", preset });
    expect(s.name).toBe(preset.name);
    expect(s.nameErr).toBe(false);
    expect(s.preview).toBeNull();
    expect(s.err).toBeNull();
    expect(s.rev).toBe(1);
    expect(buildRules(s)).toEqual(preset.rules);
  });

  it("every EDITOR_PRESET round-trips cleanly and validates", () => {
    expect(EDITOR_PRESETS.length).toBeGreaterThanOrEqual(5);
    for (const preset of EDITOR_PRESETS) {
      const s = rulesReducer(initEditor("", null), { type: "applyPreset", preset });
      expect(saveRefusal(s)).toBeNull();
      expect(buildRules(s)).toEqual(preset.rules);
    }
  });
});

describe("rulesValid / saveRefusal / buildRules", () => {
  it.each<[string, RuleUI[], boolean]>([
    ["the default row", [EMPTY_RULE], true],
    ["a full between", [between("1", "99")], true],
    ["one half-filled between among valid rows", [EMPTY_RULE, between("1", "")], false],
    ["an inverted between", [between("99", "1")], false],
  ])("%s → %s", (_, rows, want) => {
    expect(rulesValid({ rows })).toBe(want);
  });

  it.each<[string, string, RuleUI[], "name" | "rules" | null]>([
    ["a name and valid rows", "W", [EMPTY_RULE], null],
    ["no name", "  ", [EMPTY_RULE], "name"],
    ["a name and an invalid row", "W", [between("1", "")], "rules"],
    ["no name and an invalid row", "", [between("1", "")], "name"],
  ])("saveRefusal: %s → %s", (_, name, rows, want) => {
    expect(saveRefusal({ name, rows })).toBe(want);
  });

  it("builds the wire rules in cents for money", () => {
    expect(buildRules({ match: "any", rows: [between("1", "99.5")] }))
      .toEqual({ match: "any", rules: [{ field: "lifetime_spend", op: "between", value: [100, 9950] }] });
  });

  it("init reads saved rules back into rows", () => {
    const s = initEditor("Low", { match: "all", rules: [{ field: "lifetime_spend", op: "between", value: [100, 9999] }] });
    expect(s.rows[0]).toMatchObject({ op: "between", value: "1", value2: "99.99" });
    expect(rulesValid(s)).toBe(true);
  });

  it("activity last-message and online fields support fractional days and unreplied enum", () => {
    const activity = FIELD_DEFS.filter((f) => f.group === "Activity").map((f) => [f.field, f.label, f.kind]);
    expect(activity).toEqual(expect.arrayContaining([
      ["last_message_received_at", "Last message from fan", "date"],
      ["last_manual_message_at", "Last manual message sent", "date"],
      ["unreplied", "Waiting on reply", "enum"],
      ["last_online_at", "Last seen online", "date"],
    ]));
    expect(ENUM_VALUES.unreplied).toEqual(["yes", "no"]);
    expect(opsFor("unreplied")).toEqual(["==", "!="]);
    expect(opsFor("last_manual_message_at")).toEqual(["within_last", "more_than", "between"]);
    const switched = rulesReducer(initEditor("Unreplied", null), { type: "field", i: 0, field: "unreplied" });
    expect(switched.rows[0]).toMatchObject({ field: "unreplied", op: "==", value: "yes", value2: "" });
    const built = buildRules({
      match: "all",
      rows: [
        rule({ field: "last_message_received_at", op: "within_last", value: "0.25" }),
        rule({ field: "last_manual_message_at", op: "between", value: "0.5", value2: "1.5" }),
        rule({ field: "last_online_at", op: "within_last", value: "0.5" }),
        rule({ field: "unreplied", op: "==", value: "yes" }),
      ],
    });
    expect(built.rules).toEqual([
      { field: "last_message_received_at", op: "within_last", value: 0.25 },
      { field: "last_manual_message_at", op: "between", value: [0.5, 1.5] },
      { field: "last_online_at", op: "within_last", value: 0.5 },
      { field: "unreplied", op: "==", value: "yes" },
    ]);
    const roundTrip = initEditor("RT", built);
    expect(roundTrip.rows.map((r) => [r.field, r.value, r.value2])).toEqual([
      ["last_message_received_at", "0.25", ""],
      ["last_manual_message_at", "0.5", "1.5"],
      ["last_online_at", "0.5", ""],
      ["unreplied", "yes", ""],
    ]);
  });
});

const RENEWAL = "platform_lacks:renewal_state";
const ONLINE = "platform_lacks:online_subscribers";

describe("fieldHolds / rulesHold", () => {
  it.each<[string, CapabilityHolds, AccountPlatform | null, FieldHolds]>([
    ["available capabilities hold nothing", { renewal_state: false, online_subscribers: false }, "onlyfans", {}],
    ["renewal state held on Fanvue", { renewal_state: true }, "fanvue", {
      renew: { code: RENEWAL, reason: "Auto-renew: not on Fanvue" },
      expires_at: { code: RENEWAL, reason: "Subscription expires: not on Fanvue" },
    }],
    ["renewal and online held on Fansly", { renewal_state: true, online_subscribers: true }, "fansly", {
      last_online_at: { code: ONLINE, reason: "Last seen online: not on Fansly" },
      renew: { code: RENEWAL, reason: "Auto-renew: not on Fansly" },
      expires_at: { code: RENEWAL, reason: "Subscription expires: not on Fansly" },
    }],
    ["online held alone on Fanvue", { online_subscribers: true }, "fanvue", {
      last_online_at: { code: ONLINE, reason: "Last seen online: not on Fanvue" },
    }],
    ["capabilities held, platform unknown", { renewal_state: true, online_subscribers: true }, null, {
      last_online_at: { code: ONLINE, reason: "Last seen online: not on this platform" },
      renew: { code: RENEWAL, reason: "Auto-renew: not on this platform" },
      expires_at: { code: RENEWAL, reason: "Subscription expires: not on this platform" },
    }],
  ])("%s", (_, caps, platform, want) => {
    expect(fieldHolds(caps, platform)).toEqual(want);
  });

  const held = fieldHolds({ renewal_state: true, online_subscribers: true }, "fanvue");
  it.each<[string, SmartField[], string | null]>([
    ["no rows", [], null],
    ["free fields only", ["status", "tag"], null],
    ["the first held field names the reason", ["status", "expires_at", "renew"], "Subscription expires: not on Fanvue"],
    ["auto-renew alone", ["renew"], "Auto-renew: not on Fanvue"],
    ["last seen online alone", ["last_online_at"], "Last seen online: not on Fanvue"],
  ])("rulesHold: %s", (_, fields, want) => {
    expect(rulesHold(fields.map((field) => ({ field })), held)?.reason ?? null).toBe(want);
  });

  it("nothing held: no row is held", () => {
    expect(rulesHold([{ field: "renew" }, { field: "expires_at" }, { field: "last_online_at" }], {})).toBeNull();
  });
});

describe("failureOf: refusals read as plain prose, code kept apart", () => {
  const bare = (detail: unknown, status = 501) => new RelayError(status, { detail }, typeof detail === "string" ? detail : "x");
  it.each<[string, unknown, AccountPlatform | null, { message: string; code: string | null }]>([
    ["renewal lack on Fanvue", bare(RENEWAL), "fanvue", { message: "Subscription renewal: not on Fanvue", code: RENEWAL }],
    ["renewal lack on OnlyFans", bare(RENEWAL), "onlyfans", { message: "Subscription renewal: not on this platform", code: RENEWAL }],
    ["renewal lack, no platform", bare(RENEWAL), null, { message: "Subscription renewal: not on this platform", code: RENEWAL }],
    ["suffixed lack", bare("platform_lacks:subscribers:paid_start"), null,
      { message: "subscribers: not on this platform", code: "platform_lacks:subscribers:paid_start" }],
    ["not built", bare("not_built:subscribers_type"), "onlyfans",
      { message: "subscribers type: not on this platform", code: "not_built:subscribers_type" }],
    ["unknown platform", bare("platform_unknown:myfans"), null,
      { message: "This Creator's platform isn't recognised", code: "platform_unknown:myfans" }],
    ["route prose on Fansly", bare("smart list rules: not on this platform"), "fansly",
      { message: "smart list rules: not on Fansly", code: null }],
    ["plain relay text", bare("smart list not found", 404), "fanvue", { message: "smart list not found", code: null }],
    ["no detail", new RelayError(500, {}, ""), "fanvue", { message: "relay 500", code: null }],
    ["a network error", new Error("offline"), "fanvue", { message: "offline", code: null }],
  ])("%s", (_, err, platform, want) => {
    expect(failureOf(err, "Preview failed", platform)).toEqual(want);
  });
});
