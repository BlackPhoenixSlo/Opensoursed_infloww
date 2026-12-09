"use client";

import type { ComponentProps } from "react";

import { IfButton } from "@/components/ui/infloww";
import type { ControlId } from "@/lib/fanvueControls";
import type { ReadFailure } from "@/lib/fanvueReads";
import { useManagerControl } from "@/lib/useManagerControl";
import { cn } from "@/lib/utils";

type Props = Omit<ComponentProps<typeof IfButton>, "id"> & {
  id: ControlId;
  refusal?: ReadFailure;
  denied?: string;
};

export function ControlButton({ id, refusal, denied, className, children, ...rest }: Props) {
  const c = useManagerControl(id, { refusal, denied });
  if (!c) return null;
  return (
    <span className="relative inline-flex">
      <IfButton className={cn("aria-disabled:cursor-not-allowed aria-disabled:opacity-50", className)} {...rest} {...c.props}>
        {children}
      </IfButton>
      {c.note}
    </span>
  );
}
