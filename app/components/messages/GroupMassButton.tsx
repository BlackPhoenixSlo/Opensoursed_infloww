"use client";


import { useState } from "react";
import { Megaphone } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";

import { IfButton } from "@/components/ui/infloww";
import { cellMode } from "@/lib/cellFlag";
import { perCreatorCell } from "@/lib/cellMap";
import { missingCells } from "@/lib/cellRelays";
import { relay } from "@/lib/relay";
import { answered } from "@/lib/relayParts";
import { ifAlert } from "@/components/ui/ifConfirm";

interface DetectResult {
  runs_created: number;
  rows_tagged: number;
}

interface Props {
  accountId?: string | null;
  disabled?: boolean;
}

export default function GroupMassButton({ accountId, disabled }: Props) {
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);

  const onClick = async () => {
    if (busy) return;
    setBusy(true);
    try {
      let runs = 0;
      let tagged = 0;
      let missing: string[] = [];
      if (accountId) {
        const res = await relay.post<DetectResult>(`/admin/messages/detect-mass?account_id=${encodeURIComponent(accountId)}`);
        runs = res?.runs_created ?? 0;
        tagged = res?.rows_tagged ?? 0;
      } else if (cellMode()) {
        const parts = await perCreatorCell((cellId) => relay.post<DetectResult>("/admin/messages/detect-mass", undefined, { cellId }), { timeoutMs: null });
        for (const p of answered(parts)) {
          runs += p.value?.runs_created ?? 0;
          tagged += p.value?.rows_tagged ?? 0;
        }
        missing = missingCells(parts);
      } else {
        const res = await relay.post<DetectResult>("/admin/messages/detect-mass");
        runs = res?.runs_created ?? 0;
        tagged = res?.rows_tagged ?? 0;
      }
      await qc.invalidateQueries({ queryKey: ["paid-messages"] });
      if (typeof window !== "undefined") {
        const tail = missing.length > 0 ? ` (skipped unreachable Cells: ${missing.join(", ")})` : "";
        await ifAlert(
          runs > 0
            ? `Grouped ${runs} mass blast${runs === 1 ? "" : "s"} (${tagged} sends)${tail}.`
            : `No new mass blasts to group${tail}.`,
        );
      }
    } catch (e) {
      if (typeof window !== "undefined") {
        await ifAlert(`Couldn't group mass sends: ${(e as Error)?.message || "unknown error"}`);
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <IfButton
      icon={Megaphone}
      onClick={onClick}
      disabled={disabled || busy}
      title="Collapse OF-native mass blasts (stored as per-fan rows) into one MASS row each"
    >
      {busy ? "Grouping…" : "Group mass sends"}
    </IfButton>
  );
}
