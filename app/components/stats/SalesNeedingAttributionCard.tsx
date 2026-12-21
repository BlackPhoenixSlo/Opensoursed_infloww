"use client";


import { useMemo, useReducer, useState } from "react";

import { PartialCells } from "@/components/ui/PartialCells";
import { Button, Card } from "@/components/ui/primitives";
import { useEmployee } from "@/contexts/EmployeeContext";
import { useUser } from "@/contexts/UserContext";
import { useAccounts } from "@/hooks/useAccounts";
import { useCreatorNames } from "@/hooks/useCreatorNames";
import { cn } from "@/lib/utils";
import { INITIAL_SALE_EDIT, saleEditReducer, saleError, saleWrite } from "@/components/analytics/saleEdit";
import { OtherCurrencies } from "@/components/ui/OtherCurrencies";
import { fmtCents, fmtDateTime, money } from "@/lib/format";
import {
  useAttributeTip,
  useSalesNeedingAttribution,
  type SaleNeedingAttribution,
} from "@/hooks/useStats";

interface Props {
  from: string | null;
  to: string | null;
}

const usdTotal = (rows: SaleNeedingAttribution[]) =>
  rows.filter((r) => r.currency === "USD").reduce((s, r) => s + r.amount_cents, 0);
const subsOf = (rows: SaleNeedingAttribution[]) => rows.map((r) => ({ currency: r.currency, cents: r.amount_cents }));

function kindLabel(kind: string): string {
  if (kind.startsWith("ppv")) return "PPV";
  if (kind.startsWith("tip")) return "Tip";
  return kind;
}

export default function SalesNeedingAttributionCard({ from, to }: Props) {
  const { user } = useUser();
  // User sessions only: the attribute route 403s a chatter.
  if (!user) return null;
  return <OwnerSalesNeedingAttribution from={from} to={to} />;
}

function OwnerSalesNeedingAttribution({ from, to }: Props) {
  const [showAssigned, setShowAssigned] = useState(false);
  const q = useSalesNeedingAttribution({ from, to, includeAssigned: showAssigned });

  const accountsQ = useAccounts();
  // Fail closed until the viewer's scope is known.
  const visibleIds = useMemo(
    () => new Set((accountsQ.data?.accounts ?? []).map((a) => a.id)),
    [accountsQ.data],
  );
  const creatorNames = useCreatorNames();
  const rows = useMemo(
    () => (q.data?.rows ?? []).filter((r) => visibleIds.has(r.account_id)),
    [q.data, visibleIds],
  );
  const openRows = useMemo(
    () => rows.filter((r) => r.attributed_employee_id == null),
    [rows],
  );
  const assignedRows = useMemo(
    () => rows.filter((r) => r.attributed_employee_id != null),
    [rows],
  );
  const openTotal = usdTotal(openRows);
  const assignedTotal = usdTotal(assignedRows);

  return (
    <Card className="p-4 space-y-3">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-sm font-medium text-fg">
            Sales needing attribution
            {openRows.length > 0 && (
              <> · <span className="tabular-nums">{fmtCents(openTotal)}</span><OtherCurrencies inline subs={subsOf(openRows)} /></>
            )}
          </h2>
          <p className="text-xs text-fg-dim">
            Confirmed sales with no chatter credited — pick who closed it. Chips
            are the fans&apos; recent 1:1 chatters; use the dropdown for anyone
            else. Scoped to the page&apos;s date range.
          </p>
        </div>
        <div className="flex items-center gap-3 text-xs text-fg-dim">
          <span className="tabular-nums">
            {openRows.length} open
            {showAssigned && assignedRows.length > 0 && (
              <> · {assignedRows.length} assigned ({fmtCents(assignedTotal)}<OtherCurrencies inline subs={subsOf(assignedRows)} />)</>
            )}
          </span>
          <label className="flex items-center gap-1.5 cursor-pointer select-none">
            <input
              type="checkbox"
              className="accent-accent"
              checked={showAssigned}
              onChange={(e) => setShowAssigned(e.target.checked)}
            />
            Show assigned
          </label>
        </div>
      </header>
      <PartialCells cells={q.data?.failedCells} className="text-xs" />

      {(q.isLoading || accountsQ.isLoading) && (
        <div className="text-sm text-fg-dim">Loading…</div>
      )}
      {q.isError && (
        <div className="text-sm text-err">
          {(q.error as Error)?.message || "Failed to load sales needing attribution"}
        </div>
      )}

      {!q.isLoading && !accountsQ.isLoading && !q.isError && (
        <div
          className={cn(
            "transition-opacity",
            q.isFetching && q.isPlaceholderData && "opacity-60",
          )}
        >
          {openRows.length > 0 ? (
            <ul className="divide-y divide-border">
              {openRows.map((r) => <SaleRow key={`${r.account_id}:${r.id}`} row={r} creatorName={creatorNames.get(r.account_id) ?? r.account_id} />)}
            </ul>
          ) : (
            <div className="text-sm text-fg-dim py-1">
              No sales awaiting attribution in this window.
            </div>
          )}
          {showAssigned && assignedRows.length > 0 && (
            <div className="pt-3 border-t border-border space-y-2">
              <div className="text-[11px] uppercase tracking-wide text-fg-dim">
                Previously assigned
              </div>
              <ul className="divide-y divide-border">
                {assignedRows.map((r) => <SaleRow key={`${r.account_id}:${r.id}`} row={r} creatorName={creatorNames.get(r.account_id) ?? r.account_id} />)}
              </ul>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

function SaleRow({ row, creatorName }: { row: SaleNeedingAttribution; creatorName: string }) {
  const { roster } = useEmployee();
  const mut = useAttributeTip();
  const [edit, act] = useReducer(saleEditReducer, INITIAL_SALE_EDIT);
  const selected = edit.choice;
  const error = saleError(edit);

  const isAssigned = row.attributed_employee_id != null;
  const choices = roster.filter((e) => e.is_active);
  const currentName = isAssigned
    ? row.attributed_employee_name
      ?? roster.find((e) => e.id === row.attributed_employee_id)?.display_name
      ?? `Employee ${row.attributed_employee_id}`
    : null;

  const send = (employeeId: number | null) => {
    const write = saleWrite(edit, employeeId, row.attributed_employee_id);
    mut.mutate(
      { txId: row.id, accountId: row.account_id, ...write },
      { onSuccess: () => act({ type: "saved" }), onError: (e) => act({ type: "failed", error: e, accountId: row.account_id, write }) },
    );
  };
  const assignFromSelect = () => {
    if (selected === "") return;
    send(Number(selected));
  };
  const clear = () => send(null);

  const candidates = row.candidate_chatters ?? [];

  return (
    <li className="py-2.5 flex flex-col gap-2 md:flex-row md:flex-wrap md:items-center md:gap-x-3">
      <div className="flex items-center gap-2 md:contents">
        <span className="text-sm font-semibold tabular-nums text-fg w-auto md:w-20">
          {money(row.amount_cents, row.currency)}
        </span>
        <span className="text-[10px] uppercase tracking-wide text-fg-dim w-auto md:w-8">
          {kindLabel(row.kind)}
        </span>
        <span
          className="text-xs text-fg-dim w-auto md:w-28 truncate"
          title={row.occurred_at ?? ""}
        >
          {fmtDateTime(row.occurred_at)}
        </span>
      </div>
      <span
        className="text-xs text-fg-dim w-full md:w-auto md:flex-1 md:min-w-[8rem] truncate"
        title={row.description ?? ""}
      >
        {row.description || `fan ${row.fan_id ?? "?"} · ${creatorName}`}
      </span>

      {isAssigned ? (
        <>
          <span className="text-xs text-ok truncate max-w-[10rem]">→ {currentName}</span>
          <Button
            type="button" variant="ghost" size="sm"
            onClick={clear} disabled={mut.isPending}
            title="Clear the manual attribution (returns this sale to the list)"
          >
            {mut.isPending ? "…" : "Clear"}
          </Button>
        </>
      ) : (
        <div className="flex flex-wrap items-center gap-1.5">
          {candidates.map((c) => (
            <button
              key={c.employee_id}
              type="button"
              onClick={() => send(c.employee_id)}
              disabled={mut.isPending}
              title={c.last_at ? `last chatted ${fmtDateTime(c.last_at)}` : undefined}
              className="text-xs min-h-[40px] px-3 py-2 md:min-h-0 md:px-2 md:py-1 rounded-full border border-accent/40 bg-accent/10 text-accent hover:bg-accent/20 disabled:opacity-50"
            >
              {c.name || `Employee ${c.employee_id}`}
            </button>
          ))}
          <select
            className="text-xs min-h-[40px] px-3 py-2 md:min-h-0 md:px-2 md:py-1 bg-bg-elev-1 border border-border rounded text-fg"
            value={selected}
            onChange={(e) => act({ type: "choose", choice: e.target.value })}
            disabled={mut.isPending}
          >
            <option value="">{candidates.length ? "Other…" : "Assign to…"}</option>
            {choices.map((e) => (
              <option key={e.id} value={String(e.id)}>{e.display_name}</option>
            ))}
          </select>
          {selected !== "" && (
            <Button
              type="button" variant="secondary" size="sm"
              onClick={assignFromSelect} disabled={mut.isPending}
            >
              {mut.isPending ? "…" : "Assign"}
            </Button>
          )}
        </div>
      )}
      {error && !mut.isPending && <span role="alert" className="text-xs text-err">{error}</span>}
    </li>
  );
}
