export const ME_PATH = "/auth/me";
export const CHATTER_ME_PATH = "/chatter/me";
export const CHATTER_ACCOUNTS_PATH = "/chatter/me/accounts";
export const ACCOUNTS_PATH = "/admin/accounts";
export const APPLIED_SETTINGS_PATH = "/admin/settings/applied";
export const CELL_MAP_PATH = "/auth/cells";
export const ROSTER_COUNTS_PATH = "/admin/accounts/roster-counts";
export const RECENT_SEED_LIMIT = 25;

export function recentChatsPath(limit = RECENT_SEED_LIMIT, accountId: string | null = null): string {
  const qs = new URLSearchParams({ limit: String(limit) });
  if (accountId) qs.set("account_id", accountId);
  return `/admin/chats/recent?${qs}`;
}

export const THREAD_PAGE_SIZE = 30;
export function threadHeadPath(fanId: string | number, peek: boolean): string {
  return `/api/of/v2/chats/${fanId}/messages?limit=${THREAD_PAGE_SIZE}&order=desc${peek ? "&peek=1" : ""}`;
}

const INLINE_ACCOUNT = "inline_account";

export function accountInlineUrl(url: string, accountId: string): string {
  const u = new URL(url, "http://x");
  u.searchParams.delete("peek");
  u.searchParams.set(INLINE_ACCOUNT, accountId);
  return u.pathname + u.search;
}

export function splitAccountInline(key: string): { path: string; accountId: string | null } {
  const u = new URL(key, "http://x");
  const accountId = u.searchParams.get(INLINE_ACCOUNT);
  if (accountId == null) return { path: key, accountId };
  u.searchParams.delete(INLINE_ACCOUNT);
  u.searchParams.set("peek", "1");
  return { path: u.pathname + u.search, accountId };
}
