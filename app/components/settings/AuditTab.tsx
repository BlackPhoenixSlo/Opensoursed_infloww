"use client";


import { useQuery } from "@tanstack/react-query";
import { useMemo, useReducer, useState } from "react";

import { MissingCells } from "@/components/ui/MissingCells";
import { cellMode } from "@/lib/cellFlag";
import { creatorAndControl, perRelay } from "@/lib/cellMap";
import { relay, type AccountMeta, type AuditAction, type Employee } from "@/lib/relay";
import { AUDIT_LIMIT_MAX, auditAcross, mergeAudit, type Merged, type Tagged } from "@/lib/relayParts";
import { useRoster } from "@/hooks/useRoster";
import { useActiveAccounts } from "@/hooks/useAccounts";
import { TableSkeleton } from "@/components/ui/Skeleton";
import { IfCreatorSelect, IfSelect } from "@/components/ui/infloww";
import { IF_DATE_FIELD, IfDateInput } from "@/components/ui/ifDateInput";
import { IF_BTN, SettingsPanel, SettingsTable, TABLE_CELL, TABLE_ROW } from "@/components/settings/SettingsPanel";
import {
  AUDIT_KINDS, AUDIT_PAGE, INITIAL_AUDIT_FILTERS, auditFiltersReducer, buildAuditQuery, isFiltered,
} from "@/components/settings/auditFilters";
import { cn } from "@/lib/utils";

interface AuditResp { actions: AuditAction[]; limit: number; offset: number }
type AuditParts = Merged<{ actions: Tagged<AuditAction>[]; limit: number; offset: number }>;

const ALL_EMPLOYEES = "";

export default function AuditTab() {
  const [f, dispatch] = useReducer(auditFiltersReducer, INITIAL_AUDIT_FILTERS);

  const { rows: roster } = useRoster({ includeChatterMirrors: true });
  const byId = useMemo(
    () => new Map<number, Employee>(roster.map((e) => [e.id, e])),
    [roster],
  );
  const accounts = useActiveAccounts();
  const accountById = useMemo(() => new Map(accounts.map((a) => [a.id, a])), [accounts]);

  const query = buildAuditQuery(f);
  const merged = cellMode();
  const auditQ = useQuery<AuditParts>({
    queryKey: ["audit", query],
    queryFn: async ({ signal }) => {
      if (!merged) {
        const one = await relay.get<AuditResp>(`/admin/audit?${query}`, { cellAccountId: f.accountId }, signal);
        return { value: { ...one, actions: one.actions.map((a) => ({ ...a, cell: null })) }, missing: [] };
      }
      const all = auditAcross(query, f.offset, AUDIT_PAGE);
      const read = (cellId: string | null, s?: AbortSignal) => relay.get<AuditResp>(`/admin/audit?${all}`, { cellId }, s);
      const parts = f.accountId ? await creatorAndControl(f.accountId, read, { signal }) : await perRelay(read, { signal });
      return mergeAudit<AuditAction>(parts, f.offset, AUDIT_PAGE);
    },
    staleTime: 5_000,
  });

  const rows = auditQ.data?.value.actions ?? [];
  const missing = auditQ.data?.missing ?? [];
  const capped = merged && f.offset + AUDIT_PAGE >= AUDIT_LIMIT_MAX && rows.length === AUDIT_PAGE;
  const canPaginate = (!merged || f.offset + AUDIT_PAGE < AUDIT_LIMIT_MAX)
    && (rows.length === AUDIT_PAGE || missing.length > 0);

  return (
    <SettingsPanel title="Audit log">
      <div className="mb-4 flex flex-wrap items-center gap-2 text-[length:var(--if-fs)] text-[var(--if-fg-2)]">
        <IfSelect
          aria-label="Employee"
          className="w-full sm:w-44"
          value={f.employeeId == null ? ALL_EMPLOYEES : String(f.employeeId)}
          options={[{ value: ALL_EMPLOYEES, label: "All employees" },
            ...roster.map((e) => ({ value: String(e.id), label: e.display_name }))]}
          onChange={(v) => dispatch({ type: "employee", id: v ? Number(v) : null })}
        />
        <IfSelect
          aria-label="Action type"
          className="w-full sm:w-44"
          value={f.kind}
          options={AUDIT_KINDS}
          onChange={(kind) => dispatch({ type: "kind", kind })}
        />
        <IfCreatorSelect
          className="w-full sm:w-48"
          accounts={accounts}
          value={f.accountId}
          onChange={(id) => dispatch({ type: "account", id })}
          onAll={() => dispatch({ type: "account", id: null })}
        />
        <span className="flex min-w-0 flex-wrap items-center gap-2">
          <IfDateInput type="date" aria-label="From" value={f.fromDay} className={IF_DATE_FIELD}
            onChange={(e) => dispatch({ type: "from", day: e.target.value })} />
          <span>to</span>
          <IfDateInput type="date" aria-label="To" value={f.toDay} className={IF_DATE_FIELD}
            onChange={(e) => dispatch({ type: "to", day: e.target.value })} />
        </span>
        <label className="flex items-center gap-2 cursor-pointer">
          <input type="checkbox" checked={f.system} className="accent-[var(--if-accent)]"
            onChange={(e) => dispatch({ type: "system", on: e.target.checked })} />
          Show system writes
        </label>
      </div>

      <MissingCells cells={missing} />
      {auditQ.isLoading && <TableSkeleton rows={8} />}
      {auditQ.error && (
        <div role="alert" className="text-err text-[length:var(--if-fs)]">{(auditQ.error as Error).message || "failed"}</div>
      )}
      {!auditQ.isLoading && !auditQ.error && !missing.length && rows.length === 0 && (
        <div className="py-8 text-center text-[length:var(--if-fs)] text-[var(--if-fg-3)]">
          No audit entries{isFiltered(f) ? " for this filter" : ""}.
        </div>
      )}

      {rows.length > 0 && (
        <SettingsTable columns={[
          { label: "When", className: "hidden sm:table-cell w-40" },
          { label: "Who", className: "hidden sm:table-cell w-36" },
          "Action",
          { label: "Account", className: "hidden sm:table-cell w-36" },
        ]}>
          {rows.map((a) => {
            const emp = a.employee_id != null ? byId.get(a.employee_id) : null;
            const acc = a.account_id ? accountById.get(a.account_id) : undefined;
            return <AuditRow key={`${a.cell ?? ""}:${a.id}`} a={a} emp={emp ?? null} account={acc} />;
          })}
        </SettingsTable>
      )}

      <div className="mt-3 flex items-center justify-between text-[length:var(--if-fs)] text-[var(--if-fg-3)]">
        <span>
          Showing {rows.length === 0 ? 0 : f.offset + 1}–{rows.length === 0 ? 0 : f.offset + rows.length}
          {capped && " · Audit display cap reached"}
        </span>
        <div className="flex items-center gap-2">
          <button type="button" className={IF_BTN} disabled={f.offset === 0}
            onClick={() => dispatch({ type: "page", dir: "newer" })}>Newer</button>
          <button type="button" className={IF_BTN} disabled={!canPaginate}
            onClick={() => dispatch({ type: "page", dir: "older" })}>Older</button>
        </div>
      </div>
    </SettingsPanel>
  );
}

function AuditRow({ a, emp, account }: { a: AuditAction; emp: Employee | null; account?: AccountMeta }) {
  const [open, setOpen] = useState(false);
  const hasPayload =
    a.payload != null &&
    !(typeof a.payload === "object" && a.payload && Object.keys(a.payload as object).length === 0);
  const who = emp ? (
    <span className="inline-flex items-center gap-1.5">
      <span className="w-2 h-2 rounded-full bg-[var(--if-fg-3)]" style={emp.color ? { background: emp.color } : undefined} />
      {emp.display_name}
    </span>
  ) : (
    <span className="italic text-[var(--if-fg-3)]">system</span>
  );
  const accountText = account ? account.nickname || account.name || account.id : a.account_id ?? "—";

  return (
    <>
      <tr
        className={cn(TABLE_ROW, hasPayload && "cursor-pointer hover:bg-[var(--if-accent-bg)]/40")}
        onClick={() => hasPayload && setOpen((v) => !v)}
      >
        <td className={cn(TABLE_CELL, "hidden sm:table-cell text-[var(--if-fg-2)]")}>{fmtDateTime(a.at)}</td>
        <td className={cn(TABLE_CELL, "hidden sm:table-cell")}>
          {who}
          {a.via && <span className="ml-1.5 text-[var(--if-fg-3)]">via {a.via}</span>}
        </td>
        <td className={cn(TABLE_CELL, "whitespace-normal py-2")}>
          {a.label && <span className="mr-2">{a.label}</span>}
          <code className={a.label ? "text-[10px] text-[var(--if-fg-3)]" : "text-xs"}>{a.action}</code>
          {hasPayload && (
            <span className="ml-2 text-[10px] text-[var(--if-fg-3)]">{open ? "▾" : "▸"}</span>
          )}
          <div className="sm:hidden mt-0.5 flex flex-wrap gap-x-2 text-xs text-[var(--if-fg-3)]">
            <span>{fmtDateTime(a.at)}</span>·{who}{a.account_id && <>·<span>{accountText}</span></>}
          </div>
        </td>
        <td className={cn(TABLE_CELL, "hidden sm:table-cell text-[var(--if-fg-2)] truncate max-w-36")}>{accountText}</td>
      </tr>
      {open && hasPayload && (
        <tr className={TABLE_ROW}>
          <td colSpan={4} className="px-3 pb-3 pt-0">
            <pre className="bg-[var(--if-bg)] border border-[var(--if-line)] rounded-md p-3 text-[10px] font-mono whitespace-pre-wrap break-all max-h-64 overflow-auto">
              {JSON.stringify(a.payload, null, 2)}
            </pre>
          </td>
        </tr>
      )}
    </>
  );
}

function fmtDateTime(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString([], {
    month: "short", day: "numeric",
    hour: "2-digit", minute: "2-digit",
  });
}
