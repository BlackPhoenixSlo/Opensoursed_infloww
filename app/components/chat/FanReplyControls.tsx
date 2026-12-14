"use client";

import { useState } from "react";
import { Bot } from "lucide-react";
import { IfButton, IfModal } from "@/components/ui/infloww";
import type { FanId } from "@/lib/fanId";
import {
  useFanReplyStatus, useSaveFanReplyControls, type FanReplyMode, type FanReplyStatus,
} from "@/hooks/useFanReplyControls";

const REASONS: Record<string, string> = {
  human_only: "Manual takeover",
  off_global: "Full AI is paused",
  off_rule: "Creator AI is off",
  off_mode: "Creator AI is off",
  not_selected: "Fan not selected",
  not_listed: "Fan list rules",
  list_unknown: "Fan list status unavailable",
  restricted: "Fan is restricted",
  outside_audience: "Outside the automation audience",
  top_spend: "Spend limit",
  spend_unknown: "Spend unavailable",
  awaiting_new_message: "Waiting for a new message",
};

const MODE_CHOICES = [
  { value: "ai" as const, label: "AI on" },
  { value: "human" as const, label: "Human only" },
  { value: "rules" as const, label: "Follow creator rules" },
];

export function fanReplyLabel(status: FanReplyStatus) {
  if (status.state === "unknown") return "AI status unknown";
  return status.state === "on" ? "AI on" : "AI off";
}

export function fanReplyReason(status: FanReplyStatus) {
  return status.reason ? REASONS[status.reason] ?? null : null;
}

export interface ReplyTarget {
  fanId: FanId;
  name: string;
  status: FanReplyStatus;
}

export function FanReplyEditor({ accountId, targets, canAi, onClose }: {
  accountId: string; targets: ReplyTarget[]; canAi: boolean; onClose: () => void;
}) {
  const [mode, setMode] = useState<FanReplyMode | null>(targets.length === 1 ? targets[0].status.mode : null);
  const save = useSaveFanReplyControls(accountId);
  const title = targets.length === 1 ? `AI replies for ${targets[0].name}` : `AI replies for ${targets.length} fans`;
  const changes = targets.filter((target) => target.status.mode !== mode);

  return (
    <IfModal title={title} onClose={() => { if (!save.isPending) onClose(); }} footer={
      <>
        <IfButton onClick={onClose} disabled={save.isPending}>Cancel</IfButton>
        <IfButton variant="primary" disabled={mode === null || changes.length === 0 || save.isPending || save.isError}
          onClick={() => {
            if (mode === null) return;
            save.mutate({ mode, fans: changes.map(({ fanId, status }) => ({
              fan_id: String(fanId), version: status.version,
            })) }, { onSuccess: onClose });
          }}>
          {save.isPending ? "Saving…" : changes.length && mode !== null
            ? `Apply to ${changes.length} ${changes.length === 1 ? "fan" : "fans"}` : "Apply"}
        </IfButton>
      </>
    }>
      <div className="space-y-3">
        <fieldset className="flex flex-wrap gap-2" disabled={save.isPending}>
          <legend className="sr-only">AI reply setting</legend>
          {MODE_CHOICES.map((choice) => (
            <label key={choice.value} className="flex items-center gap-1.5 rounded-md border border-border px-2.5 py-1.5 text-sm">
              <input type="radio" name="fan-reply-mode" checked={mode === choice.value} onChange={() => setMode(choice.value)}
                disabled={choice.value === "ai" && !canAi} />
              {choice.label}
            </label>
          ))}
        </fieldset>
        <p className="text-sm text-muted">
          {mode === "human" ? "Stops all automated messages and bot masses in these chats. Your team can still reply."
            : mode === "ai" ? "Lets Full AI answer after the fan writes a new message when the creator is Live. Automated messages and bot masses pause until then; exclusions and spend limits still apply."
              : "Uses the creator’s audience and spend rules after the fan writes a new message. Automated messages and bot masses pause until then."}
        </p>
        <ul aria-label="Fans in this change" className="max-h-60 divide-y divide-border overflow-auto rounded-md border border-border">
          {targets.map(({ fanId, name, status }) => (
            <li key={String(fanId)} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-0.5 px-3 py-2 text-sm">
              <span className="min-w-0 break-words">{name}</span>
              <span className="text-xs text-muted">{fanReplyLabel(status)}
                {fanReplyReason(status) ? ` · ${fanReplyReason(status)}` : ""}
                {mode === status.mode && " · Already set"}</span>
            </li>
          ))}
        </ul>
        {save.isError && <p role="alert" className="text-sm text-err">{save.error.message} Reopen to review the latest settings.</p>}
      </div>
    </IfModal>
  );
}

export function FanReplyHeaderControl({ accountId, fanId, name }: { accountId: string; fanId: FanId; name: string }) {
  const query = useFanReplyStatus(accountId, fanId);
  const status = query.data?.fans?.[String(fanId)];
  const [target, setTarget] = useState<ReplyTarget | null>(null);
  if (!status) return query.isError
    ? <span className="px-2 text-xs text-muted" title="Could not load AI status">AI ?</span>
    : null;
  const label = fanReplyLabel(status);
  const reason = fanReplyReason(status);
  return (
    <>
      <button type="button" className={`mx-1 inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-1 text-xs font-medium ${status.state === "on" ? "border-ok/30 text-ok" : "border-border text-fg-dim"}`}
        title={reason ? `${label} · ${reason}` : label}
        aria-label={reason ? `${label} · ${reason}` : label}
        disabled={!query.data?.can_edit || query.isError}
        onClick={() => setTarget({ fanId, name, status })}>
        <Bot aria-hidden className="size-3.5" />
        <span className="whitespace-nowrap">{status.state === "unknown" ? "AI ?" : label}</span>
      </button>
      {target && <FanReplyEditor accountId={accountId} targets={[target]} canAi={!!query.data?.can_ai}
        onClose={() => setTarget(null)} />}
    </>
  );
}
