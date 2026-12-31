let flusher: ((store?: Storage | null) => void) | null = null;

export function registerChatDraftFlush(fn: (store?: Storage | null) => void): void {
  flusher = fn;
}

export function flushLoadedChatDrafts(store?: Storage | null): void {
  flusher?.(store);
}
