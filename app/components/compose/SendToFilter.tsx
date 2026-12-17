"use client";

import { useId, useState, type Dispatch } from "react";
import { ChevronDown, Minus, Plus } from "lucide-react";

import { cn } from "@/lib/utils";

import { ExtraRow, NumInput } from "./NumField";
import { fieldAction, type MassAction, type MassForm } from "./massMessageReducer";
import { hasThresholds } from "./massSendGate";

type StepField = "minTotalSpent" | "minTipped" | "subscribedOverMonths";

const ROWS: { k: StepField; label: string; show: (n: number) => string }[] = [
  { k: "minTotalSpent", label: "Total spend (excl. 20% fee)", show: (n) => `$ ${n}` },
  { k: "minTipped", label: "Tipped over", show: (n) => `$ ${n}` },
  { k: "subscribedOverMonths", label: "Subscribed over", show: (n) => `${n} month${n === 1 ? "" : "s"}` },
];

const count = (v: string) => {
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? n : 0;
};

export function SendToFilter({ form, dispatch, onlineLabel, labelExtras = false }: {
  form: Pick<MassForm, StepField | "expiredOverDays" | "onlineOnly">;
  dispatch: Dispatch<MassAction>;
  onlineLabel: string | null;
  labelExtras?: boolean;
}) {
  const [open, setOpen] = useState(true);
  const onlineId = useId();
  return (
    <div className="rounded-md bg-bg-elev-1/60">
      <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center justify-between px-3 py-2 text-[14px] font-medium text-fg">
        Filter
        <ChevronDown aria-hidden className={cn("h-4 w-4 transition-transform", !open && "-rotate-90")} />
      </button>
      {open && (
        <div className="space-y-2 px-3 pb-3 text-[14px] text-fg">
          {ROWS.map(({ k, label, show }) => (
            <NumStepper key={k} label={label} value={count(form[k])} show={show}
              onChange={(n) => dispatch(fieldAction(k, n > 0 ? String(n) : ""))} />
          ))}
          <ExtraRow extra={labelExtras}>
            Expired over
            <NumInput label="Expired over N days" value={form.expiredOverDays}
              onChange={(v) => dispatch(fieldAction("expiredOverDays", v))} />
            days
          </ExtraRow>
          <div className="flex items-center gap-2">
            <label htmlFor={onlineId} className="flex-1">Online fans</label>
            {form.onlineOnly && onlineLabel != null && (
              <span className="text-accent" title="OnlyFans' online subscribers list">
                {onlineLabel}
              </span>
            )}
            <input id={onlineId} type="checkbox" checked={form.onlineOnly}
              onChange={(e) => dispatch(fieldAction("onlineOnly", e.target.checked))}
              className="h-4 w-4 accent-accent" />
          </div>
          {hasThresholds(form) && (
            <div className="text-[12px] text-fg-dim">Spend, tip and subscribed filters send to at most 1,000 fans per Creator</div>
          )}
        </div>
      )}
    </div>
  );
}

function NumStepper({ label, value, show, onChange }: {
  label: string;
  value: number;
  show: (n: number) => string;
  onChange: (n: number) => void;
}) {
  return (
    <div className="flex items-center gap-2">
      <span className="flex-1">{label}</span>
      <button type="button" aria-label={`Decrease ${label}`} onClick={() => value > 0 && onChange(Math.max(0, value - 1))}
        className="grid h-8 w-8 place-items-center text-fg-dim hover:text-fg">
        <Minus aria-hidden className="h-4 w-4" />
      </button>
      <span className="min-w-20 text-center font-medium">{show(value)}</span>
      <button type="button" aria-label={`Increase ${label}`} onClick={() => onChange(value + 1)}
        className="grid h-8 w-8 place-items-center text-accent">
        <Plus aria-hidden className="h-4 w-4" />
      </button>
    </div>
  );
}
