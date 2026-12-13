// Back is refused while a Browser login or Extension capture runs: leaving the step unmounts the card (cancels the job) or strands `linked` on another step.
import { useCallback, useRef, useState } from "react";

import type { AccountDetails, useSaveAccountDetails } from "@/components/setup/creatorFlow";
import type { LinkContext, Resume } from "@/components/setup/fanvueConnect";
import type { CreatorDetails, CreatorProfile } from "@/lib/creatorProfiles";
import { PLATFORMS, platformRow, type LoginMethod, type Platform } from "@/lib/platformTable";
import type { Employee } from "@/lib/relay";

export type Method = LoginMethod;

export type LinkedStep = { kind: "linked"; accountId: string; account: AccountDetails; busy: boolean };

export type WizardStep = { kind: "details" } | { kind: "platform" } | { kind: "login" } | LinkedStep | { kind: "success" };

export interface WizardState {
  step: WizardStep;
  fresh: boolean;
  recovery: boolean;
  details: CreatorDetails;
  draftId?: string;
  taken: readonly Platform[];
  platform: Platform;
  method: Method;
  busy: Record<BusySource, boolean>;
  resume?: Resume;
}

export type BusySource = "login" | "extension" | "paste" | "proxy";
const IDLE: Record<BusySource, boolean> = { login: false, extension: false, paste: false, proxy: false };

export type WizardAction =
  | { type: "detailsNext" }
  | { type: "platformNext" }
  | { type: "back" }
  | { type: "setDetails"; value: CreatorDetails }
  | { type: "setField"; field: "method"; value: Method }
  | { type: "setField"; field: "platform"; value: Platform }
  | { type: "setField"; field: "account"; value: AccountDetails }
  | { type: "linked"; accountId: string; account: AccountDetails; platform: Platform }
  | { type: "profile"; accountId: string; name: string }
  | { type: "submitStart" }
  | { type: "submitOk" }
  | { type: "submitErr" }
  | { type: "busy"; source: BusySource; value: boolean }
  | { type: "resumeUsed" };

const defaultMethod = (p: Platform): Method => platformRow(p).loginDefault;

export function methodChoices(p: Platform): readonly Method[] {
  const login = platformRow(p).loginDefault;
  switch (login) {
    case "browser":
    case "extension":
      return ["browser", "extension"];
    case "consent":
      return ["consent"];
  }
}

export function addCreatorKey(a: {
  at?: string; draft?: { id: string }; linkAnother?: unknown; accountId?: string; fanvueResume?: Resume; linkContext?: LinkContext;
}): string {
  const entry = a.at ?? (a.draft ? `draft:${a.draft.id}` : a.linkAnother ? "another" : a.fanvueResume ? "fanvue-return" : "add");
  const r = a.fanvueResume;
  const resume = !r ? "" : "linkId" in r ? `link:${r.linkId}` : `error:${r.error}`;
  return [entry, a.accountId ?? a.linkContext?.accountId ?? "", resume].join("|");
}

export function initialWizard({ recovery: relink, method, draft, linkAnother, consent }: {
  recovery?: Platform;
  method?: Method;
  draft?: CreatorDetails & { id: string };
  linkAnother?: { creator: CreatorDetails; linked: readonly Platform[] };
  consent?: { platform: Platform; context?: LinkContext; resume?: Resume };
}): WizardState {
  const resume = consent?.context?.accountId === undefined ? consent?.context : undefined;
  const recovery = relink ?? (consent && !resume ? consent.platform : undefined);
  const taken = linkAnother?.linked ?? [];
  const platform = recovery ?? consent?.platform ?? (PLATFORMS.find((p) => !taken.includes(p.key)) ?? PLATFORMS[0]).key;
  const fresh = resume ? resume.fresh : !recovery && !draft && !linkAnother;
  return {
    step: fresh && !resume ? { kind: "details" } : { kind: "login" },
    fresh,
    recovery: !!recovery,
    details: draft ?? linkAnother?.creator ?? resume?.details ?? { name: "", gender: "" },
    draftId: draft?.id ?? resume?.draftId,
    taken,
    platform,
    method: method ?? defaultMethod(platform),
    busy: IDLE,
    ...(consent?.resume && { resume: consent.resume }),
  };
}

export function canNext(s: WizardState): boolean {
  return s.step.kind === "linked" && !s.step.busy && !s.busy.proxy;
}

export const signInBusy = (s: WizardState): boolean => s.busy.login || s.busy.extension || s.busy.paste;

export const canBack = (s: WizardState): boolean =>
  s.step.kind === "platform" || (s.step.kind === "login" && s.fresh && !signInBusy(s));

export const canClose = (s: WizardState): boolean => !s.busy.extension && !s.busy.paste && !s.busy.proxy;

export const canPickPlatform = (s: WizardState, p: Platform): boolean =>
  (s.step.kind === "login" || s.step.kind === "platform") && !signInBusy(s) && !s.recovery && !s.taken.includes(p);

const go = (state: WizardState, step: WizardStep): WizardState => ({ ...state, step });
const saving = (step: WizardStep): step is LinkedStep => step.kind === "linked" && step.busy;

function setField(state: WizardState, action: Extract<WizardAction, { type: "setField" }>): WizardState {
  const { step } = state;
  switch (action.field) {
    case "method":
      if (step.kind !== "login" || signInBusy(state) || state.method === action.value
          || !methodChoices(state.platform).includes(action.value)) return state;
      return { ...state, method: action.value };
    case "platform":
      if (state.platform === action.value || !canPickPlatform(state, action.value)) return state;
      return { ...state, platform: action.value, method: defaultMethod(action.value) };
    case "account":
      return step.kind === "linked" && !step.busy ? go(state, { ...step, account: action.value }) : state;
  }
}

export function wizardReducer(state: WizardState, action: WizardAction): WizardState {
  const { step } = state;
  switch (action.type) {
    case "setDetails":
      return step.kind === "details" ? { ...state, details: action.value } : state;
    case "detailsNext":
      return step.kind === "details" ? go(state, { kind: "platform" }) : state;
    case "platformNext":
      return step.kind === "platform" ? go(state, { kind: "login" }) : state;
    case "back":
      if (!canBack(state)) return state;
      return go(state, step.kind === "platform" ? { kind: "details" } : { kind: "platform" });
    case "setField":
      return setField(state, action);
    case "linked":
      if (step.kind !== "login" || state.platform !== action.platform) return state;
      return {
        ...state, busy: { ...state.busy, login: false, extension: false, paste: false },
        step: { kind: "linked", accountId: action.accountId, account: action.account, busy: false },
      };
    case "profile":
      if (step.kind !== "linked" || step.busy || state.recovery || step.accountId !== action.accountId
          || !action.name.trim() || step.account.nickname.trim()) return state;
      return go(state, { ...step, account: { ...step.account, nickname: action.name.trim() } });
    case "submitStart":
      if (step.kind !== "linked" || state.recovery || !canNext(state)) return state;
      return go(state, { ...step, busy: true });
    case "submitOk":
      return saving(step) ? go(state, { kind: "success" }) : state;
    case "submitErr":
      return saving(step) ? go(state, { ...step, busy: false }) : state;
    case "busy":
      return state.busy[action.source] === action.value ? state
        : { ...state, busy: { ...state.busy, [action.source]: action.value } };
    case "resumeUsed":
      return state.resume ? { ...state, resume: undefined } : state;
  }
}

export function linkTimeWrite(
  s: Pick<WizardState, "recovery" | "draftId" | "details">, hasProfile: boolean,
): { profile: CreatorProfile } | { dropDraft: string } | null {
  if (s.recovery) return null;
  if (hasProfile) return s.draftId ? { dropDraft: s.draftId } : null;
  const { name, gender, avatar } = s.details;
  return { profile: { name, gender, avatar, unfinished: true } };
}

export const profileName = (me: { name?: string | null; username?: string | null } | null | undefined): string =>
  me?.name?.trim() || me?.username?.trim() || "";

export function buildAccountPayload(
  s: Pick<WizardState, "details" | "draftId">, step: LinkedStep, roster: Employee[] | null, fallbackName = "",
): Parameters<ReturnType<typeof useSaveAccountDetails>["mutate"]>[0] {
  const nickname = step.account.nickname.trim() || fallbackName.trim();
  return {
    accountId: step.accountId, before: "", roster, details: { ...step.account, nickname },
    creator: s.details.name.trim() ? s.details : undefined, draftId: s.draftId,
  };
}

export function useWizardReducer(init: Parameters<typeof initialWizard>[0]): [WizardState, (a: WizardAction) => boolean] {
  // One reduction per action: a useReducer would run the reducer a second time.
  const [state, setState] = useState(() => initialWizard(init));
  const latest = useRef(state);
  const dispatch = useCallback((action: WizardAction): boolean => {
    const after = wizardReducer(latest.current, action);
    if (after === latest.current) return false;
    latest.current = after;
    setState(after);
    return true;
  }, []);
  return [state, dispatch];
}
