"use client";

import { useState } from "react";

import { ifAlert, ifConfirm } from "@/components/ui/ifConfirm";
import { IfButton } from "@/components/ui/infloww";
import { describeCostUsd } from "@/components/vault/vaultManageActions";
import { describeAllBody, useDescribePlan } from "@/hooks/useVaultCache";
import { describeSweepText, useSweepStatus, useVaultSweep } from "@/hooks/useVaultSweep";

const n = (v: number) => v.toLocaleString("en-US");

export const describedOf = (plan: { total: number; undescribed: number } | undefined): number | null =>
  plan ? Math.max(0, plan.total - plan.undescribed) : null;

export function describeAsk(left: number): string {
  return `Describe ${n(left)} vault item${left === 1 ? "" : "s"} with AI so the chats can sell them?\n\n` +
    `Estimated ~$${describeCostUsd(left).toFixed(2)} of LLM spend against today's cap.`;
}

export function DescribeVaultButton({ accountId }: { accountId: string }) {
  const plan = useDescribePlan(accountId, "v2");
  const sweep = useVaultSweep({ kind: "describe-all", accountId, settleKeys: [["vault-describe-plan", accountId]] });
  const [refusal, setRefusal] = useState<string | null>(null);
  const left = plan.data?.undescribed ?? 0;

  const describe = async () => {
    if (sweep.busy || !plan.data || left === 0) return;
    if (plan.data.cap?.capped) {
      await ifAlert(plan.data.cap.blocked_reason);
      return;
    }
    if (!(await ifConfirm(describeAsk(left), { confirmLabel: "Describe" }))) return;
    setRefusal(await sweep.start(describeAllBody({ promptVersion: "v2" })));
  };

  if (sweep.running) {
    const { label, title } = describeSweepText(sweep.progress);
    return <span role="status" title={title} className="text-[12px] text-muted">Describing the vault {label}</span>;
  }
  if (plan.isError) return null;
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <IfButton onClick={() => void describe()} disabled={sweep.busy || !plan.data || left === 0}>
        {plan.data && left === 0 ? "Vault described" : "Describe vault"}
      </IfButton>
      {refusal && <span role="alert" className="text-[12px] text-err">{refusal}</span>}
    </span>
  );
}

export function NoneDescribedWarning({ accountId, text }: { accountId: string; text: string }) {
  const plan = useDescribePlan(accountId, "v2");
  const running = !!useSweepStatus("describe-all", accountId).data?.running;
  if (!running && (!plan.data || plan.data.total === 0 || describedOf(plan.data) !== 0)) return null;
  return (
    <div data-testid="none-described" className="flex flex-wrap items-center gap-2">
      <p className="text-[12px] text-warn">{text}</p>
      <DescribeVaultButton accountId={accountId} />
    </div>
  );
}
