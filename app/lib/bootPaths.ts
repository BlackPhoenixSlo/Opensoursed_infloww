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
