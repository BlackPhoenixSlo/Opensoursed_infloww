import { describe, expect, it } from "vitest";

import type { LifecycleMessageConfig } from "@/hooks/useLifecycleMessageConfig";
import type { PurchaseFollowupConfig } from "@/hooks/usePurchaseFollowupConfig";
import type { AutomationRule } from "@/hooks/useAutomations";
import {
  initialNudgeOnlineState, isDirty as nudgeDirty, nudgeOnlineReducer, nudgeOn, nudgeSaveConfig, type NudgeOnlineState,
} from "@/components/settings/nudgeOnlineReducer";

import {
  buildSave, canSubmit as welcomeCanSave, initWelcome, type WelcomeDraft,
} from "./delayedWelcomeForm";
import {
  buildPayload as lifecycleBuild, canSubmit as lifecycleCanSave, initLifecycle,
  type LifecycleDraft,
} from "./lifecycleForm";
import {
  buildPayload as purchaseBuild, canSubmit as purchaseCanSave, initPurchase,
  type PurchaseDraft,
} from "./purchaseFollowupForm";

const EXTRAS = { media_ids: [], price_cents: 0, starts_at: null, ends_at: null, unsend_minutes: 0 };
const PURCHASE: PurchaseFollowupConfig = { enabled: false, text: "", ...EXTRAS, frequency: "once", delay_range: [3, 7] };
const purchase = (over: Partial<PurchaseFollowupConfig>, text?: string): PurchaseDraft => {
  const d = initPurchase({ ...PURCHASE, ...over }, "Thanks!");
  return text === undefined ? d : { ...d, text };
};

describe("purchase: Save keeps enabled as loaded, Publish validates and sends it on", () => {
  it.each<[string, PurchaseDraft, boolean, boolean, boolean]>([
    ["new, text-less: Save ok, Publish blocked", purchase({}, " "), true, false, false],
    ["new, with text: Save stays off, Publish turns on", purchase({ text: "hi" }), true, true, false],
    ["on, with text: Save keeps it on", purchase({ enabled: true, text: "hi" }), true, true, true],
    ["on, text-less: Save blocked", purchase({ enabled: true, text: "x" }, ""), false, false, true],
  ])("%s", (_, d, save, publish, savedOn) => {
    expect(purchaseCanSave(d)).toBe(save);
    expect(purchaseBuild(d)?.enabled ?? null).toBe(save ? savedOn : null);
    expect(purchaseBuild(d, { publish: true })?.enabled ?? null).toBe(publish ? true : null);
  });
});

const LIFECYCLE: LifecycleMessageConfig = {
  enabled: false, text: "", hours: 24, messages: [], ...EXTRAS, frequency: "once",
} as LifecycleMessageConfig;
const lifecycle = (over: Partial<LifecycleMessageConfig>, text?: string): LifecycleDraft => {
  const d = initLifecycle({ ...LIFECYCLE, ...over }, "Example");
  return text === undefined ? d : { ...d, messages: [{ ...d.messages[0], variants: [text] }] };
};
const HOURS = { min: 1, max: 120 };
const REFUSAL = "Nearing expiry: not on this platform";

describe("lifecycle: Publish runs the issues check on the enabled draft", () => {
  it.each<[string, LifecycleDraft, string | null, boolean, boolean, boolean | null]>([
    ["new, text-less: Save ok, Publish blocked", lifecycle({}, ""), null, true, false, false],
    ["new, with text: Publish ok", lifecycle({}), null, true, true, false],
    ["refused, off: Save ok, Publish blocked", lifecycle({}), REFUSAL, true, false, false],
    ["refused, stored on: Save refused too (the Relay refuses it on)", lifecycle({ enabled: true }), REFUSAL, false, false, null],
    ["on: Save keeps it on", lifecycle({ enabled: true }), null, true, true, true],
  ])("%s", (_, d, refusal, save, publish, savedOn) => {
    const rules = { hours: HOURS, refusal };
    expect(lifecycleCanSave(d, rules)).toBe(save);
    expect(lifecycleBuild(d, rules)?.enabled ?? null).toBe(savedOn);
    expect(lifecycleBuild(d, rules, { publish: true })?.enabled ?? null).toBe(publish ? true : null);
  });
});

const rule = (on: boolean): AutomationRule => ({
  id: 7, account_id: "acc", kind: "send_welcome", name: "Welcome", is_enabled: on, every_seconds: 300, payload: { message: "hi" },
} as unknown as AutomationRule);
const OPEN = { refusal: null };
const LACKS = { refusal: "native_welcome_unavailable" as const };
const enabledOf = (r: ReturnType<typeof buildSave>) =>
  r === null ? null : "create" in r ? r.create.is_enabled : r.patch.is_enabled;

describe("welcome: empty text sends the Brain welcome, so only the refusal blocks Publish", () => {
  it.each<[string, WelcomeDraft, AutomationRule | null, typeof OPEN | typeof LACKS, boolean, boolean | null]>([
    ["new, text-less: Save creates it off, Publish on", { ...initWelcome(null), variants: [""] }, null, OPEN, true, false],
    ["on: Save keeps it on", initWelcome(rule(true)), rule(true), OPEN, true, true],
    ["after-OF on a platform that lacks it: both blocked", { ...initWelcome(null), afterOf: true }, null, LACKS, false, null],
    ["platform lacks it, after-OF off: both fine", initWelcome(null), null, LACKS, true, false],
  ])("%s", (_, d, r, rules, ok, savedOn) => {
    expect(welcomeCanSave(d, rules)).toBe(ok);
    expect(enabledOf(buildSave(d, r, "acc", rules))).toBe(savedOn);
    expect(enabledOf(buildSave(d, r, "acc", rules, { publish: true }))).toBe(ok ? true : null);
  });
});

const seededNudge = (enabled: boolean | undefined): NudgeOnlineState => nudgeOnlineReducer(
  { ...initialNudgeOnlineState, accountId: "acc" },
  { type: "hydrate", eff: { enabled, slots: {} }, accountId: "acc", fetchedAt: 1, pending: false, draft: null },
);

describe("nudge: on is the rule ticking and the config on", () => {
  it.each<[string, boolean | undefined, boolean | null, boolean]>([
    ["no rule yet (config defaults on): off", true, null, false],
    ["rule on, config on: on", true, true, true],
    ["rule on, config key absent: on", undefined, true, true],
    ["rule parked: off", true, false, false],
    ["rule on, config off: off", false, true, false],
  ])("%s", (_, enabled, ruleOn, on) => {
    expect(nudgeOn(seededNudge(enabled), ruleOn === null ? null : { is_enabled: ruleOn })).toBe(on);
  });

  it.each([true, false])("a save that writes enabled=%s leaves the form clean", (to) => {
    const s0 = seededNudge(!to);
    const s1 = nudgeOnlineReducer(s0, { type: "saveStart", cfg: { enabled: to, slots: {} }, accountId: "acc" });
    const s2 = nudgeOnlineReducer(s1, { type: "saveOk", accountId: "acc", at: 2 });
    expect(nudgeDirty(s2)).toBe(false);
  });

  it("on/off is not a form edit: a config differing only in enabled is not dirty", () => {
    expect(nudgeDirty({ ...seededNudge(true), form: { ...seededNudge(true).form, enabled: false } })).toBe(false);
  });

  it.each<[string, boolean, boolean, boolean | undefined, boolean]>([
    ["Save, off (no rule, config defaults on): sends off", true, false, undefined, false],
    ["Save, stored on but rule parked: sends off, never re-arms", true, false, undefined, false],
    ["Save, stored on and ticking: sends on", true, true, undefined, true],
    ["Publish: sends on", true, false, true, true],
    ["Turn off: sends off", true, true, false, false],
  ])("%s", (_, stored, on, to, sent) => {
    expect(nudgeSaveConfig(seededNudge(stored), on, to).enabled).toBe(sent);
  });

  it("Turn off writes the stored config off, never the edits, and the edits stay dirty", () => {
    const s0 = nudgeOnlineReducer(seededNudge(true), { type: "field", k: "nudge_line_image", v: false });
    const cfg = nudgeSaveConfig(s0, true, false);
    expect(cfg).toEqual({ enabled: false, slots: {} });
    const s1 = nudgeOnlineReducer(s0, { type: "saveStart", cfg, accountId: "acc" });
    const s2 = nudgeOnlineReducer(s1, { type: "saveOk", accountId: "acc", at: 2 });
    expect(s2.base).toEqual(cfg);
    expect(s2.form.nudge_line_image).toBe(false);
    expect(nudgeDirty(s2)).toBe(true);
  });
});
