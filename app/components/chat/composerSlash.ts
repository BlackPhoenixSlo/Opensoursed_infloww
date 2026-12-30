export interface SlashState {
  token: string | null;
  closedFor: string | null;
}

export type SlashAction =
  | { type: "text"; text: string }
  | { type: "dismiss" }
  | { type: "reset" };

export function slashToken(text: string): string | null {
  return /^\/\S*$/.test(text) ? text.slice(1) : null;
}

export function initialSlash(text: string): SlashState {
  return { token: slashToken(text), closedFor: null };
}

export function slashReducer(state: SlashState, action: SlashAction): SlashState {
  switch (action.type) {
    case "text": {
      const token = slashToken(action.text);
      return token === state.token ? state : { token, closedFor: null };
    }
    case "dismiss":
      return state.closedFor === state.token ? state : { ...state, closedFor: state.token };
    case "reset":
      return state.closedFor === null ? state : { ...state, closedFor: null };
  }
}

export function activeSlashQuery(state: SlashState): string | null {
  return state.token === state.closedFor ? null : state.token;
}
