"use client";


import { useMutation, useMutationState, useQuery, useQueryClient } from "@tanstack/react-query";

import { cellMode } from "@/lib/cellFlag";
import { loadCellMap } from "@/lib/cellMap";
import { cellFailure, creatorList, writeByCell, type FailedCell } from "@/lib/cellWrites";
import { relay, type RelayContext } from "@/lib/relay";
import { type FanId } from "@/lib/fanId";
import { clearDraft, readDraft, stashDraft } from "@/lib/pendingDraft";

const KEY = "nudge-config";
const SAVE_KEY = [KEY, "save"];
const BG_CTX: RelayContext = { priority: "background" };

export interface NudgeSlotEntry {
  text: string[];
  image?: number[];
}
export type NudgeSlots = Record<string, Record<string, NudgeSlotEntry>>;

export interface NudgeConfig {
  enabled?: boolean;
  nudge_line_text?: boolean;
  nudge_line_image?: boolean;
  repeat_mode?: "new" | "same";
  delay_minutes?: number;
  jitter_minutes?: number;
  gap_minutes?: number;
  min_hours_between_nudges?: number;
  max_per_tick?: number;
  max_online_scan?: number;
  online_recent_minutes?: number;
  welcome_grace_hours?: number;
  active_convo_hours?: number;
  max_no_reply?: number;
  require_welcomed?: boolean;
  min_lifetime_spend_cents?: number | null;
  max_lifetime_spend_cents?: number | null;
  recent_spend_days?: number;
  min_recent_spend_cents?: number | null;
  max_recent_spend_cents?: number | null;
  quiet_hours?: [number, number];
  slots?: NudgeSlots;
}

export interface NudgeConfigWrite {
  account_id: string;
  config: NudgeConfig;
}

interface NudgeConfigResponse extends NudgeConfigWrite {
  defaults: NudgeConfig;
}

export function effectiveConfig(
  data: { defaults?: NudgeConfig; config?: NudgeConfig } | undefined,
): NudgeConfig {
  return { ...(data?.defaults ?? {}), ...(data?.config ?? {}) };
}

export const nudgeDraftKey = (accountId: string) => `chatterly:nudge-draft:${accountId}`;

export function useNudgeConfig(accountId: string | null) {
  return useQuery<NudgeConfigResponse>({
    queryKey: [KEY, accountId],
    enabled: !!accountId,
    queryFn: () =>
      relay.get<NudgeConfigResponse>(
        `/admin/nudge-config?account_id=${encodeURIComponent(accountId!)}`,
        BG_CTX,
      ),
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  });
}

export function useSaveNudgeConfig() {
  const qc = useQueryClient();
  return useMutation<NudgeConfigWrite, Error, NudgeConfigWrite>({
    mutationKey: SAVE_KEY,
    mutationFn: (vars) => {
      stashDraft(nudgeDraftKey(vars.account_id), {
        draft: vars.config, base: effectiveConfig(qc.getQueryData<NudgeConfigResponse>([KEY, vars.account_id])),
        at: Date.now(),
      });
      return relay.put(`/admin/nudge-config`, vars, { cellAccountId: vars.account_id });
    },
    // Draft ack lives on the mutation, not mutate(): it must run after unmount; the stash drops only if still this PUT's.
    onSuccess: (echo, vars) => {
      const key = nudgeDraftKey(vars.account_id);
      const kept = clearDraft(key, vars.config) ? null : readDraft<NudgeConfig>(key);
      if (kept) {
        const d = qc.getQueryData<NudgeConfigResponse>([KEY, vars.account_id]);
        stashDraft(key, { ...kept, base: effectiveConfig({ defaults: d?.defaults, config: echo.config }) });
      }
      qc.setQueryData<NudgeConfigResponse>([KEY, vars.account_id], (old) =>
        old ? { ...old, config: echo.config } : old);
    },
    onSettled: async (_r, _e, vars) => {
      await qc.invalidateQueries({ queryKey: ["automation-rules", vars.account_id] });
      qc.invalidateQueries({ queryKey: [KEY, vars.account_id] });
    },
  });
}

export function useNudgeSavePending(accountId: string | null): boolean {
  const pending = useMutationState({
    filters: { mutationKey: SAVE_KEY, status: "pending" },
    select: (m) => (m.state.variables as NudgeConfigWrite).account_id,
  });
  return !!accountId && pending.includes(accountId);
}

export interface BulkApplyResult {
  applied: { account_id: string; rule: "created" | "updated" | "parked" | "unchanged" }[];
  count: number;
  enabled: boolean;
}

export interface NudgePreviewMessage {
  kind: "nudge" | string;
  text: string;
  media: number[];
}
export interface NudgePreviewResult {
  account_id: string;
  fan_id: FanId | null;
  slot: string;
  name: string;
  messages: NudgePreviewMessage[];
}

export function useNudgePreview() {
  return useMutation<
    NudgePreviewResult,
    Error,
    NudgeConfigWrite & { fan_id?: FanId | null; hour?: number | null; weekday?: string | null }
  >({
    mutationFn: (vars) => relay.post(`/admin/nudge-config/preview`, vars, { cellAccountId: vars.account_id }),
  });
}

export class NudgeBulkWriteError extends Error {
  readonly count: number;
  constructor(
    readonly applied: BulkApplyResult["applied"],
    readonly failed: FailedCell[],
    readonly enabled: boolean,
  ) {
    super(applied.length ? "Could not share to some models." : "Could not share to models.");
    this.count = applied.length;
  }
}

export function formatNudgeBulkError(err: NudgeBulkWriteError, nameOf: (id: string) => string | undefined): string {
  const problems = err.failed
    .map((f) => `${creatorList(f.accounts, nameOf, f.cell)}: ${cellFailure(f.error, f.cell)}`)
    .join("; ");
  return err.count ? `Shared to ${err.count} model${err.count === 1 ? "" : "s"}, failed for ${problems}` : `Failed: ${problems}`;
}

export async function bulkApplyAcrossCells(vars: { account_ids: string[]; config: NudgeConfig }): Promise<BulkApplyResult> {
  if (!cellMode()) return relay.put<BulkApplyResult>("/admin/nudge-config/bulk", vars);
  const map = await loadCellMap();
  const results = await writeByCell<BulkApplyResult>(map, vars.account_ids, (cell, account_ids) =>
    relay.put<BulkApplyResult>("/admin/nudge-config/bulk", { account_ids, config: vars.config }, { cellId: cell }),
  );
  const ok = results.flatMap((r) => (r.ok ? [r.value] : []));
  const applied = ok.flatMap((v) => v.applied);
  const failed = results.flatMap((r) => (r.ok ? [] : [r]));
  const enabled = ok[0]?.enabled ?? Boolean(vars.config.enabled);
  if (failed.length) throw new NudgeBulkWriteError(applied, failed, enabled);
  return { applied, count: applied.length, enabled };
}

export function useBulkApplyNudgeConfig() {
  const qc = useQueryClient();
  return useMutation<
    BulkApplyResult,
    Error,
    { account_ids: string[]; config: NudgeConfig }
  >({
    mutationFn: bulkApplyAcrossCells,
    onSettled: () => {
      qc.invalidateQueries({ queryKey: [KEY] });
      qc.invalidateQueries({ queryKey: ["automation-rules"] });
    },
  });
}
