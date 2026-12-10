import type { InlineAnswer, InlineData } from "@/lib/inlineBoot";
import { inlineKey, isBootedPath } from "@/lib/inlineBoot";
import {
  ACCOUNTS_PATH, APPLIED_SETTINGS_PATH, CHATTER_ME_PATH, ME_PATH, recentChatsPath, ROSTER_COUNTS_PATH,
} from "@/lib/bootPaths";
import { bundlePath, type Screen } from "@/lib/screenKey";
import { bootScreen, type CookieRead } from "@/lib/screenEntry";

export const INLINE_TIMEOUT_MS = 2_500;

export function inlinePaths(pathAndSearch: string | null, cookie: CookieRead): string[] {
  if (!pathAndSearch) return [];
  const { pathname } = new URL(pathAndSearch, "http://x");
  if (!isBootedPath(pathname)) return [];
  const extra = process.env.OI_CELL_MAP ? [] : extraPaths(pathname, bootScreen(pathAndSearch, cookie));
  return [ME_PATH, CHATTER_ME_PATH, ...extra].map(inlineKey);
}

function extraPaths(pathname: string, s: Screen | null): string[] {
  if (pathname === "/") return [APPLIED_SETTINGS_PATH, ...(s ? [bundlePath(s)] : [])];
  if (pathname === "/messages-pro") {
    return [ACCOUNTS_PATH, APPLIED_SETTINGS_PATH, ROSTER_COUNTS_PATH, ...(s ? [recentChatsPath(), bundlePath(s)] : [])];
  }
  if (s?.kind === "chat") return [ACCOUNTS_PATH, APPLIED_SETTINGS_PATH, bundlePath(s)];
  return [];
}

export function startInline(paths: string[], cookie: string | null, relayUrl: string): InlineData | null {
  if (!cookie || !paths.length) return null;
  const base = relayUrl.replace(/\/+$/, "");
  const get = async (p: string): Promise<InlineAnswer> => {
    try {
      // Per-request promises, never cached or shared: one browser's answers must not land in another's HTML.
      const r = await fetch(base + p, {
        headers: { cookie, accept: "application/json" },
        cache: "no-store",
        redirect: "manual",
        signal: AbortSignal.timeout(INLINE_TIMEOUT_MS),
      });
      if (r.status < 200 || r.status >= 500 || (r.status >= 300 && r.status < 400)) return null;
      return { status: r.status, body: await r.text() };
    } catch {
      return null;
    }
  };
  return Object.fromEntries(paths.map((p) => [p, get(p)]));
}
