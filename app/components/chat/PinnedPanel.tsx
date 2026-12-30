"use client";

import { memo } from "react";
import { Pin } from "lucide-react";

import { clockTime } from "@/lib/format";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { MP } from "@/lib/messagesPro";
import type { OFMessage } from "@/lib/relay";
import { cn } from "@/lib/utils";
import type { PinnedPopoverProps } from "./PinnedPopover";

const pinnedPopoverMod = lazyModule(() => import("./PinnedPopover"));

interface PinnedBarProps {
  pinned: OFMessage[];
  open: boolean;
  onToggle: () => void;
}

export const PinnedBar = memo(function PinnedBar({ pinned, open, onToggle }: PinnedBarProps) {
  if (pinned.length === 0) return null;
  const preload = () => preloadQuietly(pinnedPopoverMod);
  return (
    <button
      type="button"
      data-pinned-trigger
      onPointerEnter={preload}
      onFocus={preload}
      onClick={onToggle}
      className={cn(
        MP.messageList.pinBar, "flex w-full items-center border-[var(--inf-rule,var(--color-border))]",
        "bg-[var(--inf-pane,var(--color-panel))]/60 hover:bg-bg-elev-1/60 transition-colors text-left",
        open && "bg-bg-elev-1/80",
      )}
      title={open ? "Close pinned messages" : "Show pinned messages"}
    >
      <Pin aria-hidden className={cn(MP.messageList.pinBarIcon, "flex-none text-pink")} />
      <span className={cn(MP.messageList.pinCount, "text-fg")}>
        {pinned.length} pinned message{pinned.length === 1 ? "" : "s"}
      </span>
      <span className="text-fg-dim">
        · click to {open ? "close" : "view"}
      </span>
    </button>
  );
});

export const PinnedPopover = memo(function PinnedPopover({ open, ...rest }: PinnedPopoverProps) {
  const mod = useLazyModule(pinnedPopoverMod, open && rest.pinned.length > 0);
  if (!open || rest.pinned.length === 0 || !mod) return null;
  return <mod.PinnedPopoverBody {...rest} paneClass={MP.panes.pinnedOverlay} ours={MP.ours.PinnedPanel} />;
});

export function stripPreview(html: string, max: number): string {
  const plain = html.replace(/<[^>]+>/g, "").replace(/\s+/g, " ").trim();
  if (plain.length <= max) return plain;
  return plain.slice(0, max - 1) + "…";
}

export function fmtTime(iso?: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const time = clockTime(d);
  const now = new Date();
  const sameDay =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate();
  if (sameDay) return time;
  return `${d.toLocaleDateString([], { month: "short", day: "numeric" })} ${time}`;
}
