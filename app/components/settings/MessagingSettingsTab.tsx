"use client";


import { useEffect, useEffectEvent, useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { BellOff, Languages } from "lucide-react";

import { usePpvLevels } from "@/lib/appliedSettings";
import { acrossCellsPartial, partialCellsLabel } from "@/lib/cellStats";
import { compareFanIds, type FanId } from "@/lib/fanId";
import { useSettingsBlob } from "@/lib/settingsBlob";
import { fmtRelTime } from "@/lib/utils";
import { BlobNotes, Card, FieldInput, SettingsPanel, Switch } from "@/components/settings/SettingsPanel";

type AutoMuteRecent = {
  account_id: string;
  account_name: string;
  fan_id: FanId;
  fan_name: string;
  sent: number;
  state: string;
  changed_at: string | null;
};

type AutoMuteStatus = {
  enabled_on_host: boolean;
  all_enabled_on_host?: boolean;
  active_creators?: number;
  total_creators?: number;
  muted: number;
  unmuted: number;
  by_hand: number;
  failed: number;
  last_run_at: string | null;
  recent: AutoMuteRecent[];
};

const STATE_LABEL: Record<string, string> = {
  muted: "Muted",
  unmuted: "Unmuted",
  unmuted_bought: "Unmuted (bought)",
  by_hand: "Left to chatter",
  unmuted_by_hand: "Unmuted by chatter",
  chatter: "Muted by chatter",
  failed: "Failed",
  unmute_failed: "Unmute failed",
};

const ISO_UTC = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?Z$/;

function isoSortKey(iso: string | null | undefined): string {
  if (!iso) return "";
  const m = ISO_UTC.exec(iso);
  if (m) return `${m[1]}.${(m[2] ?? "").padEnd(6, "0").slice(0, 6)}Z`;
  const ms = Date.parse(iso);
  return Number.isNaN(ms) ? "" : `${new Date(ms).toISOString().slice(0, 23)}000Z`;
}

export function mergeAutoMuteStatus(parts: AutoMuteStatus[]): AutoMuteStatus {
  let lastRun: string | null = null;
  let lastKey = "";
  for (const p of parts) {
    const key = isoSortKey(p.last_run_at);
    if (p.last_run_at && key > lastKey) {
      lastKey = key;
      lastRun = p.last_run_at;
    }
  }
  const recent = parts.flatMap((p) => p.recent ?? [])
    .sort((a, b) => isoSortKey(b.changed_at).localeCompare(isoSortKey(a.changed_at))
      || b.account_id.localeCompare(a.account_id)
      || compareFanIds(b.fan_id, a.fan_id))
    .slice(0, 10);
  const hasCounts = parts.some((p) => p.total_creators != null);
  return {
    enabled_on_host: parts.some((p) => p.enabled_on_host),
    all_enabled_on_host: parts.length > 0 && parts.every((p) => p.enabled_on_host),
    ...(hasCounts ? {
      active_creators: parts.reduce((n, p) => n + (p.active_creators ?? 0), 0),
      total_creators: parts.reduce((n, p) => n + (p.total_creators ?? 0), 0),
    } : {}),
    muted: parts.reduce((n, p) => n + (p.muted ?? 0), 0),
    unmuted: parts.reduce((n, p) => n + (p.unmuted ?? 0), 0),
    by_hand: parts.reduce((n, p) => n + (p.by_hand ?? 0), 0),
    failed: parts.reduce((n, p) => n + (p.failed ?? 0), 0),
    last_run_at: lastRun,
    recent,
  };
}

function autoMuteSummary(loaded: boolean, enabled: boolean, status: AutoMuteStatus): { text: string; active: boolean } {
  if (!loaded) return { text: "Checking status…", active: false };
  if (!status.enabled_on_host) return { text: "Disabled on host", active: false };
  if (!enabled) return { text: "Paused", active: false };
  if (status.all_enabled_on_host === false) return { text: "Active (some cells disabled)", active: true };
  if (status.total_creators != null && status.active_creators != null) {
    if (status.active_creators === 0) return { text: "Inactive (0 eligible OF creators)", active: false };
    if (status.active_creators < status.total_creators) {
      return { text: `Active (${status.active_creators}/${status.total_creators} OF creators, every 6h)`, active: true };
    }
  }
  return { text: "Active (all OF creators, every 6h)", active: true };
}

type MessagingBlob = {
  ai_translation: boolean;
  auto_mute_never_buyers: boolean;
  auto_mute_min_ppvs: number;
  prompt?: string;
};
const DEFAULTS: MessagingBlob = { ai_translation: true, auto_mute_never_buyers: true, auto_mute_min_ppvs: 50 };
type Section = "translation" | "mute";

const AI_TRANSLATION = "Enable AI translation in Messages Pro for employees in your organization";
const AUTO_MUTE = "Auto-mute fans who never buy";
const MIN_PPVS = "Manual PPVs with no purchase or tip before auto-mute";
const HELP = "ml-8 text-[length:var(--if-fs-sm)] leading-5 text-[var(--if-fg-2)]";
const LINK = "text-[var(--if-accent)] hover:underline underline-offset-2";
const ALERT = "ml-8 mt-2 text-[length:var(--if-fs-sm)] text-[var(--if-danger)]";
const NUMBER = "w-20 px-2 [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none";

export default function MessagingSettingsTab() {
  const blob = useSettingsBlob<MessagingBlob>("messaging", DEFAULTS);
  const error = blob.save.error;
  const [errorAt, setErrorAt] = useState<Section>("translation");
  const editable = blob.loaded && !blob.save.saving;
  const minPpvs = blob.value.auto_mute_min_ppvs;
  const ppvLevels = usePpvLevels(null);
  const muteStatusQ = useQuery({
    queryKey: ["auto-mute-status"],
    queryFn: () => acrossCellsPartial<AutoMuteStatus>("/admin/auto-mute/status", mergeAutoMuteStatus, { priority: "background" }),
    enabled: ppvLevels,
    staleTime: 60_000,
    refetchInterval: 60_000,
  });
  const muteStatus = muteStatusQ.data;
  const muteSummary = muteStatus ? autoMuteSummary(blob.loaded, blob.value.auto_mute_never_buyers, muteStatus) : null;

  const save = (section: Section, patch: Partial<MessagingBlob>) => {
    setErrorAt(section);
    blob.set(patch);
    // undefined: JSON drops the retired `prompt` key, which the relay would refuse if a stored legacy value is over its limit.
    blob.commit({ ...patch, prompt: undefined });
  };
  const saveMin = (el: HTMLInputElement) => {
    const raw = el.value.trim();
    const n = Number(raw);
    if (raw === "" || Number.isNaN(n) || n === minPpvs) {
      el.value = String(minPpvs);
      return;
    }
    save("mute", { auto_mute_min_ppvs: n });
  };
  const dropChange = useEffectEvent(() => blob.reset());
  useEffect(() => {
    if (error) dropChange();
  }, [error]);

  const alert = (section: Section) =>
    error && errorAt === section && <p role="alert" className={ALERT}>{error}</p>;

  return (
    <SettingsPanel title="Messaging settings">
      <div className="mx-auto w-full sm:w-3/4 lg:w-[62.5%] xl:w-[56.25%]">
        <BlobNotes className="mb-4" note={blob.save.gateNote} q={blob.query} />
        <div className="flex flex-col gap-6">
        <Card
          title="AI translation"
          icon={<Languages size={20} aria-hidden />}
          control={
            <Switch
              checked={blob.value.ai_translation}
              label={AI_TRANSLATION}
              onChange={editable ? (on) => save("translation", { ai_translation: on }) : undefined}
            />
          }
        >
          <p className={HELP}>
            Lets employees translate chats in{" "}
            <Link href="/messages-pro" className={LINK}>Messages Pro</Link>. Auto-translate also needs the Creator&apos;s
            Translation on in <Link href="/creators" className={LINK}>Manage creators</Link>.
          </p>
          {alert("translation")}
        </Card>
        {ppvLevels && <Card
          title={AUTO_MUTE}
          icon={<BellOff size={20} aria-hidden />}
          control={
            <Switch
              checked={blob.value.auto_mute_never_buyers}
              label={AUTO_MUTE}
              onChange={editable ? (on) => save("mute", { auto_mute_never_buyers: on }) : undefined}
            />
          }
        >
          <p className={HELP}>
            Mutes the chat on OnlyFans once a fan got this many manual PPVs and never bought or tipped.
          </p>
          <label className={`${HELP} mt-2 flex flex-wrap items-center gap-2`}>
            <span>After</span>
            <FieldInput
              key={`${minPpvs}:${error ?? ""}`}
              type="number"
              inputMode="numeric"
              min={10}
              max={1000}
              step={1}
              aria-label={MIN_PPVS}
              data-testid="auto-mute-min-ppvs"
              defaultValue={minPpvs}
              disabled={!editable || !blob.value.auto_mute_never_buyers}
              onBlur={(e) => saveMin(e.currentTarget)}
              onKeyDown={(e) => {
                if (e.key === "Enter") e.currentTarget.blur();
              }}
              className={NUMBER}
            />
            <span>manual PPVs with no purchase or tip</span>
          </label>
          {muteStatusQ.isError && !muteStatus && (
            <p role="alert" className={ALERT}>Auto-mute status unavailable.</p>
          )}
          {muteStatus && muteSummary && (
            <div className={`${HELP} mt-3 space-y-2`} data-testid="auto-mute-status">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className={muteSummary.active ? "text-[var(--if-ok,var(--color-ok))]" : "text-[var(--if-fg-3)]"}>
                  {muteSummary.text}
                </span>
                <span>Muted: {muteStatus.muted}</span>
                <span>Unmuted: {muteStatus.unmuted}</span>
                {muteStatus.by_hand > 0 && <span>Left to chatter: {muteStatus.by_hand}</span>}
                {muteStatus.failed > 0 && <span className="text-[var(--if-danger)]">Failed: {muteStatus.failed}</span>}
                <span>Last run: {muteStatus.last_run_at ? fmtRelTime(muteStatus.last_run_at) : "No run yet"}</span>
              </div>
              {muteStatus.failedCells && muteStatus.failedCells.length > 0 && (
                <p role="alert" className="text-[var(--if-danger)]">{partialCellsLabel(muteStatus.failedCells)}</p>
              )}
              {muteStatusQ.isError && (
                <p role="alert" className="text-[var(--if-danger)]">Status may be stale — refresh failed.</p>
              )}
              {muteStatus.recent.length > 0 && (
                <ul className="space-y-1 border-t border-[var(--if-border)] pt-2">
                  {muteStatus.recent.map((r) => (
                    <li key={`${r.account_id}:${String(r.fan_id)}`} className="flex flex-wrap items-center gap-x-2">
                      <span className="font-medium text-[var(--if-fg-1)]">{r.account_name}</span>
                      <Link href={`/messages-pro/${encodeURIComponent(r.account_id)}/${encodeURIComponent(String(r.fan_id))}`} className={LINK}>
                        {r.fan_name}
                      </Link>
                      <span>· {r.sent} PPVs · {STATE_LABEL[r.state] ?? r.state}</span>
                      {r.changed_at && <span>· {fmtRelTime(r.changed_at)}</span>}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {alert("mute")}
        </Card>}
        </div>
      </div>
    </SettingsPanel>
  );
}
