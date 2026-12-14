export interface ShiftForm {
  fans: number;
  minutes: number;
}
export type ShiftAction = { type: "fans" | "minutes"; value: number };
export const INITIAL_SHIFT: ShiftForm = { fans: 3, minutes: 15 };
export function shiftReducer(s: ShiftForm, a: ShiftAction): ShiftForm {
  return { ...s, [a.type]: a.value };
}

export interface LinkForm {
  label: string;
  max: number;
}
export type LinkAction =
  | { type: "label"; value: string }
  | { type: "max"; value: number; cap: number }
  | { type: "made" };
export const INITIAL_LINK: LinkForm = { label: "", max: 20 };
export function linkReducer(s: LinkForm, a: LinkAction): LinkForm {
  switch (a.type) {
    case "label":
      return { ...s, label: a.value };
    case "max":
      return { ...s, max: Math.max(1, Math.min(a.cap, a.value || 1)) };
    case "made":
      return { ...s, label: "" };
  }
}
export const buildLinkPayload = (s: LinkForm) => ({ label: s.label.trim(), max_starts: s.max });

export interface ApplicantLogin {
  name: string;
  username: string;
  password: string;
}
export interface HiringForm {
  name: string;
  login: ApplicantLogin | null;
}
export type HiringAction =
  | { type: "name"; value: string }
  | { type: "added"; login: ApplicantLogin };
export const INITIAL_HIRING: HiringForm = { name: "", login: null };
export function hiringReducer(s: HiringForm, a: HiringAction): HiringForm {
  switch (a.type) {
    case "name":
      return { ...s, name: a.value };
    case "added":
      return { name: "", login: a.login };
  }
}
export const canAddApplicant = (s: HiringForm) => !!s.name.trim();

export interface ReviewForm {
  account: string | null;
  fan: string;
}
export type ReviewAction =
  | { type: "account"; id: string | null }
  | { type: "fan"; id: string };
export const INITIAL_REVIEW: ReviewForm = { account: null, fan: "" };
export function reviewReducer(s: ReviewForm, a: ReviewAction): ReviewForm {
  switch (a.type) {
    case "account":
      return { account: a.id || null, fan: "" };
    case "fan":
      return { ...s, fan: a.id };
  }
}
export const canReview = (s: ReviewForm) => !!s.account && !!s.fan;
export function buildReviewPayload(s: ReviewForm): { account_id: string; fan_id: string } | null {
  return s.account && s.fan ? { account_id: s.account, fan_id: s.fan } : null;
}
