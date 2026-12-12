import { registerStoredCache } from "@/lib/storageSync";

const SHARE_TOKEN_KEY = "chatterly:share_token";

let cached: { v: string | null } | null = null;
let cachedSearch: string | null = null;
let listenerBound = false;

registerStoredCache(() => {
  cached = null;
  cachedSearch = null;
});

function bindListener(): void {
  if (listenerBound || typeof window === "undefined") return;
  listenerBound = true;
  window.addEventListener("storage", (e) => {
    if (e.key === null || e.key === SHARE_TOKEN_KEY) {
      cached = null;
      cachedSearch = null;
    }
  });
}

export function resolveShareToken(): string | null {
  if (typeof window === "undefined") return null;
  bindListener();
  const search = window.location.search;
  if (cached && cachedSearch === search) return cached.v;
  const fromUrl = search.includes("t=") ? new URLSearchParams(search).get("t") : null;
  if (fromUrl) {
    if (cached?.v !== fromUrl) {
      try {
        window.localStorage.setItem(SHARE_TOKEN_KEY, fromUrl);
      } catch {
      }
    }
    cachedSearch = search;
    cached = { v: fromUrl };
    return fromUrl;
  }
  let tok: string | null = null;
  try {
    tok = window.localStorage.getItem(SHARE_TOKEN_KEY);
  } catch {
    tok = null;
  }
  cachedSearch = search;
  cached = { v: tok };
  return tok;
}
