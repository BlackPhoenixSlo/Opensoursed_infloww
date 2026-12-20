"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { usePopupDismiss } from "@/hooks/usePopupDismiss";
import { sameUserId, type FanId } from "@/lib/fanId";
import type { MP } from "@/lib/messagesPro";
import type { OFMessage } from "@/lib/relay";
import { cn, decodeHtmlEntities } from "@/lib/utils";
import { fmtTime, stripPreview } from "./PinnedPanel";

const FALLBACK_TOP_PX = 386;

export interface PinnedPopoverProps {
  pinned: OFMessage[];
  ownerUserId: FanId;
  open: boolean;
  onClose: () => void;
  onJumpTo: (messageId: number) => void;
}

export function PinnedPopoverBody({
  pinned, ownerUserId, onClose, onJumpTo, paneClass, ours,
}: Omit<PinnedPopoverProps, "open"> & {
  paneClass: string;
  ours: typeof MP.ours.PinnedPanel;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [topPx, setTopPx] = useState<number>(FALLBACK_TOP_PX);

  const ordered = useMemo(() => {
    return [...pinned].sort((a, b) => {
      const ta = a.createdAt ? Date.parse(a.createdAt) || 0 : 0;
      const tb = b.createdAt ? Date.parse(b.createdAt) || 0 : 0;
      return tb - ta;
    });
  }, [pinned]);

  usePopupDismiss(ref, ordered.length > 0, onClose, {
    isInside: (target) => {
      if (!(target instanceof Element)) return false;
      return !!(
        target.closest("[data-pinned-trigger]") ||
        target.closest("[data-composer-area]") ||
        target.closest("[data-chat-row]")
      );
    },
  });

  useEffect(() => {
    const clampTop = (raw: number) => {
      const maxTop = Math.max(8, window.innerHeight - 160);
      return Math.max(8, Math.min(raw, maxTop));
    };
    const measure = () => {
      const rows = document.querySelectorAll<HTMLElement>("[data-chat-row]");
      const anchor = rows[2] ?? rows[rows.length - 1];
      if (!anchor) {
        setTopPx(clampTop(FALLBACK_TOP_PX));
        return;
      }
      const rect = anchor.getBoundingClientRect();
      setTopPx(clampTop(Math.round(rect.bottom)));
    };
    measure();
    const t = setTimeout(measure, 80);
    window.addEventListener("resize", measure);
    return () => {
      clearTimeout(t);
      window.removeEventListener("resize", measure);
    };
  }, []);

  if (ordered.length === 0) return null;

  return (
    <div
      ref={ref}
      style={{ top: topPx }}
      className={cn(
        paneClass, ours.overlay, "fixed z-50",
        "bg-panel border-border shadow-2xl",
        "flex flex-col overflow-hidden",
      )}
      role="dialog"
      aria-label="Pinned messages"
    >
      <div className={cn(ours.head, "border-border flex items-center")}>
        <span aria-hidden>📌</span>
        <span className="font-medium">Pinned messages</span>
        <span className="text-fg-dim">· {ordered.length}</span>
        <button
          type="button"
          onClick={onClose}
          className="ml-auto text-fg-dim hover:text-fg leading-none"
          aria-label="Close"
          title="Close"
        >
          ✕
        </button>
      </div>
      <div className="overflow-y-auto flex-1">
        {ordered.map((m) => {
          const isOutgoing = sameUserId(m.fromUser?.id, ownerUserId);
          const senderName = isOutgoing
            ? "You"
            : decodeHtmlEntities(m.fromUser?.name || m.fromUser?.username || "fan");
          const preview = stripPreview(m.text || "", 120);
          const mediaCount = m.media?.length ?? m.mediaCount ?? 0;
          return (
            <button
              key={String(m.id)}
              type="button"
              onClick={() => {
                onJumpTo(Number(m.id));
                onClose();
              }}
              className={cn(
                "w-full text-left px-3 py-2 border-b border-border/60 last:border-b-0",
                "hover:bg-bg-elev-1/40 transition-colors",
              )}
            >
              <div className={cn(ours.who, "flex items-baseline")}>
                <span className={cn("font-medium", isOutgoing ? "text-[var(--inf-accent-text,var(--color-accent))]" : "text-fg")}>
                  {senderName}
                </span>
                <span className="text-fg-dim">{fmtTime(m.createdAt)}</span>
              </div>
              {preview && (
                <div className={cn(ours.preview, "text-fg-dim break-words whitespace-pre-wrap line-clamp-3")}>
                  {preview}
                </div>
              )}
              {mediaCount > 0 && (
                <div className={cn(ours.media, "text-fg-dim inline-flex items-center")}>
                  <span aria-hidden>📎</span>
                  <span>{mediaCount} media — click to view</span>
                </div>
              )}
            </button>
          );
        })}
      </div>
    </div>
  );
}
