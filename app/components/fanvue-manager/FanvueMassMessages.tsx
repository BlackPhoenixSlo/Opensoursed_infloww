"use client";

import { useMutation, useQueries, useQueryClient } from "@tanstack/react-query";
import { useReducer } from "react";

import { ifConfirm } from "@/components/ui/ifConfirm";
import { IfButton, IfRangePicker, IfSegmented } from "@/components/ui/infloww";
import type { IfOption } from "@/components/ui/ifSelect";
import { Badge } from "@/components/ui/primitives";
import { fanvueQuery, refusalOf, toCents, useFanvueReads, type FanvueMassMessage, type MassQueueResp } from "@/lib/fanvueReads";
import { fmtPrice } from "@/lib/format";
import { useManagerControl } from "@/lib/useManagerControl";

import { ControlButton } from "./ControlButton";
import { useFanvueCreator } from "./fanvueCreator";
import { mergeFrames, rangeRefusal } from "./fanvueListView";
import { writeError } from "./listWritesForm";
import { buildMassQuery, MASS_STATE, massAt, massMore, massState, massStatus, selectMass, type MassFilter, type MassSort, type MassView } from "./massMessagesView";
import { unsendMass } from "./massWrites";
import { ReadFrame } from "./ReadFrame";

const FILTERS: IfOption<MassFilter>[] = [
  { value: "all", label: "All" },
  { value: "sent", label: "Sent" },
  { value: "scheduled", label: "Scheduled" },
];
const SORTS: IfOption<MassSort>[] = [
  { value: "newest", label: "Newest" },
  { value: "oldest", label: "Oldest" },
];
const STATUS = { sent: "Sent", scheduled: "Scheduled" } as const;

const whenLabel = (iso?: string) =>
  iso ? new Date(iso).toLocaleString("en-US", { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" }) : "No date";

export function FanvueMassMessages() {
  const [state, dispatch] = useReducer(massState, MASS_STATE);
  const { view } = state;
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const query = buildMassQuery(state);
  const pages = useQueries({ queries: (query ?? []).map((p) => fanvueQuery(reads, accountId, "massMessages", p)) });
  const frame = mergeFrames<MassQueueResp>(pages);
  const refusal = refusalOf(frame.error);
  const filter = useManagerControl("/mass-messages#filter", { refusal });
  const sort = useManagerControl("/mass-messages#sort", { refusal });
  const range = useManagerControl("/mass-messages#range", { refusal });
  const history = useManagerControl("/mass-messages#history", { refusal });
  const refused = rangeRefusal(view.range);
  const now = new Date();
  const last = pages.at(-1);
  const hasMore = !!last?.data?.hasMore;
  const more = hasMore && !frame.isFetching;
  const qc = useQueryClient();
  const unsend = useMutation({
    mutationFn: (id: string) => unsendMass(accountId, id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["fanvue-manager", accountId, "massMessages"] }),
  });
  const onUnsend = async (id: string) => {
    if (!(await ifConfirm("Unsend this mass message? Fans who got it won't see it anymore.", { danger: true, confirmLabel: "Unsend" }))) return;
    unsend.mutate(id);
  };
  const note = unsend.isError ? writeError(unsend.error) : unsend.isSuccess ? "Mass message unsent" : null;
  return (
    <div className="flex flex-col gap-4 p-4 lg:p-6">
      <div className="flex flex-wrap items-center gap-3">
        {filter && (
          <div className="relative">
            <IfSegmented aria-label="Status" options={FILTERS} value={view.filter} optionProps={filter.props}
              onChange={(f) => !filter.greyed && dispatch({ type: "setFilter", filter: f })} />
            {filter.note}
          </div>
        )}
        {range && (
          <span className="relative inline-flex max-lg:w-full">
            {range.greyed ? (
              <button type="button" className="h-8 rounded-md border border-border px-3 text-[14px] text-fg-dim opacity-60" {...range.props}>
                Date range
              </button>
            ) : (
              <IfRangePicker from={view.range?.from} to={view.range?.to} className="max-lg:w-full" control="/mass-messages#range"
                onChange={(r) => dispatch({ type: "setRange", range: r.from || r.to ? r : null })} />
            )}
            {range.note}
          </span>
        )}
        {sort && (
          <div className="relative">
            <IfSegmented aria-label="Sort" options={SORTS} value={view.sort} optionProps={sort.props}
              onChange={(v) => !sort.greyed && dispatch({ type: "setSort", sort: v })} />
            {sort.note}
          </div>
        )}
        <ControlButton id="/mass-messages#send" variant="primary" className="lg:ml-auto">New mass message</ControlButton>
      </div>
      {note && <p role="status" className="text-[14px] text-fg-dim">{note}</p>}
      {refused ? (
        <p role="alert" className="text-[14px] text-fg-dim">{refused}</p>
      ) : history && (
        <section aria-label="Mass messages" className="relative flex flex-col gap-3" {...history.props}>
          <ReadFrame query={frame} isEmpty={(d) => d.every((p) => p.list.length === 0)} empty="No mass messages yet." failed="Couldn't load mass messages.">
            {(d) => <MassList rows={d.flatMap((p) => p.list)} view={view} now={now} partial={hasMore}
              busy={unsend.isPending} onUnsend={(id) => void onUnsend(id)} />}
          </ReadFrame>
          {more && (
            <IfButton className="self-center" onClick={() => dispatch(massMore(state))} {...history.props}>
              Load more
            </IfButton>
          )}
          {history.note}
        </section>
      )}
    </div>
  );
}

type MassListProps = { rows: FanvueMassMessage[]; view: MassView; now: Date; partial: boolean; busy: boolean; onUnsend: (id: string) => void };

function MassList({ rows, view, now, partial, busy, onUnsend }: MassListProps) {
  const shown = selectMass(rows, view, now);
  const unsent = rows.filter((m) => m.isCanceled).length;
  const sent = rows.filter((m) => !m.isCanceled && massStatus(m, now) === "sent").length;
  return (
    <>
      <p className="text-[14px] text-fg-dim">
        {shown.length} shown · {sent} sent · {rows.length - sent - unsent} scheduled
        {unsent > 0 && ` · ${unsent} unsent`}
        {partial && ` · Filters apply to the ${rows.length} loaded. Load more for the rest.`}
      </p>
      {shown.length === 0 ? (
        <p className="text-[14px] text-fg-dim">No mass messages match these filters.</p>
      ) : (
        <ul className="flex flex-col gap-3">
          {shown.map((m) => {
            const st = massStatus(m, now);
            return (
              <li key={m.id} className="flex flex-col gap-2 rounded-[12px] bg-bg-elev-1 p-4 lg:flex-row lg:items-center lg:justify-between">
                <div className="flex min-w-0 flex-col gap-1">
                  <div className="flex flex-wrap items-center gap-2 text-[14px]">
                    {m.isCanceled ? <Badge color="muted">Unsent</Badge> : <Badge color={st === "sent" ? "ok" : "warn"}>{STATUS[st]}</Badge>}
                    <span className="text-fg-dim">{whenLabel(massAt(m))}</span>
                  </div>
                  <p className="break-words text-[14px] text-fg">{m.text || "No text"}</p>
                  <p className="text-[12px] text-fg-dim">
                    {m.mediaCount ?? 0} media · {m.userLists?.length ?? 0} {(m.userLists?.length ?? 0) === 1 ? "list" : "lists"}
                    {m.price ? ` · ${fmtPrice(toCents(m.price))}` : " · Free"}
                    {m.sentCount != null && ` · Sent to ${m.sentCount}`}
                  </p>
                </div>
                {m.canUnsend === true && (
                  <ControlButton id="/mass-messages#unsend" className="shrink-0" disabled={busy} onClick={() => onUnsend(String(m.id))}>Unsend</ControlButton>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </>
  );
}
