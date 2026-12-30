export interface ComposerTextSignal {
  hasRaw: boolean;
  hasTrimmed: boolean;
  outSendMatches: boolean;
  richMatches: boolean;
}

export const richMatches = (richPlain: string | null, text: string): boolean =>
  richPlain !== null && richPlain.trim() === text.trim();

export function textSignal(
  text: string,
  outSendDraft: string | null,
  richPlain: string | null,
): ComposerTextSignal {
  const trimmed = text.trim();
  return {
    hasRaw: text.length > 0,
    hasTrimmed: trimmed.length > 0,
    outSendMatches: outSendDraft !== null && trimmed === outSendDraft,
    richMatches: richMatches(richPlain, text),
  };
}

export function sameTextSignal(a: ComposerTextSignal, b: ComposerTextSignal): boolean {
  return (
    a.hasRaw === b.hasRaw &&
    a.hasTrimmed === b.hasTrimmed &&
    a.outSendMatches === b.outSendMatches &&
    a.richMatches === b.richMatches
  );
}
