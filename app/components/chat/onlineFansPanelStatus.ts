import { onlineDotFreshUntil, onlineRosterExpiresAt, type OnlineRoster } from "@/hooks/useOnlineSubscribers";

export function onlineFansPanelStatus(
  rosters: readonly Pick<OnlineRoster, "roster" | "isError" | "isFetching">[],
  rowCount: number,
  now: number,
) {
  const known = rosters.flatMap(({ roster }) => roster ? [roster] : []);
  const count = known.reduce((n, roster) => n + roster.ids.size, 0);
  const more = known.some((roster) => roster.hasMore || roster.partial);
  let oldest: number | undefined;
  let nextChangeAt: number | null = null;
  const schedule = (at: number) => {
    if (at > now && (nextChangeAt === null || at < nextChangeAt)) nextChangeAt = at;
  };
  for (const { writtenAt } of known) {
    oldest = Math.min(oldest ?? writtenAt, writtenAt);
    schedule(onlineDotFreshUntil(writtenAt));
    schedule(onlineRosterExpiresAt(writtenAt));
  }

  let updated = null;
  if (oldest !== undefined) {
    const minutes = Math.floor((now - oldest) / 60_000);
    updated = minutes < 1 ? "updated just now" : `updated ${minutes} min ago`;
    schedule(oldest + (minutes + 1) * 60_000);
  }
  const fetching = rosters.some((r) => r.isFetching || r.roster?.refreshing);

  let message = null;
  let loading = false;
  if (rowCount === 0) {
    loading = rosters.some((r) => !r.roster && !r.isError) || known.some((r) => r.partial || r.refreshing);
    if (!loading) {
      message = rosters.length === 0 || rosters.some((r) => r.isError)
        ? "Online status unavailable"
        : "No fans online now";
    }
  }

  return { fetching, loading, message, updated, nextChangeAt, countLabel: known.length ? `${count}${more ? "+" : ""}` : null };
}
