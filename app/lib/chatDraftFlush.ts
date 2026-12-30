let flusher: ((store?: Storage | null, leaving?: boolean) => void) | null = null;

export function registerChatDraftFlush(fn: (store?: Storage | null, leaving?: boolean) => void): void {
  flusher = fn;
}

export function flushLoadedChatDrafts(store?: Storage | null, leaving?: boolean): void {
  flusher?.(store, leaving);
}
