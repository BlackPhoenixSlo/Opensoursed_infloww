"use client";


import {
  BIG_ROW_CHOICES,
  SMALL_ROW_CHOICES,
  SURFACE_VALUES,
  parseSurfaces,
  railVisibleOn,
  type RailSettings,
  type Surface,
} from "@/lib/moneyRailStorage";
import { cn } from "@/lib/utils";

export const SURFACE_LABELS: Record<Surface, string> = {
  inbox: "Inbox",
  popup: "Solo chat",
  group: "Group tab",
  other: "Other pages",
};
const SURFACE_CHOICES = SURFACE_VALUES.map((key) => ({ key, label: SURFACE_LABELS[key] }));

export function SettingsPanel({
  settings,
  accounts,
  onChange,
  maxHeight,
}: {
  settings: RailSettings;
  accounts: readonly { id: string; nickname?: string | null }[];
  onChange: (s: RailSettings) => void;
  maxHeight?: number;
}) {
  const picked = settings.accounts;
  const isOn = (id: string) => (picked ? picked.includes(id) : true);

  const toggleAccount = (id: string) => {
    const current = picked ?? accounts.map((a) => a.id);
    const next = current.includes(id)
      ? current.filter((x) => x !== id)
      : [...current, id];
    // Unticking the last model would blank the rail forever: read as back to all.
    if (next.length === 0 || next.length === accounts.length) {
      onChange({ ...settings, accounts: null });
      return;
    }
    onChange({ ...settings, accounts: next });
  };

  const surfaceOn = (s: Surface) => railVisibleOn(settings, s);
  const toggleSurface = (s: Surface) => {
    const current = settings.surfaces ?? SURFACE_CHOICES.map((c) => c.key);
    const next = current.includes(s)
      ? current.filter((x) => x !== s)
      : [...current, s];
    onChange({ ...settings, surfaces: parseSurfaces(next) });
  };

  return (
    <div
      style={maxHeight != null ? { maxHeight } : undefined}
      className="shrink-0 overflow-y-auto overscroll-contain px-3 py-3 border-b border-[var(--inf-rule,var(--color-border))] bg-[var(--inf-window,var(--color-bg))] text-[12px] space-y-3"
    >
      <div>
        <span className="block text-[11px] font-semibold uppercase tracking-[0.04em] text-fg-dim">
          Show on
        </span>
        <div className="flex items-center flex-wrap gap-1.5 mt-1.5">
          {SURFACE_CHOICES.map((s) => {
            const checked = surfaceOn(s.key);
            return (
              <label
                key={s.key}
                className={cn(
                  "inline-flex items-center gap-1.5 px-2 py-1 rounded-[7px] border text-[11px] font-medium cursor-pointer transition-colors select-none",
                  checked
                    ? "border-accent/60 bg-accent/12 text-fg"
                    : "border-[var(--inf-card-border,var(--color-border))] bg-[var(--inf-card,var(--color-bg-elev-1))] text-fg-dim hover:text-fg hover:border-[var(--inf-rule,var(--color-border))]",
                )}
              >
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={() => toggleSurface(s.key)}
                  className="accent-accent size-3"
                />
                <span>{s.label}</span>
              </label>
            );
          })}
        </div>
        <p className="text-[10.5px] text-muted mt-1.5 leading-snug">
          Unticking the surface you&apos;re on hides the rail here instantly —
          bring it back from the Notifications dropdown.
        </p>
      </div>

      <div className="rounded-[8px] border border-[var(--inf-card-border,var(--color-border))] bg-[var(--inf-card,var(--color-bg-elev-1))] divide-y divide-[var(--inf-rule,var(--color-border))]/50">
        <div className="flex items-center justify-between gap-2 px-2.5 py-1.5">
          <label htmlFor="rail-small" className="text-[11.5px] text-fg-dim">Rows when small</label>
          <select
            id="rail-small"
            value={settings.smallRows}
            onChange={(e) => onChange({ ...settings, smallRows: Number(e.target.value) })}
            className="h-7 rounded-[6px] border border-[var(--inf-rule,var(--color-border))] bg-[var(--inf-pane,var(--color-bg))] px-2 text-[11.5px] text-fg outline-none hover:border-accent focus:border-accent transition-colors"
          >
            {SMALL_ROW_CHOICES.map((n) => (
              <option key={n} value={n}>{n === 0 ? "0 (bar only)" : n}</option>
            ))}
          </select>
        </div>

        <div className="flex items-center justify-between gap-2 px-2.5 py-1.5">
          <label htmlFor="rail-big" className="text-[11.5px] text-fg-dim">Rows when big</label>
          <select
            id="rail-big"
            value={settings.bigRows}
            onChange={(e) => onChange({ ...settings, bigRows: Number(e.target.value) })}
            className="h-7 rounded-[6px] border border-[var(--inf-rule,var(--color-border))] bg-[var(--inf-pane,var(--color-bg))] px-2 text-[11.5px] text-fg outline-none hover:border-accent focus:border-accent transition-colors"
          >
            {BIG_ROW_CHOICES.map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
        </div>
      </div>

      <div>
        <div className="flex items-center justify-between gap-2 mb-1.5">
          <span className="text-[11px] font-semibold uppercase tracking-[0.04em] text-fg-dim">Models</span>
          <span className="rounded-full bg-[var(--inf-chip,var(--color-bg-elev-2))] px-1.5 py-0.5 text-[10px] font-medium text-fg-dim tabular-nums">
            {picked ? `${picked.length}/${accounts.length}` : `all ${accounts.length}`}
          </span>
        </div>
        <div className="max-h-[104px] overflow-y-auto rounded-[8px] border border-[var(--inf-card-border,var(--color-border))] bg-[var(--inf-card,var(--color-bg-elev-1))] p-1 space-y-0.5">
          {accounts.map((a) => {
            const on = isOn(a.id);
            return (
              <label
                key={a.id}
                className={cn(
                  "flex items-center gap-2 px-2 py-1 rounded-[5px] text-[11.5px] cursor-pointer transition-colors hover:bg-[var(--inf-chip-hover,var(--color-bg-elev-2))]",
                  on ? "text-fg" : "text-fg-dim",
                )}
              >
                <input
                  type="checkbox"
                  checked={on}
                  onChange={() => toggleAccount(a.id)}
                  className="accent-accent size-3 shrink-0"
                />
                <span className="truncate">{a.nickname || a.id}</span>
              </label>
            );
          })}
        </div>
        <p className="text-[10.5px] text-muted mt-1.5 leading-snug">
          Independent of the model you&apos;re scoped to — the rail watches all
          models unless you narrow it here.
        </p>
      </div>
    </div>
  );
}
