import type { InlineAnswer, InlineData } from "@/lib/inlineBoot";
import { inlineKey, isBootedPath } from "@/lib/inlineBoot";
import {
  accountInlineUrl, ACCOUNTS_PATH, APPLIED_SETTINGS_PATH, CELL_MAP_PATH, CHATTER_ACCOUNTS_PATH, CHATTER_ME_PATH, ME_PATH,
  RECENT_SEED_LIMIT, recentChatsPath, ROSTER_COUNTS_PATH, splitAccountInline, threadHeadPath,
} from "@/lib/bootPaths";
import { bundlePath, type Screen } from "@/lib/screenKey";
import { bootScreen, type CookieRead } from "@/lib/screenEntry";

export const INLINE_TIMEOUT_MS = 2_500;
const PROBES = [ME_PATH, CHATTER_ME_PATH];
// Cells: only agency-scoped reads Control answers itself; Creator/fan-in keys carry actor+grant+placement gen. The map releases the Cell reads, and without oi_actor a Cell answers them with an empty 200.
const CELLS_EXTRAS = new Set([APPLIED_SETTINGS_PATH]);

export function inlinePaths(pathAndSearch: string | null, cookie: CookieRead): string[] {
  if (!pathAndSearch) return [];
  const { pathname } = new URL(pathAndSearch, "http://x");
  if (!isBootedPath(pathname)) return [];
  if (cookie("chatterly_session") && cookie("chatterly_chatter_session")) return [ME_PATH];
  const extra = extraPaths(pathname, bootScreen(pathAndSearch, cookie), cookie);
  if (!process.env.OI_CELL_MAP) return [...PROBES, ...extra].map(inlineKey);
  const map = cookie("oi_actor") ? [CELL_MAP_PATH] : [];
  return [...PROBES, ...map, ...extra.filter((p) => CELLS_EXTRAS.has(p))].map(inlineKey);
}

function accountPaths(cookie: CookieRead): string[] {
  if (cookie("chatterly_chatter_session") && !cookie("chatterly_session")) return [CHATTER_ACCOUNTS_PATH];
  return [ACCOUNTS_PATH];
}

function extraPaths(pathname: string, s: Screen | null, cookie: CookieRead): string[] {
  if (pathname === "/") return [APPLIED_SETTINGS_PATH, ...(s ? [bundlePath(s)] : [])];
  if (pathname === "/messages-pro") {
    return [...accountPaths(cookie), APPLIED_SETTINGS_PATH, ROSTER_COUNTS_PATH, ...(s ? [recentChatsPath(), bundlePath(s)] : [])];
  }
  if (s?.kind === "chat") {
    return [
      ...accountPaths(cookie), APPLIED_SETTINGS_PATH, recentChatsPath(RECENT_SEED_LIMIT, s.accountId), bundlePath(s),
      accountInlineUrl(threadHeadPath(s.fanId, true), s.accountId),
    ];
  }
  return [];
}

export function startInline(paths: string[], cookie: string | null, relayUrl: string): InlineData | null {
  if (!cookie || !paths.length) return null;
  const base = relayUrl.replace(/\/+$/, "");
  const only200 = (p: string) => !!process.env.OI_CELL_MAP && !PROBES.includes(p);
  const get = async (key: string): Promise<InlineAnswer> => {
    const { path: p, accountId } = splitAccountInline(key);
    try {
      // Per-request promises, never cached or shared: one browser's answers must not land in another's HTML.
      const r = await fetch(base + p, {
        headers: { cookie, accept: "application/json", ...(accountId ? { "x-account-id": accountId } : {}) },
        cache: "no-store",
        redirect: "manual",
        signal: AbortSignal.timeout(INLINE_TIMEOUT_MS),
      });
      if (r.status < 200 || r.status >= 500 || (r.status >= 300 && r.status < 400)) return null;
      if ((accountId || only200(p)) && r.status !== 200) return null;
      const etag = r.headers.get("etag");
      const body = await r.text();
      if (r.status === 200 && !body.trim()) return null;
      return etag ? { status: r.status, body, etag } : { status: r.status, body };
    } catch {
      return null;
    }
  };
  return Object.fromEntries(paths.map((p) => [p, get(p)]));
}
