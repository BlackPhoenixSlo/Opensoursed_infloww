export interface ComposerTextSignal {
  hasRaw: boolean;
  hasTrimmed: boolean;
  slash: string | null;
  outSendMatches: boolean;
  richMatches: boolean;
}

export interface ComposerSignalState {
  signal: ComposerTextSignal;
  slashClosedFor: string | null;
}

export type ComposerSignalAction =
  | { type: "signal"; next: ComposerTextSignal }
  | { type: "dismissSlash"; text: string }
  | { type: "resetSlash" };

export const richMatches = (richPlain: string | null, text: string): boolean =>
  richPlain !== null && richPlain.trim() === text.trim();

export function slashToken(text: string): string | null {
  return /^\/\S*$/.test(text) ? text.slice(1) : null;
}

export function textSignal(
  text: string,
  outSendDraft: string | null,
  richPlain: string | null,
): ComposerTextSignal {
  const trimmed = text.trim();
  return {
    hasRaw: text.length > 0,
    hasTrimmed: trimmed.length > 0,
    slash: slashToken(text),
    outSendMatches: outSendDraft !== null && trimmed === outSendDraft,
    richMatches: richMatches(richPlain, text),
  };
}

export function sameTextSignal(a: ComposerTextSignal, b: ComposerTextSignal): boolean {
  return (
    a.hasRaw === b.hasRaw &&
    a.hasTrimmed === b.hasTrimmed &&
    a.slash === b.slash &&
    a.outSendMatches === b.outSendMatches &&
    a.richMatches === b.richMatches
  );
}

export function initialComposerSignal(initialText: string, richPlain: string | null): ComposerSignalState {
  return {
    signal: textSignal(initialText, null, richPlain),
    slashClosedFor: null,
  };
}

export function composerSignalReducer(
  state: ComposerSignalState,
  action: ComposerSignalAction,
): ComposerSignalState {
  switch (action.type) {
    case "signal": {
      const sameSig = sameTextSignal(state.signal, action.next);
      const nextClosed = state.slashClosedFor !== null && action.next.slash !== state.slashClosedFor
        ? null
        : state.slashClosedFor;
      if (sameSig && nextClosed === state.slashClosedFor) return state;
      return {
        signal: sameSig ? state.signal : action.next,
        slashClosedFor: nextClosed,
      };
    }
    case "dismissSlash": {
      const closed = slashToken(action.text);
      return state.slashClosedFor === closed ? state : { ...state, slashClosedFor: closed };
    }
    case "resetSlash":
      return state.slashClosedFor === null ? state : { ...state, slashClosedFor: null };
  }
}

export function activeSlashQuery(state: ComposerSignalState): string | null {
  return state.signal.slash !== null && state.signal.slash !== state.slashClosedFor
    ? state.signal.slash
    : null;
}
