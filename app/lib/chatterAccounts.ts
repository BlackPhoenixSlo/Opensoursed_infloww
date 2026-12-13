import type { ChatterFlatAccountDTO } from "@/contexts/ChatterContext";
import { CHATTER_ACCOUNTS_PATH } from "@/lib/bootPaths";
import type { SeedRow } from "@/lib/creatorFreshness";
import { dropInline, takeInline } from "@/lib/inlineBoot";

export const chatterAccountsQuery = {
  queryKey: ["chatter", "self", "accounts"] as const,
  queryFn: async (
    ctx?: { client?: { getQueryState: (k: readonly unknown[]) => { isInvalidated?: boolean } | undefined } },
  ): Promise<ChatterFlatAccountDTO[]> => {
    const isInvalidated = () => ctx?.client?.getQueryState(chatterAccountsQuery.queryKey)?.isInvalidated === true;
    if (isInvalidated()) dropInline(CHATTER_ACCOUNTS_PATH);
    const inline = isInvalidated() ? null : takeInline(CHATTER_ACCOUNTS_PATH);
    const fromInline = inline ? await inline : null;
    const r = (isInvalidated() ? null : fromInline) ?? (await fetch(CHATTER_ACCOUNTS_PATH, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    }));
    // Throw, not []: a failed read is no answer, and the cache keeps the last list (useAccessChangeNotices diffs refetches).
    if (!r.ok) throw new Error(`/chatter/me/accounts ${r.status}`);
    return (await r.json()) as ChatterFlatAccountDTO[];
  },
};

export function chatterSeedRows(rows: readonly ChatterFlatAccountDTO[]): SeedRow[] {
  return rows.filter((r) => r.role !== "watcher").map((r) => ({ id: r.account_id, freshness: r.freshness }));
}
