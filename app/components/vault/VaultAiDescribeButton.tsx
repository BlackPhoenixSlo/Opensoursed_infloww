"use client";

import { useEffect, useRef, useState } from "react";

import { ifConfirm } from "@/components/ui/ifConfirm";
import { IfButton } from "@/components/ui/infloww";
import { cappedCount, describeNewText } from "@/components/vault/vaultManageActions";
import type { useDescribePlan } from "@/hooks/useVaultCache";
import type { VaultSweep } from "@/hooks/useVaultSweep";

const GROK = "grok-4.7-vision-openrouter";

export default function VaultAiDescribeButton({ creator, plan, sweep, allowed, promptVersion }: {
  creator: string;
  plan: ReturnType<typeof useDescribePlan>;
  sweep: VaultSweep;
  allowed: boolean;
  promptVersion: "v1" | "v2";
}) {
  const pending = useRef(false);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const [preparing, setPreparing] = useState(false);
  const [error, setError] = useState("");
  const data = plan.data;
  const unavailable = plan.isError || data?.scope !== "ai_media";
  const grok = data?.model === GROK;
  const reason = !allowed ? "Requires access to the whole vault."
    : sweep.busy ? "A description run is in progress."
    : sweep.status?.running !== false ? "Checking description run status."
    : plan.isLoading ? "Loading the AI media plan."
    : unavailable ? "AI media description plan unavailable."
    : (data.cap?.capped || data.cap?.key_missing) ? data.cap.blocked_reason || "Daily AI cap reached."
    : data.refresh_photos === 0 && data.refresh_videos === 0
      ? ((data.undescribed ?? 0) > 0
        ? "No AI media left to refresh (remaining undescribed items were previously refused)."
        : grok ? "All AI media has been described with Grok or its GLM fallback."
        : `All AI media has a description. ${data.refresh_note ?? ""}`.trim())
    : "";

  async function describe() {
    if (reason || pending.current) return;
    pending.current = true;
    setPreparing(true);
    setError("");
    try {
      const fresh = await plan.refetch();
      const counts = fresh.data;
      if (!mounted.current || fresh.isError || counts?.scope !== "ai_media" || counts.cap?.key_missing || counts.cap?.capped) return;
      const photos = counts.refresh_photos!;
      const videos = counts.refresh_videos!;
      if (photos + videos === 0) return;
      const withGrok = counts.model === GROK;
      const limit = counts.limit ?? 0;
      const all = `${photos} ${photos === 1 ? "photo" : "photos"} and ${videos} ${videos === 1 ? "video" : "videos"}`;
      const n = cappedCount(photos + videos, limit);
      const question = `Describe ${n < photos + videos ? `${n} of ${all}` : all} in AI media for ${creator}${withGrok ? " with Grok 4.7" : ""}?`;
      const message = describeNewText({ ...counts, undescribed: photos + videos }, limit, question
        + (withGrok
          ? "\n\nGrok goes first. If it cannot produce a usable caption, GLM-5.3 FlashX gets a turn. "
            + "Successful captions from this run and staff edits are kept when you resume."
          : `\n\n${counts.refresh_note ?? ""}`.trimEnd()),
        withGrok ? "measured on this vault's Grok 4.7 calls only" : undefined);
      if (!(await ifConfirm(message, { confirmLabel: "Describe" }))) return;
      if (!mounted.current) return;
      const refusal = await sweep.start({
        prompt_version: promptVersion,
        refresh_model: true,
        ...(limit > 0 ? { limit } : {}),
        ...(typeof counts.model === "string" ? { expected_model: counts.model } : {}),
        ...(Array.isArray(counts.media_ids) ? { quoted_ids: counts.media_ids } : {}),
      }, "ai_media");
      if (refusal) setError(refusal);
    } finally {
      pending.current = false;
      setPreparing(false);
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      <IfButton variant="primary" disabled={!!reason || preparing} onClick={describe} title={reason || undefined}>
        Describe all
      </IfButton>
      {(error || reason) && <span role="status" className="text-xs text-fg-dim">{error || reason}</span>}
    </div>
  );
}
