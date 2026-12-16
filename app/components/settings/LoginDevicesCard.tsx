"use client";

import { Monitor, Smartphone, Tablet } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { relay } from "@/lib/relay";
import { useNow } from "@/hooks/useNow";
import { useLoginDevices } from "@/lib/appliedSettings";
import { usePrincipalId } from "@/hooks/useEmployeeKey";
import { ANON_PRINCIPAL } from "@/lib/principalKey";
import { Card, IF_BTN } from "@/components/settings/SettingsPanel";

const TIP = "text-[length:var(--if-fs-sm)] leading-5 text-[var(--if-fg-2)]";
const TITLE = "Where you're logged in";
// last_seen_at is touched at most every 5 min, so 10 min still counts as active.
const ACTIVE_MS = 10 * 60_000;

export const LOGIN_DEVICES_KEY = ["auth", "sessions"];

export interface LoginDevice {
  sid: string;
  device: { kind: "desktop" | "phone" | "tablet" | "app"; os: string; browser: string };
  country: string | null;
  created_at: string | null;
  last_seen_at: string | null;
  current: boolean;
}

function seen(s: LoginDevice, now: number): string {
  if (s.current) return "Active now";
  const t = Date.parse(s.last_seen_at ?? "");
  if (!Number.isFinite(t)) return "";
  const ms = now - t;
  if (ms < ACTIVE_MS) return "Active now";
  const mins = Math.round(ms / 60_000);
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.round(mins / 60);
  return hrs < 24 ? `${hrs} h ago` : `${Math.round(hrs / 24)} d ago`;
}

export function deviceLine(s: LoginDevice, now: number): string {
  const { os, browser } = s.device;
  return [os === "Unknown" ? browser : `${browser} on ${os}`, s.country, seen(s, now)].filter(Boolean).join(" · ");
}

function DeviceIcon({ device }: { device: LoginDevice["device"] }) {
  const Icon = device.kind === "tablet" ? Tablet
    : device.kind === "phone" || (device.kind === "app" && /iPhone|Android/.test(device.os)) ? Smartphone
      : Monitor;
  return <Icon aria-hidden className="h-5 w-5 shrink-0 text-[var(--if-fg-2)]" />;
}

export function DeviceList({ sessions, onLogout, disabled }: {
  sessions: LoginDevice[];
  onLogout: (sid: string) => void;
  disabled?: boolean;
}) {
  const now = useNow(false);
  return (
    <ul aria-label={TITLE} className="flex flex-col divide-y divide-[var(--if-line)]">
      {sessions.map((s) => (
        <li key={s.sid} className="flex flex-wrap items-center gap-x-3 gap-y-2 py-3">
          <DeviceIcon device={s.device} />
          <span className="min-w-0 flex-1 break-words text-[length:var(--if-fs)] text-[var(--if-fg)]">{deviceLine(s, now)}</span>
          {s.current ? (
            <span className="rounded px-1.5 py-0.5 text-[length:var(--if-fs-sm)] bg-[var(--if-accent-bg)] text-[var(--if-accent)]">
              This device
            </span>
          ) : (
            <button type="button" className={IF_BTN} disabled={disabled} onClick={() => onLogout(s.sid)}>Log out</button>
          )}
        </li>
      ))}
    </ul>
  );
}

export function LoginDevicesCard() {
  return usePrincipalId() === ANON_PRINCIPAL ? null : <SignedInDevicesCard />;
}

export function useDevices(employeeId: number | null, key: readonly unknown[], enabled = true) {
  const path = employeeId === null ? "/auth/sessions" : `/admin/employees/${employeeId}/sessions`;
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: key,
    queryFn: () => relay.get<{ sessions: LoginDevice[] }>(path),
    enabled,
  });
  const m = useMutation<unknown, Error, string>({
    mutationKey: key,
    mutationFn: (sid) => relay.post(`${path}/${encodeURIComponent(sid)}/logout`, {}),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: key }); },
  });
  const error = q.error ?? m.error;
  const logout = (sid: string) => { if (!qc.isMutating({ mutationKey: key })) m.mutate(sid); };
  return { q, m, error, logout };
}

function SignedInDevicesCard() {
  const on = useLoginDevices();
  const { q, m, error, logout } = useDevices(null, LOGIN_DEVICES_KEY, on);
  if (!on) return null;
  return (
    <Card title={TITLE}>
      {q.data ? <DeviceList sessions={q.data.sessions} onLogout={logout} disabled={m.isPending} />
        : !error && <p className={TIP}>…</p>}
      {error && <p role="alert" className="mt-2 text-sm text-[var(--if-danger)]">{error.message}</p>}
    </Card>
  );
}
