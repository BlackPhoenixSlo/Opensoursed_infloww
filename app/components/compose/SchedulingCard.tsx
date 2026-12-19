"use client";

import { useId, useReducer, useState } from "react";
import { createPortal } from "react-dom";
import { CalendarDays, Clock } from "lucide-react";

import { IfButton, IfCard, IfHelp, IfModal, IfTabs } from "@/components/ui/infloww";
import { IF_FIELD, Listbox } from "@/components/ui/ifSelect";
import { IfCalendar, IfTimeColumn } from "@/components/ui/IfCalendar";
import { minuteOptions } from "@/components/ui/ifDateValue";
import { ExtraTag } from "@/components/ui/primitives";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { isFutureSchedule } from "@/lib/scheduleHistory";
import { cn } from "@/lib/utils";

import {
  canSubmit, customDateReducer, dateTabLabel, initCustomDate, scheduleLabel, timeTabLabel, toSchedule,
  type DateTab,
} from "./customDate";
import { numeric } from "./NumField";
import { ScheduleClear, SchedulePredictionChip, useSchedulePrediction } from "./ScheduleField";

const HOURS = Array.from({ length: 12 }, (_, i) => i + 1);
const UNSEND_PRESETS = [2, 6, 12, 24] as const;

type Mode = "now" | "custom";

export function SchedulingCard({
  scope, value, onChange, blocked, showPicker = true, canUnsend = true, unsendAfterHours, onUnsendAfterHours, labelExtras = false, disabled,
}: {
  scope: string | null;
  value: string;
  onChange: (next: string) => void;
  blocked?: string;
  showPicker?: boolean;
  canUnsend?: boolean;
  unsendAfterHours: string;
  onUnsendAfterHours: (v: string) => void;
  labelExtras?: boolean;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const mode: Mode = value || open ? "custom" : "now";

  return (
    <IfCard
      title="Scheduling"
      disabled={disabled}
      extra={showPicker && (
        <div title={blocked} aria-disabled={blocked ? true : undefined}
          className={cn("flex flex-wrap items-center gap-3", blocked && "opacity-60")}>
          <Listbox<Mode>
            ariaLabel="Schedule"
            value={mode}
            disabled={!!blocked}
            options={[{ value: "now", label: "Immediately" }, { value: "custom", label: "Custom date" }]}
            onChange={(m) => { if (m === "custom") setOpen(true); else if (value) onChange(""); }}
            renderValue={(o) => (
              <span className="flex items-center gap-2"><Clock aria-hidden className="h-4 w-4" />{o?.label}</span>
            )}
            className="w-40"
            triggerClassName={cn(IF_FIELD, "h-8 px-[11px]")}
            menuClassName="border border-border bg-panel"
          />
          {mode === "custom" && (
            <button type="button" aria-label="Select date" disabled={!!blocked} onClick={() => setOpen(true)}
              className={cn(IF_FIELD, "flex h-8 w-48 items-center justify-between gap-2 px-[11px] text-left disabled:cursor-not-allowed",
                !value && "text-muted")}>
              {value ? scheduleLabel(value) : "Select date"}
              <CalendarDays aria-hidden className="h-4 w-4 shrink-0 text-muted" />
            </button>
          )}
          {value && <ScheduleClear onClear={() => onChange("")} />}
        </div>
      )}
    >
      {showPicker && blocked && <IfHelp className="mt-2">{blocked}</IfHelp>}
      {mode === "now" && canUnsend && (
        <AutoUnsendRow value={unsendAfterHours} onChange={onUnsendAfterHours} extra={labelExtras} />
      )}
      {open && createPortal(
        <CustomDateModal
          value={value}
          scope={scope}
          onCancel={() => setOpen(false)}
          onNext={(v) => { if (!blocked) onChange(v); setOpen(false); }}
        />,
        document.body,
      )}
    </IfCard>
  );
}

function AutoUnsendRow({
  value, onChange, extra,
}: {
  value: string;
  onChange: (v: string) => void;
  extra: boolean;
}) {
  const id = useId();
  return (
    <div className="mt-3.5 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-border pt-3.5">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <label
          htmlFor={id}
          title={extra ? EXTRA_LABEL : undefined}
          className="inline-flex items-center gap-1.5 text-[14px] font-medium text-fg"
        >
          Auto-unsend after
          {extra && <ExtraTag />}
        </label>
        <span className="text-[12px] text-muted">Leave blank to keep</span>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <div role="group" aria-label="Auto-unsend presets" className="inline-flex items-center gap-1">
          {UNSEND_PRESETS.map((h) => {
            const active = value === String(h);
            return (
              <button
                key={h}
                type="button"
                aria-pressed={active}
                onClick={() => onChange(active ? "" : String(h))}
                className={cn(
                  "h-8 rounded-md border px-2.5 text-[13px] tabular-nums transition-colors disabled:cursor-not-allowed disabled:opacity-50",
                  active
                    ? "border-accent bg-accent/15 text-accent"
                    : "border-border bg-bg text-fg-dim hover:border-accent hover:text-fg",
                )}
              >
                {h}h
              </button>
            );
          })}
        </div>
        <span className={cn(IF_FIELD, "inline-flex h-8 w-24 items-center gap-1 px-2.5 focus-within:border-accent")}>
          <input
            id={id}
            type="text"
            inputMode="decimal"
            value={value}
            onChange={(e) => onChange(numeric(e.target.value))}
            placeholder="Off"
            className="h-full w-full min-w-0 bg-transparent text-right text-[14px] tabular-nums text-fg outline-none placeholder:text-muted max-md:text-base"
          />
          <span className="shrink-0 select-none text-[12px] text-muted">hrs</span>
        </span>
        {value && (
          <IfButton variant="link" onClick={() => onChange("")} title="Keep broadcast (don't auto-unsend)">
            Clear
          </IfButton>
        )}
      </div>
    </div>
  );
}

function CustomDateModal({
  value, scope, onCancel, onNext,
}: {
  value: string;
  scope: string | null;
  onCancel: () => void;
  onNext: (v: string) => void;
}) {
  const quickPick = useSchedulePrediction(scope);
  const [s, dispatch] = useReducer(customDateReducer, value, (v) => initCustomDate(v, new Date()));
  const ok = canSubmit(s, new Date());
  const pick = (v: string) => { if (isFutureSchedule(v)) onNext(v); };

  return (
    <IfModal
      title="Custom date"
      width={520}
      onClose={onCancel}
      footer={<>
        {quickPick && <SchedulePredictionChip prediction={quickPick} onPick={pick} className="mr-auto" />}
        <IfButton onClick={onCancel}>Cancel</IfButton>
        <IfButton variant="primary" disabled={!ok} title={ok ? undefined : "Pick a time in the future"}
          onClick={() => pick(toSchedule(s))}>
          Next
        </IfButton>
      </>}
    >
      <IfTabs<DateTab>
        aria-label="Date or time"
        tabs={[{ value: "date", label: dateTabLabel(s) }, { value: "time", label: timeTabLabel(s) }]}
        value={s.tab}
        onChange={(tab) => dispatch({ type: "tab", tab })}
        className="-mx-6 -mt-6 mb-3 justify-center"
      />
      {s.tab === "date" ? (
        <IfCalendar month={s.month} selected={s.day} min={s.min} years
          onMonth={(by) => dispatch({ type: "month", by })} onPick={(day) => dispatch({ type: "day", day })} />
      ) : (
        <div className="flex justify-center divide-x divide-border">
          <IfTimeColumn label="Hour" items={HOURS} selected={s.hour} text={String} onPick={(hour) => dispatch({ type: "hour", hour })} />
          <IfTimeColumn label="Minute" items={minuteOptions()} selected={s.minute} onPick={(minute) => dispatch({ type: "minute", minute })} />
          <IfTimeColumn label="Meridiem" items={[0, 12]} selected={s.pm ? 12 : 0} text={(n) => (n ? "PM" : "AM")} className="h-auto"
            onPick={(n) => dispatch({ type: "meridiem", pm: n === 12 })} />
        </div>
      )}
    </IfModal>
  );
}
