import type { InlineAnswer, InlineData } from "@/lib/inlineBoot";
import { inlineKey, isBootedPath } from "@/lib/inlineBoot";
import { bundlePath } from "@/lib/screenKey";
import { bootScreen, type CookieRead } from "@/lib/screenEntry";

export const INLINE_TIMEOUT_MS = 2_500;

export function inlinePaths(pathAndSearch: string | null, cookie: CookieRead): string[] {
  if (!pathAndSearch) return [];
  const { pathname } = new URL(pathAndSearch, "http://x");
  if (!isBootedPath(pathname)) return [];
  if (process.env.OI_CELL_MAP) return ["/auth/me", "/chatter/me"].map(inlineKey);
  const s = bootScreen(pathAndSearch, cookie);
  if (pathname === "/") {
    return ["/auth/me", "/chatter/me", "/admin/settings/applied", ...(s ? [bundlePath(s)] : [])].map(inlineKey);
  }
  if (pathname === "/messages-pro") {
    return [
      "/auth/me",
      "/chatter/me",
      "/admin/accounts",
      "/admin/settings/applied",
      "/admin/accounts/roster-counts",
      ...(s ? ["/admin/chats/recent?limit=25", bundlePath(s)] : []),
    ].map(inlineKey);
  }
  if (s?.kind === "chat") {
    return ["/auth/me", "/chatter/me", "/admin/accounts", "/admin/settings/applied", bundlePath(s)].map(inlineKey);
  }
  return ["/auth/me", "/chatter/me"].map(inlineKey);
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
