export interface SlashState {
  token: string | null;
  closedFor: string | null;
  sticky: boolean;
}

export type SlashAction =
  | { type: "text"; text: string }
  | { type: "dismiss"; sticky: boolean }
  | { type: "reset" };

export function slashToken(text: string): string | null {
  return /^\/(?!\s)[^\n]*$/.test(text) ? text.slice(1) : null;
}

function isDismissed({ token, closedFor, sticky }: SlashState): boolean {
  if (closedFor === null || token === null) return false;
  return sticky ? token.startsWith(closedFor) : token === closedFor;
}

export function initialSlash(text: string): SlashState {
  return { token: slashToken(text), closedFor: null, sticky: false };
}

export function slashReducer(state: SlashState, action: SlashAction): SlashState {
  switch (action.type) {
    case "text": {
      const token = slashToken(action.text);
      if (token === state.token) return state;
      const next = { ...state, token };
      return isDismissed(next) ? next : { ...next, closedFor: null };
    }
    case "dismiss":
      return state.token === null || isDismissed(state)
        ? state
        : { ...state, closedFor: state.token, sticky: action.sticky };
    case "reset":
      return state.closedFor === null ? state : { ...state, closedFor: null };
  }
}

export function activeSlashQuery(state: SlashState): string | null {
  return isDismissed(state) ? null : state.token;
}
