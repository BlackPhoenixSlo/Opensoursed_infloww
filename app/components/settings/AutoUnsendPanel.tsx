"use client";


import { useEffect, useMemo, useReducer } from "react";

import { IfButton, IfCard, IfHelp, IfSwitch } from "@/components/ui/infloww";
import { NumInput } from "@/components/ui/fields";
import { ExtraTag } from "@/components/ui/primitives";
import { useActiveAccounts } from "@/hooks/useAccounts";
import {
  useAutomationRules,
  useCreateRule,
  useUpdateRule,
} from "@/hooks/useAutomations";
import {
  autoUnsendReducer, initialAutoUnsendForm, saveBody, type ClassSetting,
} from "./autoUnsendForm";

export function AutoUnsendCard({ accountId }: {
  accountId: string | null;
}) {
  const accounts = useActiveAccounts();
  return (
    <IfCard title={<span className="flex items-center gap-2"><span>Auto-unsend (automation)</span><ExtraTag /></span>}>
      <IfHelp className="mb-4">
        Runs hourly per model: unsends broadcasts older than the chosen hours, by type; an unchecked type is kept.
      </IfHelp>
      <div className="space-y-3">
        {accounts.length === 0 && (
          <div className="text-[14px] text-fg-dim">No active models.</div>
        )}
        {accounts.map((a) => (
          <div key={a.id} hidden={a.id !== accountId}>
            <AutoUnsendPanel accountId={a.id} label={a.nickname || a.id} />
          </div>
        ))}
      </div>
    </IfCard>
  );
}

const AUTO_RULE_NAME = "Auto-unsend mass";
const AUTO_EVERY_SECONDS = 3600;

export function AutoUnsendPanel({ accountId, label }: { accountId: string; label: string }) {
  const rulesQ = useAutomationRules(accountId);
  const createM = useCreateRule(accountId);
  const updateM = useUpdateRule(accountId);
  const existing = useMemo(
    () =>
      (rulesQ.data ?? []).find(
        (r) => r.kind === "unsend_messages" && r.name === AUTO_RULE_NAME,
      ),
    [rulesQ.data],
  );

  const [form, dispatch] = useReducer(autoUnsendReducer, initialAutoUnsendForm);
  const { enabled } = form;

  useEffect(() => {
    if (!existing) return;
    dispatch({
      type: "hydrate", isEnabled: existing.is_enabled,
      policy: (existing.payload?.policy ?? {}) as Record<string, number>,
    });
  }, [existing]);

  const saving = createM.isPending || updateM.isPending;
  const err = createM.error || updateM.error;
  const body = saveBody(form, existing?.id ?? null);

  const save = () => {
    if (!rulesQ.isSuccess || !body) return;
    if (body.kind === "update") {
      updateM.mutate({
        id: body.id, every_seconds: AUTO_EVERY_SECONDS, is_enabled: body.is_enabled,
        ...(body.payload && { payload: body.payload }),
      });
    } else {
      createM.mutate({
        account_id: accountId,
        kind: "unsend_messages",
        name: AUTO_RULE_NAME,
        every_seconds: AUTO_EVERY_SECONDS,
        payload: body.payload,
        is_enabled: body.is_enabled,
      });
    }
  };

  if (rulesQ.isError) {
    return (
      <div className="rounded-md border border-border p-4 space-y-2 text-[14px]">
        <div className="font-medium">{label}</div>
        <p role="alert" className="text-xs text-err">
          Could not load auto-unsend settings: {rulesQ.error.message}
        </p>
      </div>
    );
  }

  return (
    <div className="rounded-md border border-border p-4 space-y-3 text-[14px]">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <IfSwitch label={<span className="font-medium">{label}</span>} checked={enabled}
            disabled={!rulesQ.isSuccess}
            onChange={(on) => dispatch({ type: "enabled", on })} />
          {existing?.is_enabled && (
            <span className="rounded-[4px] bg-accent/15 px-1.5 text-[12px] text-accent">Active</span>
          )}
        </div>
        <span className="text-[12px] text-fg-dim">Runs hourly</span>
      </div>
      {enabled && ([["text", "Free text-only"], ["img", "With image / video"], ["price", "PPV (priced)"]] as const).map(([cls, l]) => (
        <AutoClassRow key={cls} label={l} v={form[cls]}
          onOn={(on) => dispatch({ type: "classOn", cls, on })}
          onHours={(hours) => dispatch({ type: "hours", cls, hours })} />
      ))}
      <div className="flex items-center gap-3 pt-1 flex-wrap">
        <IfButton onClick={save} disabled={saving || !rulesQ.isSuccess || !body}>
          {saving ? "Saving…" : existing ? "Update" : "Save"}
        </IfButton>
        {!body && enabled && (
          <span className="text-[12px] text-fg-dim">Turn on at least one class to save.</span>
        )}
        {err && <span className="text-[12px] text-err">{err.message}</span>}
        {existing?.last_run && (
          <span className="text-[12px] text-fg-dim">
            Last run: {existing.last_run.status}
            {existing.next_due_at
              ? ` · next ${new Date(existing.next_due_at).toLocaleTimeString()}`
              : ""}
          </span>
        )}
      </div>
    </div>
  );
}

function AutoClassRow({
  label, v, onOn, onHours,
}: {
  label: string;
  v: ClassSetting;
  onOn: (on: boolean) => void;
  onHours: (hours: number) => void;
}) {
  return (
    <div className="flex items-center gap-2 flex-wrap md:flex-nowrap">
      <IfSwitch className="w-full md:w-52" label={label} checked={v.on} onChange={onOn} />
      <span className="text-fg-dim">after</span>
      <NumInput
        min={1}
        aria-label={`${label} hours`}
        className={v.on ? "w-20" : "w-20 opacity-50"}
        value={v.h}
        disabled={!v.on}
        onChange={onHours}
      />
      <span className="text-fg-dim">hours</span>
    </div>
  );
}
