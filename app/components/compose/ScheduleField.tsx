"use client";


import { useId, useMemo, useState, useEffect } from "react";
import { Clock } from "lucide-react";

import { IfButton, IfHelp, IfLabel } from "@/components/ui/infloww";
import { IF_FIELD } from "@/components/ui/ifSelect";
import { IfDateInput } from "@/components/ui/ifDateInput";
import { cn } from "@/lib/utils";

import {
  describePrediction,
  loadHistory,
  predictNext,
  type HistoryEntry,
  type Prediction,
} from "@/lib/scheduleHistory";

export function useSchedulePrediction(scope: string | null) {
  const [history, setHistory] = useState<HistoryEntry[]>(() => loadHistory(scope));
  // A same-tab storage event is not guaranteed after the parent's recordSchedule, so re-read on mount and scope change.
  useEffect(() => { setHistory(loadHistory(scope)); }, [scope]);
  return useMemo(() => predictNext(history), [history]);
}

export function ScheduleClear({ onClear }: { onClear: () => void }) {
  return <IfButton variant="link" onClick={onClear} title="Clear schedule (send immediately)">Clear</IfButton>;
}

export function SchedulePredictionChip({
  prediction, onPick, className,
}: {
  prediction: Prediction;
  onPick: (value: string) => void;
  className?: string;
}) {
  return (
    <IfButton
      icon={Clock}
      onClick={() => onPick(prediction.value)}
      className={className}
      title={
        prediction.fromDelta
          ? `Based on a ${prediction.intervalLabel} cadence learned from your recent picks`
          : "Suggested as next day at the same time"
      }
    >
      <span>{describePrediction(prediction.value)}</span>
      {prediction.fromDelta && (
        <span className="text-muted">+{prediction.intervalLabel}</span>
      )}
    </IfButton>
  );
}

export function ScheduleField({
  scope, value, onChange, label = "Schedule", blocked,
}: {
  scope: string | null;
  value: string;
  onChange: (next: string) => void;
  label?: string;
  blocked?: string;
}) {
  const prediction = useSchedulePrediction(scope);
  const id = useId();
  const helpId = useId();
  return (
    <div title={blocked} aria-disabled={blocked ? true : undefined} className={cn(blocked && "opacity-60")}>
      <IfLabel htmlFor={id}>{label}</IfLabel>
      <div className="flex items-center gap-3">
        <IfDateInput
          id={id}
          type="datetime-local"
          value={value}
          disabled={!!blocked}
          onChange={(e) => onChange(e.target.value)}
          aria-describedby={helpId}
          className={cn(IF_FIELD, "h-8 min-w-0 flex-1 px-[11px] outline-none focus:border-accent max-md:text-base")}
        />
        {value && <ScheduleClear onClear={() => onChange("")} />}
      </div>
      <IfHelp id={helpId}>{blocked ?? "Optional: leave empty to send now."}</IfHelp>
      {prediction && !blocked && (
        <SchedulePredictionChip prediction={prediction} onPick={onChange} className="mt-2" />
      )}
    </div>
  );
}
