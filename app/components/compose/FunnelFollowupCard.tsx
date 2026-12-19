"use client";

import { GitBranch, X } from "lucide-react";

import { IfCard, IfHelp } from "@/components/ui/infloww";
import { IF_FIELD, Listbox, type IfOption } from "@/components/ui/ifSelect";
import { ExtraTag } from "@/components/ui/primitives";
import type { FunnelSummary } from "@/hooks/useFunnels";
import { cn } from "@/lib/utils";

const stepLabel = (n: number) => `${n} ${n === 1 ? "step" : "steps"}`;

export function FunnelFollowupCard({
  funnels, loading = false, value, onChange, disabled, labelExtras = false,
}: {
  funnels: readonly FunnelSummary[];
  loading?: boolean;
  value: number | null;
  onChange: (next: number | null) => void;
  disabled?: boolean;
  labelExtras?: boolean;
}) {
  const selected = value == null ? null : funnels.find((f) => f.id === value) ?? null;

  const options: IfOption<string>[] = [
    {
      value: "",
      text: "None (just send the opener)",
      label: <span className="text-fg-dim">None (just send the opener)</span>,
    },
    ...funnels.map((f) => ({
      value: String(f.id),
      text: `${f.name} (${stepLabel(f.step_count)})`,
      label: (
        <span className="flex w-full min-w-0 items-center justify-between gap-3">
          <span className="truncate">{f.name}</span>
          <span className="shrink-0 rounded-full bg-bg-elev-2 px-2 py-0.5 text-[11px] font-normal text-fg-dim tabular-nums">
            {stepLabel(f.step_count)}
          </span>
        </span>
      ),
    })),
  ];

  return (
    <IfCard
      title={(
        <span className="flex items-center gap-2">
          <GitBranch aria-hidden className="h-4 w-4 text-accent" />
          <span>Funnel follow-up</span>
          {labelExtras && <ExtraTag />}
        </span>
      )}
      info="After this opener lands, the funnel automatically walks its reply / PPV steps per replying fan."
      disabled={disabled}
      extra={value != null ? (
        <div className="flex items-center gap-2">
          {selected && (
            <span className="rounded-full bg-accent/15 px-2.5 py-0.5 text-[12px] font-medium text-[var(--inf-accent-text,var(--color-accent))] tabular-nums">
              {stepLabel(selected.step_count)}
            </span>
          )}
          <button
            type="button"
            aria-label="Clear funnel"
            onClick={() => onChange(null)}
            className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[12px] text-fg-dim transition-colors hover:bg-bg-elev-2 hover:text-fg"
          >
            <X aria-hidden className="h-3.5 w-3.5" />
            <span>Clear</span>
          </button>
        </div>
      ) : (
        <span className="text-[12px] text-fg-dim">Optional</span>
      )}
    >
      <div className="mt-3 space-y-2.5">
        <Listbox<string>
          ariaLabel="Funnel follow-up"
          value={value != null ? String(value) : ""}
          options={options}
          searchable={funnels.length > 5}
          disabled={disabled}
          openUp
          onChange={(v) => onChange(v ? Number(v) : null)}
          renderValue={() => selected ? (
            <span className="flex min-w-0 items-center gap-2">
              <span className="truncate font-medium text-fg">{selected.name}</span>
              <span className="shrink-0 rounded-full bg-accent/15 px-2 py-0.5 text-[11px] font-medium text-[var(--inf-accent-text,var(--color-accent))] tabular-nums">
                {stepLabel(selected.step_count)}
              </span>
            </span>
          ) : value != null ? (
            <span className="truncate font-medium text-fg">Funnel #{value}</span>
          ) : (
            <span className="text-fg-dim">None (just send the opener)</span>
          )}
          className="w-full"
          triggerClassName={cn(IF_FIELD, "h-9 rounded-md px-3")}
          menuClassName="border border-border bg-panel"
        />
        {value != null && (
          <div className="flex items-start gap-2 rounded-md border border-accent/25 bg-accent/5 px-3 py-2 text-[12px] text-fg-dim">
            <GitBranch aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
            <div className="min-w-0 space-y-0.5">
              {selected?.description && <div className="text-fg">{selected.description}</div>}
              <div>After this opener lands, the funnel walks its reply / PPV steps per replying fan.</div>
            </div>
          </div>
        )}
        {value == null && !loading && funnels.length === 0 && (
          <IfHelp>No funnels yet. Create one in Auto Funnel to attach automated follow-up steps.</IfHelp>
        )}
      </div>
    </IfCard>
  );
}
