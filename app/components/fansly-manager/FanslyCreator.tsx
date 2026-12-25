"use client";

import { useQuery } from "@tanstack/react-query";

import { useFanslyRevenue } from "@/components/fansly-manager/FanslyEarnings";
import { useGrantedPages } from "@/components/shell/useGrantedPages";
import { EmptyState, IfBody, IfCard } from "@/components/ui/infloww";
import { UncountedSales } from "@/components/ui/UncountedSales";
import { useOfSubscriberCounts } from "@/hooks/useStats";
import { fmtCents, fmtInt } from "@/lib/format";
import { deniedPage } from "@/lib/navData";
import { relay } from "@/lib/relay";
import { cn } from "@/lib/utils";

interface Subscriber {
  id: string;
  name?: string;
  username?: string;
  subscribedBy?: boolean;
  subscribedOnData?: { subscribeAt?: string | null } | null;
}

const NEWEST = 10;
const ROSTER_PAGE = "/of-manager/collections";
const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
const at = (s: Subscriber) => s.subscribedOnData?.subscribeAt ?? "";

export function FanslyCreator({ accountId }: { accountId: string }) {
  const counts = useOfSubscriberCounts(accountId);
  const canRoster = deniedPage(ROSTER_PAGE, useGrantedPages()) === null;
  const subs = useQuery({
    queryKey: ["fansly-manager", accountId, "subscribers"],
    queryFn: () => relay.get<{ list: Subscriber[]; hasMore?: boolean }>("/api/of/v2/subscribers?type=all&limit=50&offset=0", { accountId }),
    enabled: canRoster,
    staleTime: 30_000,
  });
  const revenue = useFanslyRevenue(accountId);
  const newest = (subs.data?.list ?? []).slice(0, NEWEST);

  return (
    <IfBody className="flex flex-col gap-4">
      <div className="grid gap-4 md:grid-cols-2">
        {counts.data && (
          <IfCard title="Subscribers" data-testid="fansly-creator-counts">
            <dl className="mt-3 grid grid-cols-3 gap-3">
              {([["Active", counts.data.active], ["Expired", counts.data.expired], ["All", counts.data.all]] as const).map(([label, n]) => (
                <div key={label}>
                  <dt className="text-[12px] text-muted">{label}</dt>
                  <dd className="text-[22px] font-semibold tabular-nums text-fg">{fmtInt(n)}</dd>
                </div>
              ))}
            </dl>
          </IfCard>
        )}
        <IfCard title="Purchases recorded by us, last 30 days">
          {revenue.q.isError ? (
            <EmptyState kind="error" text="Could not load earnings." onRetry={() => void revenue.q.refetch()} />
          ) : revenue.q.isPending ? (
            <p className="mt-3 text-[14px] text-muted">Loading…</p>
          ) : (
            <>
              <p className="mt-3 text-[28px] font-semibold tabular-nums text-fg" data-testid="fansly-creator-revenue">
                <UncountedSales entries={revenue.uncounted} cents={revenue.total}>{fmtCents(revenue.total)}</UncountedSales>
              </p>
              {!revenue.none && <p className="text-[12px] text-muted">{revenue.count} {revenue.count === 1 ? "purchase" : "purchases"}</p>}
            </>
          )}
        </IfCard>
      </div>
      {canRoster && (
        <IfCard title="Newest subscribers">
          {subs.isError ? (
            <EmptyState kind="error" text="Could not load subscribers." onRetry={() => void subs.refetch()} />
          ) : subs.isPending ? (
            <p className="mt-3 text-[14px] text-muted">Loading…</p>
          ) : newest.length === 0 ? (
            subs.data?.hasMore === false ? <EmptyState text="No subscribers yet" /> : <p className="mt-3 text-[14px] text-muted">—</p>
          ) : (
            <ul className="mt-2 divide-y divide-border" aria-label="Newest subscribers">
              {newest.map((s) => (
                <li key={s.id} className="flex min-w-0 items-center gap-3 py-2.5">
                  <span className="min-w-0 flex-1">
                    <span data-name className="block truncate text-[14px] font-medium text-fg">{s.name || s.username || "Fan"}</span>
                    {s.username && <span className="block truncate text-[12px] text-fg-dim">@{s.username}</span>}
                  </span>
                  {at(s) && <time dateTime={at(s)} className="shrink-0 text-[12px] text-fg-dim">{day(at(s))}</time>}
                  <span className={cn("shrink-0 text-[12px]", s.subscribedBy ? "text-fg" : "text-muted")}>{s.subscribedBy ? "Active" : "Expired"}</span>
                </li>
              ))}
            </ul>
          )}
        </IfCard>
      )}
    </IfBody>
  );
}
