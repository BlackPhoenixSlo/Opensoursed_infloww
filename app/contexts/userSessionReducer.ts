import type { AuthedUserDTO } from "./UserContext";

export type ProbePhase = "boot" | "revalidate";

export type BootStatus = "probing" | "settled" | "unreachable";

export type AuthBanner = "blocked" | "slow";

export const REVALIDATE_COOLDOWN_MS = 30_000;

export interface UserSessionState {
  user: AuthedUserDTO | null;
  boot: BootStatus;
  painted: AuthedUserDTO | null;
  revalidating: boolean;
  banner: AuthBanner | null;
  formUp: boolean;
  retries: number;
  checkedAt?: number | null;
  bootStale?: true;
}

export type UserSessionAction =
  | { type: "bootStart"; snapshot: AuthedUserDTO | null }
  | { type: "bootOk"; user: AuthedUserDTO | null; at?: number }
  | { type: "bootNetErr" }
  | { type: "bootAuthErr"; at?: number }
  | { type: "bootBlocked" }
  | { type: "probeSlow" }
  | { type: "revalidateStart"; hidden: boolean; now?: number; force?: boolean }
  | { type: "revalidateOk"; user: AuthedUserDTO | null; at?: number }
  | { type: "revalidateNetErr" }
  | { type: "revalidateAuthErr"; at?: number }
  | { type: "confirmed"; user: AuthedUserDTO; at?: number }
  | { type: "unconfirmed"; user: AuthedUserDTO; at?: number }
  | { type: "logout"; at?: number };

export type UserSessionEffect =
  | { type: "fetchMe"; phase: ProbePhase }
  | { type: "snapshot"; user: AuthedUserDTO | null }
  | { type: "wipeCaches" }
  | { type: "dropInline" }
  | { type: "dropProbes" }
  | { type: "retryBoot"; ms: number };

export interface UserSessionStep {
  state: UserSessionState;
  effects: UserSessionEffect[];
}

export const initialUserSession: UserSessionState = {
  user: null, boot: "probing", painted: null, revalidating: false, banner: null, formUp: false, retries: 0,
};

const RETRY_MIN_MS = 2_000;
const RETRY_MAX_MS = 30_000;

export type MeOutcome =
  | { type: "answered"; user: AuthedUserDTO | null }
  | { type: "refused"; status: number }
  | { type: "netError"; error: unknown };

const PROBE_ACTIONS = {
  boot: { ok: "bootOk", auth: "bootAuthErr", net: "bootNetErr", blocked: "bootBlocked" },
  revalidate: { ok: "revalidateOk", auth: "revalidateAuthErr", net: "revalidateNetErr", blocked: "revalidateNetErr" },
} as const;

export function probeAction(phase: ProbePhase, o: MeOutcome, at?: number): UserSessionAction {
  const t = PROBE_ACTIONS[phase];
  const stamp = at !== undefined ? { at } : {};
  if (o.type === "answered") return { type: t.ok, user: o.user, ...stamp };
  if (o.type === "refused" && o.status === 403) return { type: t.blocked };
  return o.type === "refused" && o.status === 401 ? { type: t.auth, ...stamp } : { type: t.net };
}

export type GateScreen = "loading" | "signed-in" | "retry" | "login";

export function gateScreen(
  s: Pick<UserSessionState, "user" | "boot" | "formUp">,
  chatter: { present: boolean; loading: boolean; unreachable?: boolean },
): GateScreen {
  if (s.formUp) return s.user || chatter.present ? "signed-in" : "login";
  if (s.user || chatter.present) return "signed-in";
  if (s.boot === "probing" || chatter.loading) return "loading";
  return s.boot === "unreachable" || chatter.unreachable ? "retry" : "login";
}

function sameUser(a: AuthedUserDTO | null, b: AuthedUserDTO | null): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  return a.user_id === b.user_id
    && a.username === b.username
    && a.is_admin === b.is_admin
    && a.created_at === b.created_at
    && (a.impersonating?.real_user_id ?? null) === (b.impersonating?.real_user_id ?? null)
    && (a.impersonating?.real_username ?? null) === (b.impersonating?.real_username ?? null);
}

function withStamp(state: UserSessionState, at?: number): UserSessionState {
  return at !== undefined ? { ...state, checkedAt: at } : state;
}

function commit(state: UserSessionState, user: AuthedUserDTO | null, at?: number): UserSessionStep {
  const nextUser = sameUser(state.user, user) ? state.user : user;
  return { state: withStamp({ ...state, user: nextUser }, at), effects: [{ type: "snapshot", user: nextUser }] };
}

function settleBoot(state: UserSessionState, user: AuthedUserDTO | null, at?: number): UserSessionStep {
  // Only boot wipes caches on an identity change; revalidation never does.
  const switched = !!state.painted && !!user && user.user_id !== state.painted.user_id;
  const { bootStale: _drop, ...rest } = state;
  const step = commit({ ...rest, boot: "settled", painted: null, banner: null, retries: 0 }, user, at);
  return switched ? { ...step, effects: [{ type: "wipeCaches" }, ...step.effects] } : step;
}

function adopt(state: UserSessionState, user: AuthedUserDTO | null, snapshot: AuthedUserDTO | null, at?: number): UserSessionStep {
  return {
    state: withStamp(
      { user, boot: "settled", painted: null, revalidating: false, banner: null, formUp: !!user && state.formUp, retries: 0 },
      at,
    ),
    effects: [{ type: "dropProbes" }, { type: "snapshot", user: snapshot }],
  };
}

export function decideUserSession(state: UserSessionState, action: UserSessionAction): UserSessionStep {
  const step = decide(state, action);
  const prev = state.user?.user_id ?? null;
  if (!prev || prev === (step.state.user?.user_id ?? null)) return step;
  return { ...step, effects: [{ type: "dropInline" }, ...step.effects] };
}

function decide(state: UserSessionState, action: UserSessionAction): UserSessionStep {
  switch (action.type) {
    case "bootStart": {
      if (state.boot === "settled" || (state.boot === "probing" && state.banner)) return { state, effects: [] };
      const s: UserSessionState = action.snapshot
        ? { ...state, user: action.snapshot, boot: "probing", painted: action.snapshot, revalidating: false,
          banner: null, formUp: false }
        : { ...state, boot: "probing", revalidating: false };
      return { state: s, effects: [{ type: "dropProbes" }, { type: "fetchMe", phase: "boot" }] };
    }
    case "bootOk":
      return settleBoot(state, action.user, action.at);
    case "bootAuthErr":
      return settleBoot(state, null, action.at);
    // Unreachable relay neither signs in nor out: a painted session rides out a restart and re-probes; else the retry screen.
    case "bootNetErr": {
      if (state.painted) {
        const ms = Math.min(RETRY_MIN_MS * 2 ** state.retries, RETRY_MAX_MS);
        return {
          state: { ...state, user: state.painted, boot: "unreachable", retries: state.retries + 1 },
          effects: [{ type: "retryBoot", ms }],
        };
      }
      const slow = state.banner === "slow";
      return { state: { ...state, user: null, boot: "unreachable", banner: slow ? "slow" : null, formUp: slow }, effects: [] };
    }
    case "bootBlocked":
      return { state: { ...state, user: null, boot: "unreachable", banner: "blocked", formUp: true }, effects: [] };
    case "probeSlow":
      if (state.boot !== "probing" || state.user) return { state, effects: [] };
      return { state: { ...state, banner: "slow", formUp: true }, effects: [] };
    // No-op while unreachable: only Retry re-runs the boot, so a focus can't shut the gate on a signed-in shell.
    case "revalidateStart":
      if (action.force) {
        if (state.boot === "probing") {
          if (action.hidden) {
            return {
              state: { ...state, bootStale: true, checkedAt: null },
              effects: [{ type: "dropInline" }, { type: "dropProbes" }],
            };
          }
          const { bootStale: _drop, ...rest } = state;
          return {
            state: { ...rest, checkedAt: null },
            effects: [{ type: "dropInline" }, { type: "dropProbes" }, { type: "fetchMe", phase: "boot" }],
          };
        }
        if (action.hidden) {
          if (state.revalidating) {
            return { state: { ...state, revalidating: false, checkedAt: null }, effects: [{ type: "dropProbes" }] };
          }
          return state.checkedAt != null ? { state: { ...state, checkedAt: null }, effects: [] } : { state, effects: [] };
        }
        if (state.boot !== "settled") return { state, effects: [] };
        const effects: UserSessionEffect[] = state.revalidating
          ? [{ type: "dropProbes" }, { type: "fetchMe", phase: "revalidate" }]
          : [{ type: "fetchMe", phase: "revalidate" }];
        return { state: { ...state, revalidating: true, checkedAt: null }, effects };
      }
      if (!action.hidden && state.boot === "probing" && state.bootStale) {
        const { bootStale: _drop, ...rest } = state;
        return {
          state: rest,
          effects: [{ type: "dropInline" }, { type: "dropProbes" }, { type: "fetchMe", phase: "boot" }],
        };
      }
      if (action.hidden || state.revalidating || state.boot !== "settled") return { state, effects: [] };
      if (action.now !== undefined && state.checkedAt != null && action.now - state.checkedAt < REVALIDATE_COOLDOWN_MS) {
        return { state, effects: [] };
      }
      return { state: { ...state, revalidating: true }, effects: [{ type: "fetchMe", phase: "revalidate" }] };
    case "revalidateOk":
      return commit({ ...state, revalidating: false }, action.user, action.at);
    case "revalidateAuthErr":
      return commit({ ...state, revalidating: false }, null, action.at);
    // Transient hiccup: keep the user, retry on next focus.
    case "revalidateNetErr":
      return { state: { ...state, revalidating: false }, effects: [] };
    case "confirmed":
      return adopt(state, action.user, action.user, action.at);
    case "unconfirmed":
      return adopt(state, action.user, null, action.at);
    case "logout":
      return adopt(state, null, null, action.at);
  }
}
