import { unsaved, withSent, type Saved, type SentState } from "@/components/automations/sentDraft";
import type { AutomationRule, RuleDraft, RulePatch } from "@/hooks/useAutomations";
import { mergeCaptions } from "@/lib/parseCaptions";
import { can, isPlatform, type AccountPlatform } from "@/lib/platformTable";

import {
  MAX_VARIANTS, badDelay, cleanFollowUps, nativeUncheckedCopy, platformPossessive, type FollowUpDraft,
} from "./lifecycleForm";
import { collectionIds, collectionsReducer, type CollectionAction } from "./messageCollections";
import { collectExtras, extrasDraft, extrasOfPayload, type ExtrasDraft } from "./SmartMessageFields";

const WELCOME_DEFAULT_EVERY_S = 300;

const WELCOME_QUESTION_DEFAULT = "what's yours?";

const WELCOME_CREATE_DEFAULTS = {
  // Creation default only: the sender reads an absent time_only as off on purpose.
  time_only: true,
  skip_time_bubble: false,
  human_pace: true,
  stop_on_reply: true,
  follow_back: true,
  follow_back_gate: true,
};

const WELCOME_DELAY: [number, number] = [2, 5];

export interface WelcomeDraft {
  enabled: boolean;
  minutes: number;
  variants: string[];
  ids: number[];
  nextId: number;
  selected: number;
  followUps: FollowUpDraft[];
  afterOf: boolean;
  stopOnReply: boolean | null;
  extras: ExtrasDraft;
}

export type WelcomePatch = Partial<Omit<WelcomeDraft, "extras" | "variants" | "ids" | "nextId" | "selected">>;

export type WelcomeEdit =
  | { type: "patch"; patch: WelcomePatch }
  | { type: "patchExtras"; patch: Partial<ExtrasDraft> }
  | { type: "setVariant"; id: number; text: string }
  | { type: "addVariant" }
  | { type: "removeVariant"; i: number }
  | { type: "importVariants"; items: string[] };

export type SelectVariant = { type: "selectVariant"; i: number };

export type Landed = { type: "landed"; rule: AutomationRule };
export type Failed = { type: "failed" };
export type Live = { type: "live"; rule: AutomationRule | null };

export type WelcomeAction = WelcomeEdit | SelectVariant | Saved | Failed | Landed | Live;

export interface WelcomeState extends SentState<WelcomeDraft> {
  prior: WelcomeDraft | null;
  live: AutomationRule | null;
  written: AutomationRule | null;
}

export const mergeTarget = (s: WelcomeState): AutomationRule | null => s.live ?? s.written;

const storedStop = (p: Record<string, unknown>) => (p.stop_on_reply == null ? true : !!p.stop_on_reply);

export const stopOnReplyOf = (d: WelcomeDraft, rule: AutomationRule | null) => d.stopOnReply ?? storedStop(rule?.payload ?? {});

export const WELCOME_STOP_NOTE =
  "Once a fan replies, the rest of this welcome is not sent (the bubble being typed finishes). Follow-ups always stop once the fan replies.";

export function initWelcome(rule: AutomationRule | null): WelcomeDraft {
  const stored = rule?.payload ?? {};
  const saved = stored.message;
  const savedVariants = (Array.isArray(saved) ? saved : [saved]).filter((v): v is string => typeof v === "string");
  const savedSteps = Array.isArray(stored.follow_ups) ? stored.follow_ups as { text?: unknown; delay_minutes?: unknown }[] : [];
  const variants = savedVariants.length ? savedVariants : [""];
  return {
    enabled: rule?.is_enabled ?? false,
    minutes: Math.max(1, Math.round((rule?.every_seconds ?? WELCOME_DEFAULT_EVERY_S) / 60)),
    variants,
    ...collectionIds(variants.length),
    selected: 0,
    followUps: savedSteps.map((f) => ({ text: String(f.text ?? ""), delay: String(f.delay_minutes ?? "") })),
    afterOf: stored.after_of_welcome === true,
    stopOnReply: null,
    extras: extrasDraft(rule ? extrasOfPayload(rule.payload) : { delay_range: WELCOME_DELAY }, WELCOME_DELAY),
  };
}

export function initWelcomeState(live: AutomationRule | null): WelcomeState {
  const draft = initWelcome(live);
  return { draft, sent: draft, prior: null, live, written: null };
}

function collection(s: WelcomeDraft, a: CollectionAction): WelcomeDraft {
  const c = collectionsReducer({ items: s.variants, ids: s.ids, nextId: s.nextId, selected: s.selected }, a, "");
  return c.items === s.variants && c.selected === s.selected
    ? s : { ...s, variants: c.items, ids: c.ids, nextId: c.nextId, selected: c.selected };
}

function imported(s: WelcomeDraft, items: string[]): WelcomeDraft {
  const { pool, added } = mergeCaptions(s.variants, items, MAX_VARIANTS);
  if (!added.length) return s;
  const kept = s.ids.slice(0, pool.length);
  const fresh = Array.from({ length: pool.length - kept.length }, (_, i) => s.nextId + i);
  return { ...s, variants: pool, ids: [...kept, ...fresh], nextId: s.nextId + fresh.length };
}

function editWelcome(s: WelcomeDraft, a: WelcomeEdit): WelcomeDraft {
  switch (a.type) {
    case "patch": return { ...s, ...a.patch };
    case "patchExtras": return { ...s, extras: { ...s.extras, ...a.patch } };
    case "setVariant": {
      const i = s.ids.indexOf(a.id);
      return i < 0 ? s : { ...s, variants: s.variants.map((v, j) => (j === i ? a.text : v)) };
    }
    case "addVariant": return collection(s, { type: "add" });
    case "removeVariant": return collection(s, { type: "remove", i: a.i });
    case "importVariants": return imported(s, a.items);
  }
}

function select(s: WelcomeState, i: number): WelcomeState {
  const draft = collection(s.draft, { type: "select", i });
  return draft === s.draft ? s : { ...s, draft, sent: s.sent === s.draft ? draft : s.sent };
}

const withSentWelcome = withSent(editWelcome);

function reseed(s: WelcomeState, rule: AutomationRule | null): WelcomeState {
  if (unsaved(s)) return s;
  const fresh = initWelcome(rule);
  const draft = { ...fresh, selected: Math.min(s.draft.selected, fresh.variants.length - 1) };
  return { ...s, draft, sent: draft };
}

function landed(s: WelcomeState, rule: AutomationRule): WelcomeState {
  const r = reseed(s, rule);
  if (r.draft.enabled === rule.is_enabled) return r;
  const draft = { ...r.draft, enabled: rule.is_enabled };
  return { ...r, draft, sent: r.sent === r.draft ? draft : r.sent };
}

export function welcomeReducer(s: WelcomeState, a: WelcomeAction): WelcomeState {
  switch (a.type) {
    case "saved": return { ...s, ...withSentWelcome(s, a), prior: s.sent };
    case "failed": return { ...s, sent: s.prior };
    case "landed": return { ...landed(s, a.rule), written: a.rule };
    case "live": return { ...reseed(s, a.rule), live: a.rule, written: null };
    case "selectVariant": return select(s, a.i);
    default: return { ...s, ...withSentWelcome(s, a) };
  }
}

const collect = (s: WelcomeDraft) => collectExtras(s.extras, { delay: true });

export type WelcomeRules = { refusal: "native_welcome_unavailable" | "unknown_platform" | null };

export function welcomeRules(platform: AccountPlatform): WelcomeRules {
  if (!isPlatform(platform)) return { refusal: "unknown_platform" };
  return { refusal: can(platform, "native_welcome") ? null : "native_welcome_unavailable" };
}

export function welcomePlatformCopy(platform: AccountPlatform) {
  const rules = welcomeRules(platform);
  const known = isPlatform(platform);
  const owner = known ? platformPossessive(platform) : "The platform's";
  const refusal = rules.refusal === "unknown_platform"
    ? "This Creator's platform isn't recognised, so its own welcome message can't be checked."
    : rules.refusal === "native_welcome_unavailable" && isPlatform(platform)
      ? nativeUncheckedCopy(platform, "send_welcome")
      : null;
  return {
    refusal,
    afterLabel: `${owner} welcome message is message 1: while it is on, send only the follow-ups`,
  };
}

export const afterOfDisabled = (s: WelcomeDraft, rules: WelcomeRules): boolean => rules.refusal !== null && !s.afterOf;

export function welcomeIssues(s: WelcomeDraft, rules: WelcomeRules) {
  const collected = collect(s);
  return {
    problem: typeof collected === "string" ? collected : null,
    invalid: s.followUps.some(badDelay),
    refused: rules.refusal !== null && s.afterOf,
  };
}

export function canSubmit(s: WelcomeDraft, rules: WelcomeRules): boolean {
  const i = welcomeIssues(s, rules);
  return !i.problem && !i.invalid && !i.refused;
}

export function buildSave(
  draft: WelcomeDraft, rule: AutomationRule | null, accountId: string, rules: WelcomeRules, { publish = false } = {},
): { id: number; patch: RulePatch } | { create: RuleDraft } | null {
  const s = publish ? { ...draft, enabled: true } : draft;
  const collected = collect(s);
  if (!canSubmit(s, rules) || typeof collected === "string") return null;
  const stored = rule?.payload ?? {};
  const every_seconds = Math.max(60, Math.round(s.minutes * 60));
  const variants = s.variants.map((v) => v.trim()).filter(Boolean);
  const followUps = cleanFollowUps(s.followUps);
  const smart = {
    message: variants.length > 1 ? variants : (variants[0] ?? ""),
    ...(followUps.length || "follow_ups" in stored ? { follow_ups: followUps } : {}),
    ...(s.afterOf || "after_of_welcome" in stored ? { after_of_welcome: s.afterOf } : {}),
    ...(s.stopOnReply !== null ? { stop_on_reply: s.stopOnReply } : {}),
  };
  if (rule) {
    return {
      id: rule.id,
      // A PATCH replaces the whole payload, so merge into the rule's other knobs.
      patch: { is_enabled: s.enabled, every_seconds, payload: { ...(rule.payload ?? {}), ...smart, ...collected } },
    };
  }
  return {
    create: {
      account_id: accountId, kind: "send_welcome", name: "Welcome new subscribers",
      every_seconds, is_enabled: s.enabled,
      payload: {
        ...WELCOME_CREATE_DEFAULTS, question: WELCOME_QUESTION_DEFAULT, gif_id: "", ...smart,
        ...collected,
      },
    },
  };
}
