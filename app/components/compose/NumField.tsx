"use client";

import type { ReactNode } from "react";

import { IfInput } from "@/components/ui/infloww";
import { ExtraTag } from "@/components/ui/primitives";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";

export const numeric = (v: string) => {
  const [whole, ...rest] = v.replace(/[^0-9.]/g, "").split(".");
  return rest.length ? `${whole}.${rest.join("")}` : whole;
};

export function NumInput({ label, value, onChange, disabled, digits = false }: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  disabled?: boolean;
  digits?: boolean;
}) {
  return (
    <IfInput
      aria-label={label}
      type="text"
      inputMode="numeric"
      value={value}
      disabled={disabled}
      onChange={(e) => onChange(digits ? e.target.value.replace(/\D.*$/, "") : numeric(e.target.value))}
      placeholder="N"
      className="w-16 max-md:text-base"
    />
  );
}

export function ExtraRow({ children, extra }: { children: ReactNode; extra: boolean }) {
  return (
    <div title={extra ? EXTRA_LABEL : undefined} className="flex flex-wrap items-center gap-2 text-[14px] text-fg">
      {children}
      {extra && <ExtraTag />}
    </div>
  );
}
