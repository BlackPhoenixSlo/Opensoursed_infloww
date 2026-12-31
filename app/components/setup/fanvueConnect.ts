import { refusalCodeText } from "@/components/setup/connectRefusal";
import type { CreatorDetails } from "@/lib/creatorProfiles";
import { tabOwner } from "@/lib/draftOwner";

export const NOT_CONFIGURED = "not_configured";
export const LINK_DEADLINE_MS = 10 * 60_000;
export const POLL_TIMEOUT_MS = 15_000;
const FAST_POLLS = 40;

export type LinkPoll =
  | { state: "pending" }
  | { state: "linked"; account_id: string; warning?: string }
  | { state: "error"; error: string };

export type ConnectState =
  | { kind: "idle" }
  | { kind: "not_configured" }
  | { kind: "starting" }
  | { kind: "awaiting"; linkId: string; polls: number; deadline: number; windowClosed?: boolean }
  | { kind: "linked"; accountId: string; warning?: string }
  | { kind: "error"; reason: string };

export type ConnectAction =
  | { type: "start" }
  | { type: "started"; linkId: string; now: number; closed?: boolean }
  | { type: "poll"; linkId: string; result: LinkPoll; now: number }
  | { type: "pollFailed"; linkId: string; status: number; now: number }
  | { type: "windowClosed"; linkId: string }
  | { type: "error"; reason: string }
  | { type: "reset" };

export type Resume = { linkId: string } | { error: string };

export interface LinkContext { fresh: boolean; details: CreatorDetails; draftId?: string; accountId?: string }

const contextKey = (linkId: string) => `fanvue-link:${linkId}`;
const PENDING_KEY = "fanvue-link-pending";
const CONSENT_WINDOW_KEY = "fanvue-consent-window";

export function saveLinkContext(linkId: string, ctx: LinkContext): void {
  try {
    sessionStorage.setItem(contextKey(linkId), JSON.stringify({ owner: tabOwner(), ctx }));
    sessionStorage.setItem(PENDING_KEY, linkId);
  } catch { }
}

export function takeLinkContext(linkId: string): LinkContext | undefined {
  try {
    const raw = sessionStorage.getItem(contextKey(linkId));
    sessionStorage.removeItem(contextKey(linkId));
    if (sessionStorage.getItem(PENDING_KEY) === linkId) sessionStorage.removeItem(PENDING_KEY);
    if (!raw) return undefined;
    const saved = JSON.parse(raw) as { owner?: string | null; ctx?: LinkContext };
    return saved.owner === tabOwner() ? saved.ctx : undefined;
  } catch {
    return undefined;
  }
}

export function takePendingLinkContext(): LinkContext | undefined {
  try {
    const linkId = sessionStorage.getItem(PENDING_KEY);
    return linkId === null ? undefined : takeLinkContext(linkId);
  } catch {
    return undefined;
  }
}

export function markConsentWindow(win: Window): void {
  try {
    win.sessionStorage.setItem(CONSENT_WINDOW_KEY, "1");
  } catch { }
}

export function takeConsentWindowMark(): boolean {
  try {
    const marked = sessionStorage.getItem(CONSENT_WINDOW_KEY) !== null;
    sessionStorage.removeItem(CONSENT_WINDOW_KEY);
    return marked;
  } catch {
    return false;
  }
}

const awaiting = (linkId: string, now: number): ConnectState => ({ kind: "awaiting", linkId, polls: 0, deadline: now + LINK_DEADLINE_MS });

export const initialConnect = (resume: Resume | undefined, now: number): ConnectState => {
  if (!resume) return { kind: "idle" };
  return "linkId" in resume ? awaiting(resume.linkId, now) : { kind: "error", reason: resume.error };
};

export const canStart = (s: ConnectState): boolean => s.kind === "idle" || s.kind === "not_configured" || s.kind === "error";

export const pollDelay = (s: ConnectState): number | null => {
  if (s.kind !== "awaiting") return null;
  if (s.windowClosed) return 0;
  return s.polls < FAST_POLLS ? 1500 : 5000;
};

export const pollTimeout = (s: ConnectState, now: number): number =>
  s.kind === "awaiting" ? Math.max(0, Math.min(POLL_TIMEOUT_MS, s.deadline - now)) : 0;

type Awaiting = Extract<ConnectState, { kind: "awaiting" }>;

const failed = (reason: string): ConnectState => (reason === NOT_CONFIGURED ? { kind: "not_configured" } : { kind: "error", reason });

function again(s: Awaiting, now: number): ConnectState {
  if (s.windowClosed) return { kind: "error", reason: "window_closed" };
  return now >= s.deadline ? { kind: "error", reason: "timeout" } : { ...s, polls: s.polls + 1 };
}

function polled(s: Awaiting, r: LinkPoll, now: number): ConnectState {
  switch (r.state) {
    case "pending":
      return again(s, now);
    case "linked":
      return r.warning ? { kind: "linked", accountId: r.account_id, warning: r.warning } : { kind: "linked", accountId: r.account_id };
    case "error":
      return failed(r.error);
  }
}

const POLL_REFUSAL: Record<number, string> = { 401: "session_expired", 403: "principal_mismatch", 404: "expired" };

function pollFailed(s: Awaiting, status: number, now: number): ConnectState {
  if (status === 0 || status >= 500) return again(s, now);
  return failed(POLL_REFUSAL[status] ?? `poll_failed:${status}`);
}

export function reduce(state: ConnectState, action: ConnectAction): ConnectState {
  switch (action.type) {
    case "start":
      return canStart(state) ? { kind: "starting" } : state;
    case "started":
      if (state.kind !== "starting") return state;
      return action.closed ? { kind: "error", reason: "window_closed" } : awaiting(action.linkId, action.now);
    case "poll":
      return state.kind === "awaiting" && state.linkId === action.linkId ? polled(state, action.result, action.now) : state;
    case "pollFailed":
      return state.kind === "awaiting" && state.linkId === action.linkId ? pollFailed(state, action.status, action.now) : state;
    case "windowClosed":
      return state.kind === "awaiting" && state.linkId === action.linkId && !state.windowClosed ? { ...state, windowClosed: true } : state;
    case "error":
      return state.kind === "starting" || state.kind === "awaiting" ? failed(action.reason) : state;
    case "reset":
      return state.kind === "awaiting" || state.kind === "error" || state.kind === "not_configured" ? { kind: "idle" } : state;
  }
}

const ERROR_TEXT: Record<string, string> = {
  expired: "The Fanvue link expired. Try again.",
  timeout: "The Fanvue link got no answer in 10 minutes. Try again.",
  window_closed: "The Fanvue window was closed before the link finished. Try again.",
  start_timeout: "The Relay did not answer. Try again.",
  session_expired: "Your session expired during the Fanvue link. Sign in and try again.",
  principal_mismatch: "This Fanvue link was started by another user.",
  account_mismatch: "That Fanvue account is not the creator being relinked.",
  not_a_creator: "Connect each creator directly: approve on Fanvue signed in as the creator, not a fan or team account.",
  creator_taken: "That Fanvue creator is already linked to another agency.",
  not_your_creator: "Only the agency that owns this creator can relink it.",
  creator_unowned: "This Fanvue creator's last link did not finish. An admin needs to relink it.",
  sign_in_required: "Your session expired during the Fanvue link. Sign in and try again.",
  not_configured: "Fanvue app not configured.",
  no_refresh_token: "Fanvue gave no refresh token. Try again.",
  prove_failed: "Fanvue didn't confirm the account. Try again.",
  save_failed: "Fanvue said yes, but saving the link failed. Try again.",
  relink_raced: "This creator was linked again in the meantime. Refresh the page.",
  start_failed: "The Fanvue link didn't start. Try again.",
  missing_scope: "Fanvue consent was missing a permission. Approve every permission and try again.",
};

export const errorText = (reason: string): string => {
  if (ERROR_TEXT[reason]) return ERROR_TEXT[reason];
  if (reason.startsWith("consent:")) return "Fanvue consent was declined.";
  const refused = refusalCodeText(reason);
  if (refused) return refused;
  return /^[a-z0-9_:]+$/.test(reason) ? `Fanvue link failed (${reason}).` : reason;
};
