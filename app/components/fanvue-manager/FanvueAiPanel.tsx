"use client";

import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { Badge, InsightsRow } from "@/components/chat/FanDrawerParts";
import { ProfileCard } from "@/components/chat/FanDrawerProfileCard";
import { useGrantedPages } from "@/components/shell/useGrantedPages";
import { IfButton } from "@/components/ui/infloww";
import { Skeleton } from "@/components/ui/Skeleton";
import { fanQueryOptions } from "@/hooks/useFan";
import { fanInsightsQueryOptions } from "@/hooks/useFanInsights";
import type { FanId } from "@/lib/fanId";
import type { ControlId } from "@/lib/fanvueControls";
import { fmtPrice } from "@/lib/format";
import { RelayError } from "@/lib/relay";
import { useManagerControl } from "@/lib/useManagerControl";
import { cn } from "@/lib/utils";

import { fanReadDenied } from "./chatRead";

const PROFILE: ControlId = "/messages?chat={chatUuid}#ai-profile";
const INSIGHTS: ControlId = "/messages?chat={chatUuid}#fan-insights";

export const FAN_AI_DENIED = "Your role can't use Fan AI for this creator.";
const forbidden = (q: UseQueryResult<unknown>) => q.error instanceof RelayError && q.error.status === 403;
const reasonOf = (e: unknown) => (e instanceof Error && e.message ? e.message : "unknown error");

function AiPart<D>({ id, q, failed, children }: {
  id: ControlId;
  q: UseQueryResult<D>;
  failed: string;
  children: (d: D) => ReactNode;
}) {
  const c = useManagerControl(id);
  if (!c) return null;
  return (
    <section className="relative" {...c.props}>
      {q.isPending || (q.isError && q.isFetching) ? (
        <div role="status" aria-label={`Loading ${failed}`} className="space-y-2">
          <Skeleton className="h-4 w-1/2" />
          <Skeleton className="h-4 w-3/4" />
        </div>
      ) : q.isError ? (
        <div role="alert" className="space-y-2 rounded-md border border-border p-3 text-[13px]">
          <p className="text-err">{`Couldn't load ${failed}: ${reasonOf(q.error)}`}</p>
          <IfButton data-oi-control={id} onClick={() => void q.refetch()}>Retry</IfButton>
        </div>
      ) : children(q.data)}
      {c.note}
    </section>
  );
}

export function FanvueAiPanel({ accountId, fanId, className }: { accountId: string; fanId: FanId; className?: string }) {
  const denied = fanReadDenied(useGrantedPages());
  const fan = useQuery({ ...fanQueryOptions(accountId, fanId), enabled: !denied, retry: false, refetchOnWindowFocus: false });
  const insights = useQuery({ ...fanInsightsQueryOptions(accountId, fanId), enabled: !denied, retry: false, refetchOnWindowFocus: false });
  const box = cn("flex w-[300px] shrink-0 flex-col gap-3 overflow-y-auto border-l border-border p-3", className);
  if (denied || forbidden(fan) || forbidden(insights)) {
    return (
      <aside aria-label="Fan AI" className={box}>
        <p role="status" className="text-[13px] text-fg-dim">{FAN_AI_DENIED}</p>
      </aside>
    );
  }
  return (
    <aside aria-label="Fan AI" className={box}>
      <AiPart id={PROFILE} q={fan} failed="the AI profile">{(f) => <ProfileCard fan={f} />}</AiPart>
      <AiPart id={INSIGHTS} q={insights} failed="fan insights">
        {(i) => (
          <dl aria-label="Fan insights">
            <InsightsRow term="Spending power" value={<Badge>{i.spending_power?.label ?? "—"}</Badge>} />
            <InsightsRow term="Chargeback risk" value={<Badge>{i.chargeback_risk?.label ?? "—"}</Badge>} />
            <InsightsRow term="Buy rate" value={i.ppv_recent?.buy_rate_pct != null ? `${i.ppv_recent.buy_rate_pct}%` : "—"} />
            <InsightsRow term="Highest price" value={fmtPrice(i.ppv_recent?.highest_cents)} />
            <InsightsRow term="Lowest price" value={fmtPrice(i.ppv_recent?.lowest_cents)} />
          </dl>
        )}
      </AiPart>
    </aside>
  );
}
