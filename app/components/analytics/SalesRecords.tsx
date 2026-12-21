"use client";


import { useReducer, useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Upload } from "lucide-react";

import CsvExportButton from "@/components/messages/CsvExportButton";
import DateRangePicker, { type RangePreset } from "@/components/stats/DateRangePicker";
import { EmptyState, IF_TABLE, IfButton, IfSelect, IfSwitch, type IfOption } from "@/components/ui/infloww";
import { useUser } from "@/contexts/UserContext";
import { useReportAccounts } from "@/hooks/useAccounts";
import { useLoadMoreSentinel } from "@/hooks/useLoadMoreSentinel";
import { useReportRange } from "@/hooks/useReportRange";
import { useRoster } from "@/hooks/useRoster";
import { useCreatorProfiles } from "@/lib/creatorProfiles";
import { reassignChoices, attributeTo, type ReassignEmployee } from "@/components/analytics/ReassignOptions";
import { useAttributeTip, useBatchAttribute } from "@/hooks/useStats";
import { MAX_BATCH, type AttributeTo, type BatchAttributeResp, type SaleRef } from "@/lib/batchAttribute";
import { batchSubmit, canRetry, INITIAL_PICK, pickedNow, pickReducer } from "@/components/analytics/salesBatchPick";
import { groupsInTreeOrder, useEmployeeGroups } from "@/lib/employeeGroups";
import { fmtPrice } from "@/lib/format";
import { cellMode } from "@/lib/cellFlag";
import { PartialCells } from "@/components/ui/PartialCells";
import { type CellCursor, type CellPage, pagedAcrossCells, SALES_RECORDS } from "@/lib/cellReads";
import { type CellPartial, failedCellsOfPages } from "@/lib/cellStats";
import type { FanId } from "@/lib/fanId";
import { relay } from "@/lib/relay";
import { useCellListReset } from "@/hooks/useCellListReset";
import { cn } from "@/lib/utils";
import { INITIAL_SALE_EDIT, saleEditReducer, saleError, saleWrite } from "@/components/analytics/saleEdit";
import { reassignText, type ReassignRound } from "@/lib/clockReassign";
import { TableSkeleton } from "@/components/ui/Skeleton";
import { InfoTip } from "@/components/ui/InfoTip";
import { buildFilters, INITIAL_FILTERS, pickedAccountId, salesFiltersReducer, visibleAccounts } from "@/components/analytics/salesRecordsFilters";

const ROUTE = "/admin/stats/sales-records";

export const SALES_TYPES: { kind: string; label: string }[] = [
  { kind: "ppv", label: "PPV" },
  { kind: "ppv_message", label: "PPV message" },
  { kind: "ppv_post", label: "PPV post" },
  { kind: "ppv_stream", label: "PPV stream" },
  { kind: "tip", label: "Tip" },
  { kind: "tip_post", label: "Tip on post" },
  { kind: "tip_stream", label: "Tip on stream" },
  { kind: "custom", label: "Custom" },
  { kind: "subscription", label: "Subscription" },
  { kind: "rebill", label: "Rebill" },
  { kind: "referral", label: "Referral" },
];

const RULE_LABELS: Record<string, string> = {
  manual: "Manual",
  message: "Message sender",
  converters: "Last message sender",
  shift: "Shift schedule",
  unassigned: "Unassigned",
};

const REFUNDED = "bg-[#fb609f] text-white [html[data-theme=light]_&]:bg-[#ff5c9e]";
const STATUS: Record<string, { label: string; className: string }> = {
  cleared: { label: "Complete", className: "bg-ok text-white" },
  pending: { label: "Pending", className: "bg-[#af9423] text-white [html[data-theme=light]_&]:bg-[#b8991a]" },
  chargedback: {
    label: "Reverse",
    className: "bg-white/[.09] text-white/[.62] [html[data-theme=light]_&]:bg-black/[.09] [html[data-theme=light]_&]:text-black/[.62]",
  },
  refunded: { label: "Refunded", className: REFUNDED },
  refund_pending: { label: "Refunded", className: REFUNDED },
};

const COLUMNS = [
  "Date & time", "Employee", "Creator", "Fan", "Earnings", "Gross revenue", "Net revenue", "Type", "Rule",
  "Assigned by", "Status",
];
const EARNINGS_TIP = "Earnings shown are based on the organization’s sales settings";

export interface SalesRecord {
  tx_id: number;
  occurred_at: string;
  employee_id: number | null;
  employee_name: string | null;
  account_id: string;
  fan_id: FanId | null;
  fan_label: string | null;
  earnings_cents: number;
  gross_cents: number;
  net_cents: number | null;
  kind: string;
  rule: string;
  assigned_by: string;
  status: string;
  attributed_employee_id?: number | null;
}

interface SalesRecordsPage extends CellPartial, Partial<Pick<CellPage<unknown>, "next" | "reset">> {
  rows: SalesRecord[];
  next_before_id?: number | null;
}

const DATE_PRESETS = ["day", "7d", "30d"] as const;
const DATE_LABELS = { "7d": "Week", "30d": "Month" };
const DEFAULT_PRESET: RangePreset = "30d";

const assignedOptions = (employeePicked: boolean): IfOption[] => [
  { value: "", label: "Assigned and unassigned sales" },
  { value: "assigned", label: "Assigned sales only" },
  { value: "unassigned", label: "Unassigned sales only", disabled: employeePicked },
];

interface Filters {
  from: string | null;
  to: string | null;
  accountIds: string[];
  employeeId: string;
  kind: string;
  assigned: string;
}

const GROUP = "group:";

function filterQuery(f: Filters): URLSearchParams {
  const qs = new URLSearchParams();
  if (f.from) qs.set("from", f.from);
  if (f.to) qs.set("to", f.to);
  for (const id of f.accountIds) qs.append("account_id", id);
  if (f.employeeId.startsWith(GROUP)) qs.set("group_id", f.employeeId.slice(GROUP.length));
  else if (f.employeeId) qs.append("employee_id", f.employeeId);
  if (f.kind) qs.append("kind", f.kind);
  if (f.assigned) qs.set("assigned", f.assigned);
  return qs;
}

function fmtWhen(iso: string, timeZone: string | null): string {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
    timeZone: timeZone ?? undefined, year: "numeric", month: "short", day: "numeric",
    hour: "numeric", minute: "2-digit", hour12: true,
  }).formatToParts(new Date(iso)).map((x) => [x.type, x.value]));
  return `${p.month} ${p.day}, ${p.year} ${p.hour}:${p.minute}${(p.dayPeriod ?? "").toLowerCase()}`;
}

const CELL = cn(IF_TABLE.td, "whitespace-nowrap py-2 h-12");
const HEAD = cn(IF_TABLE.th, IF_TABLE.thDivider);
const PIN_CHECK = "w-12 min-w-12 md:sticky md:left-0";
const PIN_DATE = "w-[190px] min-w-[190px] md:sticky";
const PIN_EMP = "w-[160px] min-w-[160px] md:sticky md:shadow-[6px_0_6px_-4px_rgba(0,0,0,.35)] md:[html[data-theme=light]_&]:shadow-[6px_0_6px_-4px_#f5f6fa]";

const saleRef = (r: SalesRecord): SaleRef => ({ txId: r.tx_id, accountId: r.account_id, attributed: r.attributed_employee_id });
const sameSale = (a: SaleRef) => (b: SaleRef) => a.txId === b.txId && a.accountId === b.accountId;

function BatchReassign({ sales, employees, capped, retry, note, error, onSubmit, onSaved, onFailed, onClear }: {
  sales: SaleRef[]; employees: ReassignEmployee[]; capped: boolean; retry: ReassignRound | null; note: string | null; error: string | null;
  onSubmit: () => void; onSaved: (employeeId: AttributeTo, sales: SaleRef[], result: BatchAttributeResp) => void;
  onFailed: () => void; onClear: () => void;
}) {
  const [choice, setChoice] = useState("");
  const batch = useBatchAttribute();
  const submit = batchSubmit(retry, choice ? attributeTo(choice) : undefined, sales);
  const save = () => {
    if (!submit) return;
    onSubmit();
    batch.mutateAsync(submit).then(
      (result) => { setChoice(""); onSaved(submit.employeeId, submit.sales, result); },
      onFailed,
    );
  };
  return (
    <div role="group" aria-label="Batch reassign" className="flex flex-wrap items-center gap-2 py-2 text-[14px]">
      <span className="font-medium text-fg">
        {`${sales.length} sales record${sales.length === 1 ? "" : "s"} selected`}
      </span>
      {!retry && (
        <IfSelect aria-label="Reassign selected to" value={choice} onChange={setChoice} searchable disabled={batch.isPending}
          options={reassignChoices(employees, true)} placeholder="Choose an employee" className="w-[200px]" />
      )}
      <IfButton variant="primary" onClick={save} disabled={!submit || batch.isPending}>
        {canRetry(retry) ? "Retry failed Creators" : "Reassign selected"}
      </IfButton>
      <IfButton onClick={onClear} disabled={batch.isPending}>Clear selection</IfButton>
      {capped && (
        <span className="text-fg-dim">{`At most ${MAX_BATCH} sales per batch: reassign these, then select the rest.`}</span>
      )}
      {note && !batch.isPending && <span role="status" className="text-fg-dim">{note}</span>}
      {error && !batch.isPending && <span role="alert" className="text-err">{error}</span>}
      {batch.isError && <span className="text-err">{batch.error.message}</span>}
    </div>
  );
}

function ReassignCell({ sale, employees }: { sale: SaleRef; employees: ReassignEmployee[] }) {
  const [edit, act] = useReducer(saleEditReducer, INITIAL_SALE_EDIT);
  const attribute = useAttributeTip();
  const error = saleError(edit);
  if (!edit.open) {
    return <IfButton onClick={() => act({ type: "open" })}>Reassign</IfButton>;
  }
  const save = () => {
    const write = saleWrite(edit, attributeTo(edit.choice), sale.attributed);
    attribute.mutate(
      { ...sale, ...write },
      { onSuccess: () => act({ type: "saved" }), onError: (e) => act({ type: "failed", error: e, accountId: sale.accountId, write }) },
    );
  };
  return (
    <div className="flex items-center gap-2">
      <IfSelect aria-label="Reassign to" value={edit.choice} onChange={(choice) => act({ type: "choose", choice })} searchable
        options={reassignChoices(employees, true)} placeholder="Choose an employee" className="w-[180px]" />
      <IfButton variant="primary" onClick={save} disabled={!edit.choice || attribute.isPending}>Save</IfButton>
      <IfButton onClick={() => act({ type: "cancel" })} disabled={attribute.isPending}>Cancel</IfButton>
      {error && !attribute.isPending && <span role="alert" className="text-[12px] text-err">{error}</span>}
    </div>
  );
}

// Pending (uncleared) sales count as earnings: shown as Status "Pending" and included in the CSV.
export default function SalesRecords() {
  const { user } = useUser();
  const { preset, from: fromDay, to: toDay, fromIso, toIso, reportTz, ready, handleRange } = useReportRange();
  const accounts = useReportAccounts();
  const profiles = useCreatorProfiles();
  const employees = useRoster({ includeChatterMirrors: true }).rows;
  const pickers = employees.map((e) => ({ id: e.id, label: e.display_name }));
  const groups = groupsInTreeOrder(useEmployeeGroups(!!user).data?.groups ?? []);

  const [state, dispatch] = useReducer(salesFiltersReducer, INITIAL_FILTERS);
  const set = (field: keyof typeof state) => (value: string) => dispatch({ type: "set", field, value });
  const { tag, employeeId, kind, assigned } = state;
  const shownAccounts = visibleAccounts(state, accounts, profiles.profiles);
  const filters = buildFilters(state, accounts, profiles.profiles);

  const qs = filters ? filterQuery({ from: fromIso, to: toIso, ...filters }) : new URLSearchParams();
  const [picked, pick] = useReducer(pickReducer, INITIAL_PICK);
  const { ids: selected, retry, busy } = pickedNow(picked, qs.toString());
  const select = (ids: SaleRef[]) => pick({ type: "select", query: qs.toString(), ids });
  const isPicked = (ref: SaleRef) => selected.some(sameSale(ref));
  const csvQuery = new URLSearchParams(qs);
  csvQuery.set("format", "csv");

  const reset = () => {
    dispatch({ type: "reset" });
    handleRange(null, null, DEFAULT_PRESET);
    select([]);
  };

  const salesKey = ["stats", "sales-records", filters ? qs.toString() : null];
  const pages = useInfiniteQuery<SalesRecordsPage>({
    queryKey: salesKey,
    initialPageParam: null,
    getNextPageParam: (last) => last.next ?? last.next_before_id ?? undefined,
    queryFn: ({ pageParam, signal }) => {
      if (cellMode() && filters?.accountIds.length !== 1) return pagedAcrossCells<SalesRecord>(ROUTE, SALES_RECORDS, qs, pageParam as CellCursor | null, signal);
      const page = new URLSearchParams(qs);
      if (pageParam != null) page.set("before_id", String(pageParam));
      return relay.get<SalesRecordsPage>(`${ROUTE}?${page.toString()}`, undefined, signal);
    },
    enabled: ready && !!filters,
  });
  const rows = !filters ? [] : (pages.data?.pages.flatMap((p) => p.rows) ?? []);
  const failedCells = failedCellsOfPages(pages.data?.pages);
  const restart = useCellListReset(salesKey, pages.data?.pages);
  const loadedIds = [...new Map(rows.map((r): [string, SaleRef] => [`${r.account_id}:${r.tx_id}`, saleRef(r)])).values()];
  const pickable = loadedIds.slice(0, MAX_BATCH);
  const allPicked = pickable.length > 0 && pickable.every(isPicked);
  const full = selected.length >= MAX_BATCH;

  const { hasNextPage, isFetchingNextPage, fetchNextPage } = pages;
  const sentinel = useLoadMoreSentinel(hasNextPage, isFetchingNextPage, fetchNextPage, pages.isError);

  const creatorName = (id: string) => accounts.find((a) => a.id === id)?.nickname || id;
  const typeLabel = (k: string) => SALES_TYPES.find((t) => t.kind === k)?.label ?? k;
  const more = hasNextPage && (
    <div ref={sentinel} className="py-4 text-center text-[14px] text-fg-dim">
      {isFetchingNextPage ? "Loading…" : null}
    </div>
  );

  let body;
  if (!filters) {
    body = <EmptyState className="py-12" />;
  } else if (pages.isError) {
    body = <EmptyState kind="error" text={pages.error.message} onRetry={() => pages.refetch()} className="py-12" />;
  } else if (pages.isPending) {
    body = <TableSkeleton rows={8} className="m-4" />;
  } else if (rows.length === 0) {
    body = <EmptyState className="py-12" />;
  } else {
    const dateLeft = user ? "md:left-12" : "md:left-0";
    const empLeft = user ? "md:left-[238px]" : "md:left-[190px]";
    const pinHead = (c: string) =>
      c === "Date & time" ? cn(PIN_DATE, dateLeft, "md:z-20")
      : c === "Employee" ? cn(PIN_EMP, empLeft, "md:z-20")
      : undefined;
    body = (
      <div className="max-h-[calc(100dvh-260px)] overflow-auto">
        <table className={IF_TABLE.table}>
          <thead className="sticky top-0 z-10">
            <tr>
              {user && (
                <th className={cn(HEAD, PIN_CHECK, "md:z-20")}>
                  <input type="checkbox" aria-label="Select all" checked={allPicked} className="accent-accent" disabled={busy}
                    onChange={() => select(allPicked ? [] : pickable)} />
                </th>
              )}
              {COLUMNS.map((c) => (
                <th key={c} className={cn(HEAD, pinHead(c))}>
                  {c === "Earnings" ? (
                    <span className="inline-flex items-center gap-1">
                      Earnings
                      <InfoTip text={EARNINGS_TIP} />
                    </span>
                  ) : c}
                </th>
              ))}
              {user && <th className={cn(HEAD, IF_TABLE.fixedRightHead, IF_TABLE.unpinPhone, "z-20")}>Action</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const status = STATUS[r.status];
              return (
                // A split sale is one row per credited Employee and Rule: the sale id alone repeats.
                <tr key={`${r.account_id}:${r.tx_id}:${r.employee_id}:${r.rule}`} className={IF_TABLE.row}>
                  {user && (
                    <td className={cn(CELL, PIN_CHECK, "md:z-[1] md:bg-bg")}>
                      <input type="checkbox" aria-label={`Select sale ${r.tx_id}`} className="accent-accent"
                        checked={isPicked(saleRef(r))}
                        disabled={busy || (full && !isPicked(saleRef(r)))}
                        onChange={() => select(isPicked(saleRef(r))
                          ? selected.filter((p) => !sameSale(p)(saleRef(r))) : [...selected, saleRef(r)])} />
                    </td>
                  )}
                  <td className={cn(CELL, "tabular-nums", PIN_DATE, dateLeft, "md:z-[1] md:bg-bg")}>{fmtWhen(r.occurred_at, reportTz)}</td>
                  <td className={cn(CELL, PIN_EMP, empLeft, "md:z-[1] md:bg-bg")}>
                    {r.employee_name
                      ?? (r.employee_id != null ? `Employee #${r.employee_id}` : r.rule === "manual" ? "No one" : "Unassigned")}
                  </td>
                  <td className={CELL}>{creatorName(r.account_id)}</td>
                  <td className={CELL}>{r.fan_label ?? (r.fan_id != null ? `Fan #${r.fan_id}` : "—")}</td>
                  <td className={cn(CELL, "tabular-nums")}>{fmtPrice(r.earnings_cents)}</td>
                  <td className={cn(CELL, "tabular-nums")}>{fmtPrice(r.gross_cents)}</td>
                  <td className={cn(CELL, "tabular-nums")}>{r.net_cents == null ? "—" : fmtPrice(r.net_cents)}</td>
                  <td className={CELL}>{typeLabel(r.kind)}</td>
                  <td className={CELL}>{RULE_LABELS[r.rule] ?? r.rule}</td>
                  <td className={CELL}>{r.assigned_by}</td>
                  <td className={CELL}>
                    <span className={cn("rounded-[24px] px-2 py-1 text-[14px]", status?.className ?? "text-fg")}>
                      {status?.label ?? r.status}
                    </span>
                  </td>
                  {user && (
                    <td className={cn(CELL, IF_TABLE.fixedRight, IF_TABLE.unpinPhone)}>
                      <ReassignCell sale={saleRef(r)} employees={pickers} />
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
        {more}
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="sticky top-[calc(var(--shell-top,0px)+var(--employee-tabs-h,0px))] z-20 bg-bg py-2 space-y-2">
        <div className="flex items-start justify-between gap-4 max-sm:flex-wrap">
          <div className="flex flex-wrap items-center gap-2">
            <IfSelect aria-label="Creator tag" value={tag} onChange={set("tag")} searchable className="w-[140px]"
              options={[
                { value: "", label: "All tags" },
                ...profiles.tags.map((t) => ({ value: t, label: t })),
              ]} />
            <IfSelect aria-label="Creator" value={pickedAccountId(state, shownAccounts)} onChange={set("accountId")} searchable className="w-[160px]"
              options={[
                { value: "", label: "All creators" },
                ...shownAccounts.map((a) => ({ value: a.id, label: a.nickname || a.id })),
              ]} />
            {user && (
              <IfSelect aria-label="Employees" value={employeeId} onChange={set("employeeId")} searchable
                disabled={assigned === "unassigned"} className="w-[210px]"
                options={[
                  { value: "", label: "All employees" },
                  ...employees.map((e) => ({ value: String(e.id), label: e.display_name })),
                  ...groups.map(({ group }) => ({ value: `${GROUP}${group.id}`, label: `Group: ${group.name}` })),
                ]} />
            )}
            <IfSelect aria-label="Assigned" value={assigned} onChange={set("assigned")} className="w-[272px]"
              options={assignedOptions(!!employeeId)} />
            <IfSwitch
              aria-label="Show unassigned sales"
              label="Show unassigned sales"
              checked={assigned !== "assigned"}
              onChange={(on) => dispatch({ type: "showUnassigned", on })}
              className="mx-1"
            />
            <IfSelect aria-label="Sales types" value={kind} onChange={set("kind")} className="w-[160px]"
              options={[
                { value: "", label: "All sales types" },
                ...SALES_TYPES.map((t) => ({ value: t.kind, label: t.label })),
              ]} />
            <DateRangePicker from={fromDay} to={toDay} preset={preset} onChange={handleRange} timeZone={reportTz}
              presets={DATE_PRESETS} labels={DATE_LABELS} />
            <button type="button" onClick={reset}
              className="ml-2 text-[14px] font-medium text-cta hover:opacity-80">
              Reset
            </button>
          </div>
          <CsvExportButton path={ROUTE} query={csvQuery.toString()} label="Export" icon={Upload} disabled={!filters}
            title="Download the filtered sales as CSV (up to 50,000 rows)" />
        </div>
        {user && selected.length > 0 && (
          <BatchReassign sales={selected} employees={pickers} retry={retry} {...reassignText(retry, creatorName)}
            onClear={() => select([])} onSubmit={() => pick({ type: "submit" })} onFailed={() => pick({ type: "failed" })}
            onSaved={(employeeId, sales, result) => pick({ type: "saved", query: qs.toString(), employeeId, sales, result })}
            capped={full && loadedIds.length > selected.length} />
        )}
      </div>

      <section aria-label="Sales records">
        <PartialCells cells={failedCells} className="px-4 py-2 text-xs" onRetry={restart} />
        {body}
        {rows.length === 0 && more}
        {!hasNextPage && rows.length > 0 && !pages.isError && (
          <p className="py-8 text-center text-[16px] text-white/[.38] [html[data-theme=light]_&]:text-black/[.38]">
            You have reached the end of the page
          </p>
        )}
      </section>
    </div>
  );
}
