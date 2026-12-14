export const TOKEN_DAYS = [30, 90, 365] as const;
export type TokenDays = (typeof TOKEN_DAYS)[number];
export const DEFAULT_DAYS: TokenDays = 90;

export function toTokenDays(v: string | number): TokenDays {
  const n = Number(v);
  return (TOKEN_DAYS as readonly number[]).includes(n) ? (n as TokenDays) : DEFAULT_DAYS;
}
export const NAME_MAX = 64;
export const TOKEN_ACCESS = ["full", "read"] as const;
export type TokenAccess = (typeof TOKEN_ACCESS)[number];

export function toTokenAccess(v: string): TokenAccess {
  return v === "read" ? "read" : "full";
}

export interface AccessTokensForm {
  open: boolean;
  name: string;
  days: TokenDays;
  access: TokenAccess;
  created: { name: string; token: string } | null;
  revoking: boolean;
  error: string | null;
  unrevoked: { id: number; name: string } | null;
}

export type Action =
  | { type: "open" }
  | { type: "close" }
  | { type: "name"; value: string }
  | { type: "days"; value: TokenDays }
  | { type: "access"; value: TokenAccess }
  | { type: "created"; name: string; token: string }
  | { type: "revoking" }
  | { type: "error"; value: string; unrevoked?: { id: number; name: string } | null };

export const INITIAL_FORM: AccessTokensForm = {
  open: false, name: "", days: DEFAULT_DAYS, access: "full", created: null, revoking: false, error: null, unrevoked: null,
};

export function accessTokensFormReducer(state: AccessTokensForm, action: Action): AccessTokensForm {
  switch (action.type) {
    case "open":
      return { ...INITIAL_FORM, open: true };
    case "close":
      return INITIAL_FORM;
    case "name":
      return state.created ? state : { ...state, name: action.value, revoking: false, error: null, unrevoked: null };
    case "days":
      return state.created ? state : { ...state, days: action.value, revoking: false, error: null, unrevoked: null };
    case "access":
      return state.created ? state : { ...state, access: action.value, revoking: false, error: null, unrevoked: null };
    case "created":
      return state.open
        ? { ...state, created: { name: action.name, token: action.token }, revoking: false, error: null, unrevoked: null }
        : state;
    case "revoking":
      return state.open && !state.created ? { ...state, revoking: true, error: null, unrevoked: null } : state;
    case "error":
      return state.open && !state.created
        ? { ...state, revoking: false, error: action.value, unrevoked: action.unrevoked ?? null }
        : state;
  }
}

export function canSubmit(s: AccessTokensForm): boolean {
  const name = s.name.trim();
  return s.open && s.created === null && !s.revoking && name.length > 0 && name.length <= NAME_MAX;
}

export function buildPayload(s: AccessTokensForm): { name: string; days: TokenDays; access: TokenAccess } {
  return { name: s.name.trim(), days: s.days, access: s.access };
}
