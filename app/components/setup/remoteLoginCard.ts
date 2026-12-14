import { RETRY_LABEL, type RemoteLoginStatus } from "@/components/setup/remoteLogin";
import type { AccountPlatform } from "@/lib/platform";

export type ActivationState =
  | { kind: "idle" }
  | { kind: "pending"; accountId: string }
  | { kind: "failed"; accountId: string; error: string }
  | { kind: "done"; accountId: string };

export interface LoginAttempt {
  jobId: string;
  cellAccountId: string | undefined;
}

export interface LoginCardState {
  email: string;
  password: string;
  attempt: LoginAttempt | null;
  movedTarget: string | null;
  handoffTo: string | null;
  startError: string | null;
  slowKey: string | null;
  activation: ActivationState;
}

export type LoginCardAction =
  | { type: "setEmail"; value: string }
  | { type: "setPassword"; value: string }
  | { type: "startSubmitted" }
  | { type: "started"; jobId: string; cellAccountId: string | undefined }
  | { type: "startFailed"; message: string }
  | { type: "handoffStarted"; accountId: string }
  | { type: "handoffPaused"; accountId: string; message: string }
  | { type: "slowElapsed"; key: string }
  | { type: "activationStarted"; accountId: string }
  | { type: "activationSucceeded"; accountId: string }
  | { type: "activationFailed"; accountId: string; message: string };

export const INITIAL_LOGIN_CARD: LoginCardState = {
  email: "",
  password: "",
  attempt: null,
  movedTarget: null,
  handoffTo: null,
  startError: null,
  slowKey: null,
  activation: { kind: "idle" },
};

export function loginCardReducer(state: LoginCardState, action: LoginCardAction): LoginCardState {
  switch (action.type) {
    case "setEmail":
      return state.email === action.value ? state : { ...state, email: action.value };
    case "setPassword":
      return state.password === action.value ? state : { ...state, password: action.value };
    case "startSubmitted":
      return {
        ...state,
        startError: null,
        slowKey: null,
        activation: state.activation.kind === "idle" ? state.activation : { kind: "idle" },
      };
    case "started":
      return {
        ...state,
        password: "",
        attempt: { jobId: action.jobId, cellAccountId: action.cellAccountId },
        handoffTo: null,
        startError: null,
        slowKey: null,
        activation: { kind: "idle" },
      };
    case "startFailed":
      return {
        ...state,
        attempt: state.handoffTo !== null ? null : state.attempt,
        handoffTo: null,
        startError: `Couldn't start the login: ${action.message}`,
        slowKey: null,
      };
    case "handoffStarted":
      return {
        ...state,
        movedTarget: action.accountId,
        handoffTo: action.accountId,
        startError: null,
        slowKey: null,
      };
    case "handoffPaused":
      return {
        ...state,
        attempt: null,
        movedTarget: action.accountId,
        handoffTo: null,
        startError: action.message,
        slowKey: null,
      };
    case "slowElapsed":
      return state.slowKey === action.key ? state : { ...state, slowKey: action.key };
    case "activationStarted":
      return { ...state, activation: { kind: "pending", accountId: action.accountId } };
    case "activationSucceeded":
      return { ...state, activation: { kind: "done", accountId: action.accountId } };
    case "activationFailed":
      return {
        ...state,
        activation: { kind: "failed", accountId: action.accountId, error: action.message },
      };
  }
}

export function canStartLogin(
  state: LoginCardState,
  flags: { startPending: boolean; running: boolean },
): boolean {
  return (
    state.email.trim() !== ""
    && state.password !== ""
    && !flags.startPending
    && !flags.running
    && state.handoffTo === null
    && state.activation.kind !== "pending"
  );
}

export function isCardBusy(
  state: LoginCardState,
  flags: { startPending: boolean; running: boolean },
): boolean {
  return flags.startPending || flags.running || state.handoffTo !== null || state.activation.kind === "pending";
}

export function computeSlowKey(
  attempt: LoginAttempt | null,
  status: RemoteLoginStatus | undefined,
  running: boolean,
): string | null {
  if (!running || !attempt || !status) return null;
  if (!RETRY_LABEL[status.state]) return null;
  return `${attempt.jobId}|${status.state}|${status.message}`;
}

export interface StartRequestInput {
  moved?: string;
  password: string;
  defaultPlatform: boolean;
  platform: AccountPlatform;
  expectedAccountId?: string;
  cellAccountId?: string;
  keepProxy: boolean;
  initialNickname: string;
}

export interface StartRequest {
  cellAccountId: string | undefined;
  body: {
    email: string;
    password: string;
    backend: "browserbase";
    platform: AccountPlatform | undefined;
    expected_account_id?: string;
    proxy: "none" | undefined;
    nickname: string | undefined;
  };
}

export function buildStartRequest(state: LoginCardState, input: StartRequestInput): StartRequest {
  const target = input.moved || state.movedTarget || undefined;
  const expected = target || input.expectedAccountId;
  const cellAccountId = target || input.cellAccountId;
  return {
    cellAccountId,
    body: {
      email: state.email.trim(),
      password: input.password,
      backend: "browserbase",
      platform: input.defaultPlatform ? undefined : input.platform,
      ...(expected === undefined ? {} : { expected_account_id: expected }),
      proxy: input.keepProxy ? "none" : undefined,
      nickname: input.initialNickname.trim() || undefined,
    },
  };
}
