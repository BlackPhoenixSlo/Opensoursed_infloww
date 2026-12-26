import { reloadFor } from "@/lib/reloadCause";

export const CHUNK_RELOAD_GUARD_KEY = "chatterly:chunk-reload-attempted";
export const CHUNK_RELOAD_COUNT_KEY = "chatterly:chunk-reload-count";
export const CHUNK_RELOAD_MAX = 3;
export const CHUNK_RELOAD_COOLDOWN_MS = 60_000;
export const CHUNK_RELOAD_RESET_MS = 30 * 60_000;
export const STALE_CHUNK_MESSAGES = [
  "Loading chunk",
  "Loading CSS chunk",
  "Failed to load chunk",
  "Failed to fetch dynamically imported module",
  "error loading dynamically imported module",
] as const;

type Store = Pick<Storage, "getItem" | "setItem">;

export function isStaleChunkError(e: unknown): boolean {
  if (!e || typeof e !== "object") return false;
  const { name, message } = e as { name?: unknown; message?: unknown };
  if (name === "ChunkLoadError") return true;
  return typeof message === "string" && STALE_CHUNK_MESSAGES.some((m) => message.includes(m));
}

function tabStore(): Store | null {
  try { return window.sessionStorage; } catch { return null; }
}

export function reloadOnStaleChunk(err: unknown, deps: {
  flush: () => void; held?: () => boolean; store?: Store | null; now?: number; reload?: () => void;
}): boolean {
  if (!isStaleChunkError(err)) return false;
  const { flush, held, store = tabStore(), now = Date.now(), reload } = deps;
  if (held?.() || !store) return false;
  try {
    const last = store.getItem(CHUNK_RELOAD_GUARD_KEY);
    const lastMs = last ? Number(last) : 0;
    if (last && now - lastMs < CHUNK_RELOAD_COOLDOWN_MS) return false;
    const rawCount = Number(store.getItem(CHUNK_RELOAD_COUNT_KEY) || "0");
    const count = last && now - lastMs >= CHUNK_RELOAD_RESET_MS ? 0 : rawCount;
    if (count >= CHUNK_RELOAD_MAX) return false;
    store.setItem(CHUNK_RELOAD_GUARD_KEY, String(now));
    store.setItem(CHUNK_RELOAD_COUNT_KEY, String(count + 1));
  } catch {
    return false;
  }
  flush();
  reloadFor("chunk_error", reload);
  return true;
}
