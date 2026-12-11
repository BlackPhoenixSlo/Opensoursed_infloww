"use client";

import type { HTMLAttributes, ReactNode } from "react";

import { EmptyArt, type EmptyKind } from "@/components/ui/emptyArt";
import { IfButton } from "@/components/ui/ifControls";
import { cn } from "@/lib/utils";

export type { EmptyKind } from "@/components/ui/emptyArt";

const ART_HEIGHT = { sm: 40, md: 90, lg: 100 } as const;

export function EmptyState({
  kind = "data", text = "No data", help, onRetry, action, size = "lg", art = true, className, textClassName, ...rest
}: Omit<HTMLAttributes<HTMLDivElement>, "children"> & {
  kind?: EmptyKind;
  text?: ReactNode;
  help?: ReactNode;
  onRetry?: () => void;
  action?: ReactNode;
  size?: keyof typeof ART_HEIGHT;
  art?: boolean;
  textClassName?: string;
}) {
  return (
    <div {...rest} data-empty-state={kind}
      className={cn("sticky left-0 flex max-w-[calc(100vw-32px)] flex-col items-center justify-center text-center",
        size === "sm" && "py-8", className)}>
      {art && <EmptyArt kind={kind} height={ART_HEIGHT[size]} />}
      <p className={cn("text-[14px] text-muted", art && (size === "md" ? "mt-2.5" : "mt-2"), textClassName)}>{text}</p>
      {help}
      {kind === "error" && onRetry && (
        <IfButton variant="primary" className="mt-2.5" onClick={onRetry}>Retry</IfButton>
      )}
      {action && <div className="mt-2.5">{action}</div>}
    </div>
  );
}
