"use client";


import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { notFound } from "next/navigation";
import { useState } from "react";

import KeysCard from "@/components/setup/KeysCard";
import ManagedAgencyKeysCard from "@/components/setup/ManagedAgencyKeysCard";
import {
  FieldSelect, LoadError, Section, SettingsPanel, SettingsTable, Switch, TABLE_CELL, TABLE_ROW,
} from "@/components/settings/SettingsPanel";
import { BAD, BTN, DIM } from "@/components/settings/systemStyles";
import ErrorsSection from "@/components/settings/ErrorsSection";
import ThroughputSection from "@/components/settings/ThroughputSection";
import { useUser } from "@/contexts/UserContext";
import { useAccountPlatform } from "@/hooks/useCan";
import { MissingCells } from "@/components/ui/MissingCells";
import { perRelay } from "@/lib/cellMap";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import { relay, type AccountMeta } from "@/lib/relay";
import { mergeAutomations, mergeRuns, partsOf, type Answer, type Merged } from "@/lib/relayParts";
import { platformRow, type AccountPlatform } from "@/lib/platformTable";
import { platformRefusalText } from "@/lib/refusalDetail";
import { cn } from "@/lib/utils";

interface AutomationState {
  kind: string;
  label: string;
  source: "rule+config" | "config" | "rule";
  rule_ids: number[];
  rule_enabled: boolean | null;
  rules_enabled_count: number;
  duplicate_rules: boolean;
  config_column: string | null;
  config_enabled: boolean | null;
  config_flags: Record<string, boolean>;
  config_stored: boolean;
  effective: boolean;
  mismatch: boolean;
}
interface SystemAutomations {
  accounts: { account_id: string; nickname: string | null; automations: AutomationState[] }[];
  mismatch_count: number;
}
type SwitchValue = boolean | number;
interface RuntimeSwitch {
  env: string;
  label: string;
  effect: string;
  kind: "bool" | "number";
  default: SwitchValue;
  minimum: number | null;
  maximum: number | null;
  env_raw: string | null;
  env_value: SwitchValue | null;
  override: SwitchValue | null;
  override_at: string | null;
  override_by: string | null;
  source: "override" | "env" | "default";
  fallback: SwitchValue;
  overrides_env: boolean;
  effective: SwitchValue;
  active: boolean;
}
interface SystemRuns {
  runs: {
    id: number; account_id: string | null; kind: string; status: string;
    started_at: string | null; completed_at: string | null; stats_json: string | null; error_text: string | null;
  }[];
  jobs: {
    id: number; account_id: string; kind: string; status: string;
    run_at: string | null; attempts: number; rule_id: number | null; last_error: string | null;
  }[];
}

const STATUSES = [
  { value: "", label: "Any status" },
  { value: "ok", label: "ok" },
  { value: "error", label: "error" },
  { value: "skipped", label: "skipped" },
  { value: "running", label: "running" },
  { value: "pending", label: "pending (jobs)" },
] as const;
type Status = (typeof STATUSES)[number]["value"];

const ON = "text-[var(--if-accent)]";

export function runDetail(r: { status: string; stats_json: string | null; error_text: string | null }): string {
  if (r.error_text) return r.error_text;
  if (r.status !== "skipped" || !r.stats_json) return "";
  try {
    const reason = (JSON.parse(r.stats_json) as { reason?: unknown } | null)?.reason;
    return typeof reason === "string" ? reason : "";
  } catch {
    return "";
  }
}

function words(code: string): string {
  return code.replaceAll("_", " ").replaceAll(":", " ").trim();
}

export function runReasonText(code: string, platform?: AccountPlatform | null): string {
  if (!/^[a-z0-9_:]+$/.test(code)) return code;
  const site = platformRow(platform)?.label;
  const [head, ...rest] = code.split(":");
  const tail = rest.join(":");
  if (head === "partial" && tail) return `Stopped partway: ${runReasonText(tail, platform)}`;
  if (head === "native_automation") {
    const own = site ? `${site}'s own` : "the platform's own";
    return tail === "unknown" || !tail
      ? `Skipped: couldn't check whether ${own} automation is on`
      : `Skipped: ${own} "${words(tail)}" automation is on and already sends this`;
  }
  if (head === "platform_lacks" && tail) {
    const shown = platformRefusalText(code, platform);
    return shown === code ? `${words(tail)}: not on ${site ?? "this platform"}` : shown;
  }
  if (head === "not_built" && tail) return `${words(tail)}: not built yet`;
  const plain = words(code);
  return plain.charAt(0).toUpperCase() + plain.slice(1);
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function accountText(
  id: string | null, rows: readonly Pick<AccountMeta, "id" | "nickname" | "name">[] | undefined,
): string {
  if (!id) return "—";
  const a = rows?.find((r) => r.id === id);
  return a?.nickname || a?.name || (UUID.test(id) ? `Creator …${id.slice(-8)}` : id);
}

function AccountCell({ id }: { id: string | null }) {
  const { user } = useUser();
  const rows = useQuery({ ...ownerAccountsQuery(user?.user_id), enabled: !!user }).data?.accounts;
  return <td className={TABLE_CELL} title={id ?? undefined}>{accountText(id, rows)}</td>;
}

function RunReasonText({ code, accountId }: { code: string; accountId: string | null }) {
  const platform = useAccountPlatform(accountId);
  return <span data-oi-reason={code} title={code}>{runReasonText(code, platform)}</span>;
}

function when(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

const onOff = (v: boolean | null) => (v === null ? "none" : v ? "on" : "off");

function Cell({ a }: { a: AutomationState | undefined }) {
  if (!a) return <span className={DIM}>—</span>;
  const title = [
    a.rule_ids.length ? `rules ${a.rule_ids.join(", ")} (${a.rules_enabled_count} enabled)` : "no rule",
    a.config_column
      ? `${a.config_column}${a.config_stored ? "" : " (not saved, defaults)"}: ${Object.entries(a.config_flags)
          .map(([k, v]) => `${k}=${v}`)
          .join(", ")}`
      : "no config",
  ].join("\n");
  let text: string;
  let cls: string;
  if (a.mismatch) {
    text = `rule ${onOff(a.rule_enabled)} / cfg ${onOff(a.config_enabled)}`;
    cls = BAD;
  } else if (a.effective) {
    text = "on";
    cls = ON;
  } else {
    text = a.rule_ids.length || a.config_stored ? "off" : "—";
    cls = DIM;
  }
  return (
    <span title={title} className={cls}>
      {text}
      {a.duplicate_rules && <span className={cn(BAD, "ml-1")}>×{a.rule_ids.length}</span>}
    </span>
  );
}

const shown = (v: SwitchValue) => (typeof v === "boolean" ? (v ? "on" : "off") : String(v));

function sourceText(k: RuntimeSwitch): string {
  if (k.source === "override") return `override${k.override_by ? ` by ${k.override_by}` : ""}`;
  if (k.source === "env") return `env ${k.env_raw === "" ? '""' : k.env_raw}`;
  return "default";
}

function SwitchRow({ k, busy, save }: { k: RuntimeSwitch; busy: boolean; save: (v: SwitchValue | null) => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const num = draft ?? String(k.effective);
  const n = Number(num);
  const legal =
    num.trim() !== "" &&
    Number.isInteger(n) &&
    (k.minimum === null || n >= k.minimum) &&
    (k.maximum === null || n <= k.maximum);
  // Back on the env/default value: clear, since a stored override would outrank a later env change.
  const set = (v: SwitchValue) => save(v === k.fallback ? null : v);
  return (
    <tr className={TABLE_ROW} data-testid={`switch-${k.env}`}>
      <td className={TABLE_CELL}>
        <div className="text-[var(--if-fg)]">{k.label}</div>
        <div className={cn("font-mono text-[length:var(--if-fs-sm)]", DIM)}>{k.env}</div>
      </td>
      <td className={cn(TABLE_CELL, "whitespace-normal max-w-[26rem] text-[length:var(--if-fs-sm)]")}>{k.effect}</td>
      <td className={cn(TABLE_CELL, k.source === "override" ? ON : DIM)} data-testid="switch-source"
          title={k.override_at ? `set ${when(k.override_at)}` : undefined}>
        {sourceText(k)}
        {k.overrides_env && (
          <span className={cn(BAD, "ml-1")} title={`beats the env ${k.env}=${k.env_raw}; clear it to let the env apply`}>
            (beats env {k.env_raw})
          </span>
        )}
      </td>
      <td className={cn(TABLE_CELL, k.active ? BAD : DIM)} data-testid="switch-effective">
        {shown(k.effective)}
        {k.active && " (ACTIVE)"}
      </td>
      <td className={TABLE_CELL}>
        {k.kind === "bool" ? (
          <Switch checked={k.effective === true} label={k.env} onChange={busy ? undefined : (next) => set(next)} />
        ) : (
          <span className="inline-flex items-center gap-2">
            <input
              type="number"
              aria-label={k.env}
              min={k.minimum ?? undefined}
              max={k.maximum ?? undefined}
              value={num}
              onChange={(e) => setDraft(e.target.value)}
              className="w-20 h-8 px-2 rounded-[var(--if-input-radius)] border border-[var(--if-line)] bg-[var(--if-bg)] text-[length:var(--if-fs)] text-[var(--if-fg)] outline-none focus:border-[var(--if-accent)]"
            />
            <button
              type="button"
              className={BTN}
              disabled={busy || !legal || n === k.effective}
              onClick={() => {
                set(n);
                setDraft(null);
              }}
            >
              Set
            </button>
          </span>
        )}
      </td>
      <td className={TABLE_CELL}>
        <button
          type="button"
          className={BTN}
          disabled={busy || k.source !== "override"}
          onClick={() => {
            save(null);
            setDraft(null);
          }}
        >
          Clear override
        </button>
      </td>
    </tr>
  );
}

interface SystemSwitches {
  switches: RuntimeSwitch[];
  loaded: boolean;
}

type SwitchParts = Merged<Answer<SystemSwitches>[]>;

function RuntimeSwitchesSection() {
  const qc = useQueryClient();
  const [adminPassword, setAdminPassword] = useState("");
  const q = useQuery<SwitchParts>({
    queryKey: ["system-switches"],
    queryFn: async ({ signal }) => partsOf(await perRelay((cellId, s) => relay.get<SystemSwitches>("/admin/system/switches", { cellId }, s), { signal })),
    staleTime: 15_000,
    retry: false,
  });
  const m = useMutation({
    mutationFn: async ({ env, value }: { env: string; value: SwitchValue | null }) => {
      if (!adminPassword) throw new Error("Admin password required.");
      return relay.put<{ switch: RuntimeSwitch }>(`/admin/system/switches/${encodeURIComponent(env)}`, {
        value,
        admin_password: adminPassword,
      });
    },
    onSuccess: ({ switch: row }) =>
      qc.setQueryData<SwitchParts>(["system-switches"], (old) =>
        old ? {
          ...old,
          value: old.value.map((part) => part.control
            ? { ...part, value: { ...part.value, switches: part.value.switches.map((k) => (k.env === row.env ? row : k)) } }
            : part),
        } : old,
      ),
  });
  return (
    <Section title="Runtime switches">
      <p className={cn("mb-3 text-[length:var(--if-fs-sm)]", DIM)}>
        An override set here beats the env var and applies at once, no restart. Clear it to go back to env or the
        default.
      </p>
      <LoadError error={q.error} />
      <MissingCells cells={q.data?.missing ?? []} className="mb-3" />
      {q.data?.value.some((part) => !part.value.loaded) && (
        <p role="alert" className="mb-3 text-[length:var(--if-fs)] text-[var(--if-danger)]">
          The relay could not read its saved overrides: every switch runs on env / defaults until it does (it
          retries in the background). The Source column may be wrong until then.
        </p>
      )}
      <label className="mb-3 flex items-center gap-2 text-[length:var(--if-fs-sm)]">
        <span className={DIM}>Admin password (needed to change a switch)</span>
        <input
          type="password"
          autoComplete="off"
          aria-label="Admin password"
          value={adminPassword}
          onChange={(e) => setAdminPassword(e.target.value)}
          className="w-48 h-8 px-2 rounded-[var(--if-input-radius)] border border-[var(--if-line)] bg-[var(--if-bg)] text-[length:var(--if-fs)] text-[var(--if-fg)] outline-none focus:border-[var(--if-accent)]"
        />
      </label>
      {m.error && (
        <p role="alert" className="mb-3 text-[length:var(--if-fs)] text-[var(--if-danger)]">
          Save failed: {m.error.message}
        </p>
      )}
      {(q.data?.value ?? [{ cell: null, control: true, value: { switches: [], loaded: true } }]).map((part) => (
        <div key={part.cell ?? ""} data-testid={part.cell ? `switches-cell-${part.cell}` : undefined}>
          {part.cell && (
            <h4 className={cn("mt-4 mb-2 text-[length:var(--if-fs)]", DIM)}>
              Cell {part.cell}{part.control ? " (Control; changes save here and copy to every Cell)" : ""}
            </h4>
          )}
          <SettingsTable columns={["Switch", "Effect", "Source", "Effective", "Set", ""]} small aria-label="Runtime switches">
            {part.value.switches.map((k) => (
              <SwitchRow
                key={k.env}
                k={k}
                busy={!part.control || (m.isPending && m.variables?.env === k.env)}
                save={(value) => m.mutate({ env: k.env, value })}
              />
            ))}
          </SettingsTable>
        </div>
      ))}
    </Section>
  );
}

function AutomationsSection() {
  const q = useQuery({
    queryKey: ["system-automations"],
    queryFn: async ({ signal }) => mergeAutomations(
      await perRelay((cellId, s) => relay.get<SystemAutomations>("/admin/system/automations", { cellId }, s), { signal })),
    staleTime: 30_000,
    retry: false,
  });
  const accounts = q.data?.value.accounts ?? [];
  const tagged = accounts.some((a) => a.cell);
  const kinds: { kind: string; label: string }[] = [];
  for (const acct of accounts)
    for (const a of acct.automations) if (!kinds.some((k) => k.kind === a.kind)) kinds.push({ kind: a.kind, label: a.label });

  return (
    <>
      <Section title="Automations on / off">
        <div className="mb-3 flex items-center gap-3 text-[length:var(--if-fs-sm)]">
          <span className={q.data?.value.mismatch_count ? BAD : DIM}>
            {q.data ? `${q.data.value.mismatch_count} rule/config mismatch(es)` : q.isLoading ? "Loading…" : ""}
          </span>
          <span className={DIM}>Hover a cell for rule ids and config flags. ×N = duplicate rules.</span>
          <button type="button" className={cn(BTN, "ml-auto")} onClick={() => q.refetch()} disabled={q.isFetching}>
            Refresh
          </button>
        </div>
        <MissingCells cells={q.data?.missing ?? []} className="mb-3" />
        <SettingsTable columns={["Account", ...(tagged ? ["Cell"] : []), ...kinds.map((k) => k.label)]} small>
          {accounts.map((acct) => (
            <tr key={`${acct.cell ?? ""}:${acct.account_id}`} className={TABLE_ROW}>
              <td className={TABLE_CELL} title={acct.account_id}>
                {acct.nickname ?? acct.account_id}
              </td>
              {tagged && <td className={TABLE_CELL}>{acct.cell}</td>}
              {kinds.map((k) => (
                <td key={k.kind} className={TABLE_CELL}>
                  <Cell a={acct.automations.find((a) => a.kind === k.kind)} />
                </td>
              ))}
            </tr>
          ))}
        </SettingsTable>
      </Section>
    </>
  );
}

function RunsSection() {
  const [draft, setDraft] = useState("");
  const [kind, setKind] = useState("");
  const [status, setStatus] = useState<Status>("");
  const params = new URLSearchParams({ limit: "100" });
  if (kind.trim()) params.set("kind", kind.trim());
  if (status) params.set("status", status);
  const qs = params.toString();
  const q = useQuery({
    queryKey: ["system-runs", qs],
    queryFn: async ({ signal }) => mergeRuns(await perRelay((cellId, s) => relay.get<SystemRuns>(`/admin/system/runs?${qs}`, { cellId }, s), { signal })),
    staleTime: 15_000,
    retry: false,
  });
  const runs = q.data?.value.runs ?? [];
  const jobs = q.data?.value.jobs ?? [];
  const tagged = [...runs, ...jobs].some((r) => r.cell);
  const cellCol = tagged ? ["Cell"] : [];

  return (
    <Section title="Run log">
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <input
          aria-label="Kind"
          placeholder="Kind (e.g. autoreply)"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && setKind(draft)}
          className="w-56 h-8 px-3 rounded-[var(--if-input-radius)] border border-[var(--if-line)] bg-[var(--if-bg)] text-[length:var(--if-fs)] text-[var(--if-fg)] outline-none focus:border-[var(--if-accent)]"
        />
        <FieldSelect aria-label="Status" value={status} options={STATUSES} onChange={setStatus} className="w-44" />
        <button
          type="button"
          className={BTN}
          onClick={() => (draft === kind ? q.refetch() : setKind(draft))}
          disabled={q.isFetching}
        >
          Refresh
        </button>
      </div>
      <LoadError error={q.error} />
      <MissingCells cells={q.data?.missing ?? []} className="mb-3" />
      <SettingsTable columns={["Started", ...cellCol, "Account", "Kind", "Status", { label: "Error / reason", className: "max-md:hidden" }]} small>
        {runs.flatMap((r) => {
          const key = `${r.cell ?? ""}:${r.id}`;
          const detail = runDetail(r);
          const reason = detail ? <RunReasonText code={detail} accountId={r.account_id} /> : null;
          return [
            <tr key={key} className={cn(TABLE_ROW, detail && "max-md:border-b-0")}>
              <td className={TABLE_CELL}>{when(r.started_at)}</td>
              {tagged && <td className={TABLE_CELL}>{r.cell}</td>}
              <AccountCell id={r.account_id} />
              <td className={TABLE_CELL}>{r.kind}</td>
              <td className={cn(TABLE_CELL, r.status === "error" && BAD)}>{r.status}</td>
              <td data-testid="run-reason-cell" className={cn(TABLE_CELL, "whitespace-normal break-words max-md:hidden")}>{reason}</td>
            </tr>,
            detail ? (
              <tr key={`${key}:reason`} className={cn(TABLE_ROW, "md:hidden")}>
                <td colSpan={5 + cellCol.length} className="px-[var(--if-row-px)] pb-3">
                  <div data-testid="run-reason-stacked" className="sticky left-0 max-w-[calc(100vw-2rem)] whitespace-normal break-words">
                    {reason}
                  </div>
                </td>
              </tr>
            ) : null,
          ];
        })}
      </SettingsTable>
      {q.data && runs.length === 0 && <p className={cn("mt-2", DIM)}>No runs match.</p>}

      <h4 className="mt-6 mb-2 text-[length:var(--if-fs)] font-[var(--if-fw-title)] text-[var(--if-fg)]">
        Failed and pending jobs
      </h4>
      <SettingsTable columns={["Run at", ...cellCol, "Account", "Kind", "Status", "Attempts", "Last error"]} small>
        {jobs.map((j) => (
          <tr key={`${j.cell ?? ""}:${j.id}`} className={TABLE_ROW}>
            <td className={TABLE_CELL}>{when(j.run_at)}</td>
            {tagged && <td className={TABLE_CELL}>{j.cell}</td>}
            <AccountCell id={j.account_id} />
            <td className={TABLE_CELL}>{j.kind}</td>
            <td className={cn(TABLE_CELL, j.status !== "pending" && BAD)}>{j.status}</td>
            <td className={TABLE_CELL}>{j.attempts}</td>
            <td data-testid="job-error-cell" className={cn(TABLE_CELL, "whitespace-normal break-words")}>
              {j.last_error ?? ""}
            </td>
          </tr>
        ))}
      </SettingsTable>
      {q.data && jobs.length === 0 && <p className={cn("mt-2", DIM)}>No failed or pending jobs match.</p>}
    </Section>
  );
}

export default function SystemTab() {
  const { user, loading } = useUser();
  if (loading) return null;
  // 404, never a forbidden page: the tab's existence is not confirmed to non-masters; relay gates with require_master anyway.
  if (user?.is_admin !== true) notFound();
  return (
    <SettingsPanel title="System">
      <ThroughputSection />
      <ErrorsSection />
      <Section title="Server keys">
        <div className="space-y-6">
          <KeysCard />
          <ManagedAgencyKeysCard />
        </div>
      </Section>
      <RuntimeSwitchesSection />
      <AutomationsSection />
      <RunsSection />
    </SettingsPanel>
  );
}
