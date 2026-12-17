import type { LifecycleMessage, LifecycleMessageConfig } from "@/hooks/useLifecycleMessageConfig";
import { PLATFORM_NAME, isPlatform, platformRow, type AccountPlatform, type LifecycleTrigger, type NativeTrigger, type Platform } from "@/lib/platformTable";
import { platformRefusalText } from "@/lib/refusalDetail";

import { collectionIds, collectionsReducer, type CollectionAction } from "./messageCollections";
import { collectExtras, extrasDraft, type ExtrasDraft } from "./SmartMessageFields";

export const FOLLOW_UP_DELAY_MAX = 7 * 24 * 60;
export const MAX_VARIANTS = 10;
export const TEXT_MAX = 1000;

export interface FollowUpDraft {
  text: string;
  delay: string;
}

export function badDelay(f: FollowUpDraft): boolean {
  const n = Number(f.delay);
  return !!f.text.trim() && !(Number.isInteger(n) && n >= 1 && n <= FOLLOW_UP_DELAY_MAX);
}

export function cleanFollowUps(steps: FollowUpDraft[]) {
  return steps.filter((f) => f.text.trim()).map((f) => ({ text: f.text.trim(), delay_minutes: Number(f.delay) }));
}

export interface MessageDraft {
  variants: string[];
  followUps: FollowUpDraft[];
  discount: { percent: number; months: string } | null;
}

const toDraft = (m: LifecycleMessage): MessageDraft => ({
  variants: m.variants.length ? m.variants : [""],
  followUps: m.follow_ups.map((f) => ({ text: f.text, delay: String(f.delay_minutes) })),
  discount: m.discount && { percent: m.discount.percent, months: String(m.discount.months) },
});

export const EMPTY_MESSAGE: MessageDraft = { variants: [""], followUps: [], discount: null };

export function badMonths(d: MessageDraft): boolean {
  const n = Number(d.discount?.months);
  return !!d.discount && !(Number.isInteger(n) && n >= 1 && n <= 12);
}

export function orphanMessage(m: MessageDraft): boolean {
  return !m.variants.some((v) => v.trim()) && (cleanFollowUps(m.followUps).length > 0 || !!m.discount);
}

export function badMessage(m: MessageDraft): boolean {
  return m.followUps.some(badDelay) || badMonths(m) || orphanMessage(m);
}

export interface LifecycleDraft {
  enabled: boolean;
  messages: MessageDraft[];
  ids: number[];
  nextId: number;
  selected: number;
  hours: string;
  extras: ExtrasDraft;
}

export type LifecycleAction =
  | { type: "setEnabled"; on: boolean }
  | { type: "setHours"; hours: string }
  | { type: "patchMessage"; id: number; patch: Partial<MessageDraft> }
  | { type: "addMessage" }
  | { type: "removeMessage"; i: number }
  | { type: "selectMessage"; i: number }
  | { type: "patchExtras"; patch: Partial<ExtrasDraft> };

export function initLifecycle(initial: LifecycleMessageConfig, example: string): LifecycleDraft {
  const messages = initial.messages?.length
    ? initial.messages.map(toDraft) : [{ ...EMPTY_MESSAGE, variants: [initial.text || example] }];
  return {
    enabled: initial.enabled,
    messages,
    ...collectionIds(messages.length),
    selected: 0,
    hours: String(initial.hours ?? 24),
    extras: extrasDraft(initial),
  };
}

function collection(s: LifecycleDraft, a: CollectionAction): LifecycleDraft {
  const c = collectionsReducer({ items: s.messages, ids: s.ids, nextId: s.nextId, selected: s.selected }, a, EMPTY_MESSAGE);
  return c.items === s.messages && c.selected === s.selected
    ? s : { ...s, messages: c.items, ids: c.ids, nextId: c.nextId, selected: c.selected };
}

export function lifecycleReducer(s: LifecycleDraft, a: LifecycleAction): LifecycleDraft {
  switch (a.type) {
    case "setEnabled": return { ...s, enabled: a.on };
    case "setHours": return { ...s, hours: a.hours };
    case "patchMessage": {
      const i = s.ids.indexOf(a.id);
      return i < 0 ? s : { ...s, messages: s.messages.map((m, j) => (j === i ? { ...m, ...a.patch } : m)) };
    }
    case "addMessage": return collection(s, { type: "add" });
    case "removeMessage": return collection(s, { type: "remove", i: a.i });
    case "selectMessage": return collection(s, { type: "select", i: a.i });
    case "patchExtras": return { ...s, extras: { ...s.extras, ...a.patch } };
  }
}

export interface LifecycleRules {
  hours?: { min: number; max: number };
  refusal: string | null;
}

export function lifecycleRefusal(
  title: string, platformRefusal: string | null, freeRefusal: string | null, platform: AccountPlatform | null = null,
): string | null {
  return platformRefusal ? platformRefusalText(`${title}: not on this platform`, platform) : freeRefusal;
}

export const lockedOn = (refusal: string | null, on: boolean): boolean => !!refusal && !on;

export const platformPossessive = (platform: Platform): string => {
  const name = PLATFORM_NAME[platform];
  return name.endsWith("s") ? `${name}'` : `${name}'s`;
};

const skipsFor = (platform: Platform, trigger: NativeTrigger): boolean =>
  platformRow(platform).nativeTriggers.some((t) => t === trigger);

export const nativeUncheckedCopy = (platform: Platform, trigger: NativeTrigger): string =>
  skipsFor(platform, trigger)
    ? `If ${platformPossessive(platform)} own ${TRIGGER_MESSAGE[trigger]} is on, this one skips for that fan.`
    : `${platformPossessive(platform)} own ${TRIGGER_MESSAGE[trigger]} can't be checked — turn it off in ${PLATFORM_NAME[platform]}, or both will send.`;

const TRIGGER_MESSAGE: Record<NativeTrigger, string> = {
  send_welcome: "welcome message",
  expiry_message: "expiry message",
  expired_message: "expired message",
  resubscribe_message: "resubscribe message",
  birthday_message: "birthday message",
  purchase_followup: "purchase message",
};

export function nativeAutomationNotice(platform: AccountPlatform | null, trigger: LifecycleTrigger): string | null {
  return isPlatform(platform) && skipsFor(platform, trigger) ? nativeUncheckedCopy(platform, trigger) : null;
}

const collect = (s: LifecycleDraft) => collectExtras(s.extras, { frequency: true });

function cleanMessages(s: LifecycleDraft): LifecycleMessage[] {
  return s.messages
    .map((m) => ({
      variants: m.variants.map((v) => v.trim()).filter(Boolean),
      follow_ups: cleanFollowUps(m.followUps),
      discount: m.discount && { percent: m.discount.percent, months: Number(m.discount.months) },
    }))
    .filter((m) => m.variants.length);
}

export function lifecycleIssues(s: LifecycleDraft, rules: LifecycleRules) {
  const collected = collect(s);
  const n = Number(s.hours);
  return {
    problem: typeof collected === "string" ? collected : null,
    badHours: !!rules.hours && !(Number.isInteger(n) && n >= rules.hours.min && n <= rules.hours.max),
    missingText: s.enabled && !cleanMessages(s).length,
    invalid: s.messages.some(badMessage),
    refused: !!rules.refusal && s.enabled,
  };
}

export function canSubmit(s: LifecycleDraft, rules: LifecycleRules): boolean {
  const i = lifecycleIssues(s, rules);
  return !i.problem && !i.badHours && !i.missingText && !i.invalid && !i.refused;
}

export function buildPayload(
  draft: LifecycleDraft, rules: LifecycleRules, { publish = false } = {},
): Partial<LifecycleMessageConfig> | null {
  const s = publish ? { ...draft, enabled: true } : draft;
  const collected = collect(s);
  if (!canSubmit(s, rules) || typeof collected === "string") return null;
  return { enabled: s.enabled, messages: cleanMessages(s), ...(rules.hours ? { hours: Number(s.hours) } : {}), ...collected };
}
