"use client";

import { useQueries } from "@tanstack/react-query";
import { useReducer } from "react";

import { IfButton, IfCard, IfRangePicker, IfSegmented } from "@/components/ui/infloww";
import type { IfOption } from "@/components/ui/ifSelect";
import { TableSkeleton } from "@/components/ui/Skeleton";
import { fanvueQuery, refusalOf, useFanvueReads, type TopSpendersResp } from "@/lib/fanvueReads";
import { useManagerControl } from "@/lib/useManagerControl";

import { useFanvueCreator } from "./fanvueCreator";
import { localDay } from "./fanvueDays";
import { mergeFrames, rangeRefusal } from "./fanvueListView";
import { TopSpendersTable } from "./FanvueTopSpendersTable";
import { ReadFrame } from "./ReadFrame";
import { buildTopQuery, topInitial, topMore, topReducer, type TopSort } from "./topSpendersView";

const SORTS: IfOption<TopSort>[] = [
  { value: "total", label: "Total" },
  { value: "subscribes", label: "Subscriptions" },
  { value: "tips", label: "Tips" },
  { value: "messages", label: "Messages" },
];

export function FanvueTopSpenders() {
  const [state, dispatch] = useReducer(topReducer, localDay(), topInitial);
  const { view } = state;
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const query = buildTopQuery(state);
  const pages = useQueries({ queries: (query ?? []).map((p) => fanvueQuery(reads, accountId, "topSpenders", p)) });
  const frame = mergeFrames<TopSpendersResp>(pages);
  const refusal = refusalOf(frame.error);
  const baseRefusal = view.sort === "total" ? refusal : undefined;
  const period = useManagerControl("/insights/top-spenders#period", { refusal: baseRefusal });
  const sort = useManagerControl("/insights/top-spenders#sort", { refusal: baseRefusal });
  const table = useManagerControl("/insights/top-spenders#table", { refusal });
  const refused = rangeRefusal(view.range);
  const more = !!pages.at(-1)?.data?.hasMore && !frame.isFetching;
  const loaded = pages.reduce((n, p) => n + (p.data?.users.length ?? 0), 0);
  return (
    <div className="flex flex-col gap-4 p-4 lg:p-6">
      <div className="flex flex-wrap items-center gap-3">
        {period && (
          <span className="relative inline-flex max-lg:w-full">
            {period.greyed ? (
              <button type="button" className="h-8 rounded-md border border-border px-3 text-[14px] text-fg-dim opacity-60" {...period.props}>
                Period
              </button>
            ) : (
              <IfRangePicker from={view.range?.from} to={view.range?.to} className="max-lg:w-full" control="/insights/top-spenders#period"
                onChange={(r) => dispatch({ type: "setRange", range: r.from || r.to ? r : null })} />
            )}
            {period.note}
          </span>
        )}
        {sort && (
          <div className="relative max-w-full overflow-x-auto">
            <IfSegmented aria-label="Sort by" options={SORTS} value={view.sort} optionProps={sort.props}
              onChange={(v) => !sort.greyed && dispatch({ type: "setSort", sort: v })} />
            {sort.note}
          </div>
        )}
      </div>
      {refused ? (
        <p role="alert" className="text-[14px] text-fg-dim">{refused}</p>
      ) : table && (
        <section aria-label="Top spenders" className="relative flex flex-col gap-3" {...table.props}>
          <IfCard className="max-lg:px-4">
            <ReadFrame query={frame} isEmpty={(d) => d.every((p) => p.users.length === 0)} skeleton={<TableSkeleton rows={5} className="mt-4" />}
              empty="No spenders in this range." failed="Couldn't load top spenders.">
              {(d) => <TopSpendersTable users={d.flatMap((p) => p.users)} sort={view.sort} />}
            </ReadFrame>
          </IfCard>
          {more && (
            <IfButton className="self-center" onClick={() => dispatch(topMore(loaded))} {...table.props}>
              Load more
            </IfButton>
          )}
          {table.note}
        </section>
      )}
    </div>
  );
}
