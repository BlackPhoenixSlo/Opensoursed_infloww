import { RelayError, type VaultMedia } from "@/lib/relay";
import { SENSITIVE_BLOCK_MESSAGE } from "@/lib/sensitiveWords";
import {
  applySavedAudience, audienceError, audienceReducer, buildAudiencePayload, initAudience, resetAudience,
  type AudienceAction, type AudienceState,
} from "@/components/audience/audienceReducer";
import { LISTS_FAILED, LISTS_LOADING, SYSTEM_AUDIENCES, type FanList } from "@/components/audience/fanLists";
import {
  fanOutLocked, fanOutReducer, initFanOut, noTargetsReason, type FanOutAction, type FanOutState,
} from "@/components/compose/fanOut";
import { MASS_SAVE_ONE_CREATOR } from "@/components/compose/massMessageReducer";
import {
  SETTINGS_FAILED, SETTINGS_LOADING, type PriorityMassSettings,
} from "@/components/compose/useMassComposerSettings";

export const PRIORITY_LIMITS = { maxRecipients: 34560, hourlyRate: 1440 } as const;

export interface PriorityMassState extends AudienceState, FanOutState {
  allModels: boolean;
  unsure: Record<string, number[]>;
  text: string;
  attached: VaultMedia[];
  price: string;
  previewCount: number;
  lockedText: boolean;
}

export type PriorityMassAction =
  | AudienceAction
  | { type: "setText"; text: string }
  | { type: "setAttached"; attached: VaultMedia[] }
  | { type: "setPrice"; price: string }
  | { type: "setPreviewCount"; n: number }
  | { type: "setLockedText"; on: boolean }
  | { type: "setAllModels"; on: boolean }
  | { type: "idle" }
  | { type: "unsure"; id: string; before: number[] }
  | { type: "applySavedSettings"; accountId: string; settings: Partial<PriorityMassSettings>; validListIds?: ReadonlySet<string> }
  | FanOutAction;

export interface PrioritySaveCtx {
  lists: "ready" | "loading" | "failed";
  settings?: "ready" | "loading" | "failed";
}

export const PRIORITY_ALREADY_SENT = "The priority message was started. Close this and start a new one to send again.";

export function canSavePrioritySettings(
  s: Pick<PriorityMassState, "allModels" | "accountId" | "results" | "progress" | "unsure">,
  ctx: PrioritySaveCtx,
): string | null {
  if (ctx.settings === "failed") return SETTINGS_FAILED;
  if (ctx.lists === "failed") return LISTS_FAILED;
  if (ctx.lists === "loading") return LISTS_LOADING;
  if (ctx.settings === "loading") return SETTINGS_LOADING;
  if (priorityLocked(s)) return PRIORITY_ALREADY_SENT;
  if (s.allModels) return MASS_SAVE_ONE_CREATOR;
  if (!s.accountId) return "Pick a Creator.";
  return null;
}

export function extractPrioritySettings(s: Pick<PriorityMassState, "includes" | "excludes">): PriorityMassSettings {
  return { includes: Array.from(s.includes), excludes: Array.from(s.excludes) };
}

export function initPriorityMass(accountId: string | null, preset: { allModels?: boolean } = {}): PriorityMassState {
  const s: PriorityMassState = {
    ...initAudience(accountId), ...initFanOut(), allModels: false, unsure: {},
    text: "", attached: [], price: "", previewCount: 0, lockedText: false,
  };
  return preset.allModels ? priorityMassReducer(s, { type: "setAllModels", on: true }) : s;
}

export function priorityMassReducer(s: PriorityMassState, a: PriorityMassAction): PriorityMassState {
  switch (a.type) {
    case "progress":
      return fanOutReducer(s, a);
    case "results": {
      const ok = new Set(a.v.filter((r) => r.ok).map((r) => r.accountId));
      return { ...fanOutReducer(s, a), unsure: Object.fromEntries(Object.entries(s.unsure).filter(([id]) => !ok.has(id))) };
    }
    case "discardResults": {
      const next = fanOutReducer(s, a);
      return next === s ? s : { ...next, unsure: {} };
    }
    case "unsure":
      return a.id in s.unsure ? s : { ...s, unsure: { ...s.unsure, [a.id]: a.before } };
    case "idle":
      return s.progress === null ? s : { ...s, progress: null };
  }
  if (priorityLocked(s)) return s;
  switch (a.type) {
    case "setAllModels":
      if (a.on === s.allModels) return s;
      return resetAudience(a.on
        ? { ...s, ...initFanOut(), allModels: true, accountId: null, attached: [], previewCount: 0, price: "", lockedText: false }
        : { ...s, ...initFanOut(), allModels: false });
    case "setText": return { ...s, text: a.text };
    case "setAttached": return { ...s, attached: a.attached };
    case "setPrice": return { ...s, price: a.price };
    case "setPreviewCount": return { ...s, previewCount: a.n };
    case "setLockedText": return { ...s, lockedText: a.on };
    case "setAccount": {
      const next = audienceReducer(s, a);
      return next === s ? s : { ...next, attached: [], previewCount: 0 };
    }
    case "applySavedSettings": {
      if (s.accountId !== a.accountId || s.seededFor === a.accountId) return s;
      return { ...s, seededFor: a.accountId, ...applySavedAudience(s, a.settings, a.validListIds) };
    }
    default: return audienceReducer(s, a);
  }
}

export const priorityLocked = (s: Pick<PriorityMassState, "progress" | "results" | "unsure">): boolean =>
  fanOutLocked(s) || Object.keys(s.unsure).length > 0;

export const unsureFailure = (e: unknown): boolean =>
  !(e instanceof RelayError && e.status >= 400 && e.status < 500);

export function tookRun(run: { id: number; text: string }, text: string, before: readonly number[]): boolean {
  return run.text === text && !before.includes(run.id);
}

export const numericPrice = (s: Pick<PriorityMassState, "price">): number => Number(s.price) || 0;

export function launchError(s: PriorityMassState, sensitive: boolean): string | null {
  if (sensitive) return SENSITIVE_BLOCK_MESSAGE;
  if (!s.accountId) return "Pick a Creator.";
  if (!s.text.trim() && s.attached.length === 0) return "Add a text or media.";
  const audErr = audienceError(s);
  if (audErr) return audErr;
  if (numericPrice(s) > 0 && s.attached.length === 0) return "A priced message needs media.";
  return null;
}

export function buildPayload(s: PriorityMassState) {
  const price = numericPrice(s);
  return {
    account_id: s.accountId,
    text: s.text.trim(),
    media_files: s.attached.map((m) => m.id),
    previews: price > 0 ? s.attached.slice(0, s.previewCount).map((m) => m.id) : [],
    price,
    locked_text: price > 0 && s.lockedText,
    ...buildAudiencePayload(s),
  };
}

const SYSTEM_IDS = new Set(SYSTEM_AUDIENCES.map((a) => a.id));

export function creatorPayload(s: PriorityMassState, accountId: string, excludeListId: string | null) {
  const sysExcludes = [...s.excludes].filter((id) => SYSTEM_IDS.has(id));
  return {
    account_id: accountId,
    text: s.text.trim(),
    media_files: [],
    previews: [],
    price: 0,
    locked_text: false,
    user_lists: [...s.includes].filter((id) => SYSTEM_IDS.has(id)),
    excluded_user_lists: excludeListId ? [...sysExcludes, excludeListId] : sysExcludes,
  };
}

export function recipientEstimate(
  includes: ReadonlySet<string>, lists: readonly FanList[], max: number,
): number | null {
  let n = 0;
  for (const id of includes) {
    if (!SYSTEM_IDS.has(id)) continue;
    const count = lists.find((l) => String(l.id) === id)?.usersCount;
    if (typeof count !== "number") return null;
    n += count;
  }
  return Math.min(n, max);
}

export function allModelsError(s: PriorityMassState, sensitive: boolean, targets: number): string | null {
  if (sensitive) return SENSITIVE_BLOCK_MESSAGE;
  if (targets === 0) return noTargetsReason(s.results);
  if (!s.text.trim()) return "Add a text.";
  return audienceError(s);
}

export function allModelsConfirm(creators: number, fans: number): string {
  return `Send a priority message from ${creators} Creator${creators === 1 ? "" : "s"} to about ${fans.toLocaleString("en-US")} fans?`;
}
