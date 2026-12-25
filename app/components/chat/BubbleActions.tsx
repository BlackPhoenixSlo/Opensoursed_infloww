"use client";


import { useCallback, useLayoutEffect, useRef, useState, type ReactElement } from "react";
import { createPortal } from "react-dom";
import { EllipsisVertical, Heart, Languages, MessageCircle, Pin } from "lucide-react";

import { POPUP_Z, useHydrated, usePopupDismiss, usePortalOwner } from "@/hooks/usePopupDismiss";
import { anchorPanel, outOfView, type PopoverCoords } from "@/lib/anchorPanel";
import type { OFMessage } from "@/lib/relay";
import type { RunLabel } from "./MessageList";
import { cn } from "@/lib/utils";
import { MP } from "@/lib/messagesPro";
import { useInflowwPalette } from "./InflowwPalette";
import { GreyMenuRow, MENU, MENU_ITEM, MENU_ROW } from "./MenuParts";
import { NotWiredNote, useGreyTap } from "./NotWired";
import type { BubbleTranslationView } from "./bubbleTranslationView";
import { priceText } from "@/lib/platformCurrency";
import { platformRow, type AccountPlatform } from "@/lib/platformTable";

const ACTION = cn(MP.messageList.action, "grid place-items-center shrink-0");
const GREY = "text-[var(--inf-action,var(--color-fg-dim))] hover:text-fg";
const PRESSED = "text-[var(--inf-accent-text,var(--color-accent))]";
const ICON = MP.messageList.actionIcon;
const ITEM = cn(MENU_ITEM, MP.ours.BubbleActions.menuItem);
const isPhone = () => typeof window !== "undefined" && !!window.matchMedia?.("(max-width: 767.98px)").matches;


export interface MessageDetailsInfo {
  sentBy: string | null;
  receipt: RunLabel["receipt"];
  unlocked: boolean;
}

export function fmtSent(iso?: string): string {
  const d = iso ? new Date(iso) : null;
  return d && !Number.isNaN(d.getTime())
    ? d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" })
    : "—";
}

export function BubbleActions({
  msg, side, canPin, canReply, canLike, canUnsend,
  onTogglePin, pinOff, onQuoteReply, onToggleLike, likeOff, onUnsend, onSaveAsScript, details,
  translation, onToggleTranslate, translateTo, translateMark, className, platform,
}: {
  platform: AccountPlatform;
  msg: OFMessage;
  side: "left" | "right";
  canPin: boolean;
  canReply: boolean;
  canLike: boolean;
  canUnsend: boolean;
  onTogglePin?: (msg: OFMessage) => void;
  pinOff?: string;
  onQuoteReply?: (msg: OFMessage) => void;
  onToggleLike?: (msg: OFMessage) => void;
  likeOff?: string;
  onUnsend?: (msg: OFMessage) => void;
  onSaveAsScript?: (msg: OFMessage) => void;
  details?: MessageDetailsInfo;
  translation: BubbleTranslationView;
  onToggleTranslate?: (next: boolean) => void;
  translateTo: string;
  translateMark?: string;
  className?: string;
}) {
  const [panel, setPanel] = useState<"menu" | "details" | null>(null);
  const menuOpen = panel === "menu";
  const menuRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const hydrated = useHydrated();
  const [phone, setPhone] = useState(false);
  const palette = useInflowwPalette();
  const portaled = panel === "details" || (phone && panel !== null);
  const [coords, setCoords] = useState<PopoverCoords | null>(null);
  const closeMenu = useCallback(() => setPanel(null), []);
  usePopupDismiss(menuRef, panel !== null, closeMenu, { extraRefs: [panelRef] });
  usePortalOwner(panelRef, menuRef, portaled);

  useLayoutEffect(() => {
    if (!portaled) {
      setCoords(null);
      return;
    }
    const update = () => {
      const r = triggerRef.current?.getBoundingClientRect();
      if (!r) return;
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const el = panelRef.current;
      const rect = el?.getBoundingClientRect();
      const rawW = (el && el.offsetWidth > 0 ? el.offsetWidth : rect?.width) ?? 0;
      const rawH = (el && el.offsetHeight > 0 ? el.offsetHeight : rect?.height) ?? 0;
      const w = rawW > 0 ? Math.min(rawW, vw - 16) : Math.min(240, vw - 16);
      const h = rawH > 0 ? rawH : 240;
      const composerTop = triggerRef.current?.closest(".h-chat")?.querySelector("[data-composer-area]")?.getBoundingClientRect().top;
      const placed = anchorPanel(r, { width: w, height: h }, { width: vw, height: vh }, "right");
      if (placed.top != null && composerTop && composerTop > 120 && placed.top + h > composerTop && r.top - 8 > composerTop - r.bottom) {
        setCoords({ right: placed.right, bottom: vh - r.top + 8, maxHeight: Math.min(h, Math.max(80, r.top - 8)) });
      } else {
        setCoords(placed);
      }
    };
    update();
    const onScroll = (e: Event) => {
      if (panelRef.current && e.target instanceof Node && panelRef.current.contains(e.target)) return;
      const trigger = triggerRef.current;
      const scroller = e.target instanceof Element && trigger && e.target.contains(trigger) ? e.target : null;
      if (phone || (trigger && scroller && outOfView(trigger.getBoundingClientRect(), scroller.getBoundingClientRect()))) setPanel(null);
      else update();
    };
    window.addEventListener("resize", update);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [portaled, panel, phone]);
  const pinTap = useGreyTap(pinOff);
  const likeTap = useGreyTap(likeOff);

  const incoming = side === "left";
  const hasMenu = !incoming && (canReply || canPin || canUnsend || !!onSaveAsScript || !!details);
  const any = onToggleTranslate || (incoming ? canPin || canReply || canLike : hasMenu);
  if (!any) return null;

  const pin = (
    <span className="relative flex shrink-0">
      <button
        type="button"
        {...(pinTap.props ?? { onClick: () => onTogglePin!(msg), title: msg.isPinned ? "Unpin from chat" : "Pin to chat" })}
        className={cn(ACTION, msg.isPinned ? PRESSED : GREY, pinOff && "opacity-40 cursor-not-allowed")}
        aria-label={msg.isPinned ? "Unpin" : "Pin"}
        aria-pressed={!!msg.isPinned}
      >
        <Pin aria-hidden className={ICON} />
      </button>
      <NotWiredNote open={pinTap.open} className="top-full left-1/2 -translate-x-1/2 mt-1">{pinOff}</NotWiredNote>
    </span>
  );
  const translated = translation.kind === "shown";
  const translate = onToggleTranslate && (
    <button
      type="button"
      onClick={() => onToggleTranslate(!translated)}
      data-oi-control={translateMark}
      className={cn(ACTION, translated ? PRESSED : GREY)}
      aria-label={translated ? "Show original" : "Translate"}
      aria-pressed={translated}
      title={translation.kind === "failed" ? "Translation failed — click to retry"
        : translated ? "Show original" : `Translate to ${translateTo}`}
    >
      <Languages aria-hidden className={ICON} />
    </button>
  );

  const panelStyle = portaled && coords ? {
    ...palette,
    top: coords.top ?? "auto",
    bottom: coords.bottom ?? "auto",
    right: coords.right ?? "auto",
    left: coords.left ?? "auto",
    maxHeight: coords.maxHeight,
    marginTop: 0,
  } : undefined;
  const portal = (el: ReactElement) => (portaled && hydrated ? createPortal(el, document.body) : el);

  function pick(action: (m: OFMessage) => void) {
    setPanel(null);
    action(msg);
  }

  return (
    <div
      role="group"
      aria-label="Message actions"
      className={cn(
        "flex items-center self-center shrink-0",
        incoming ? MP.messageList.actionsIn : MP.messageList.actionsOut, className,
        menuOpen && "md:shrink md:min-w-0",
        panel ? "md:opacity-100" : "md:opacity-0 md:group-hover:opacity-100 md:group-focus-within:opacity-100",
      )}
    >
      {incoming ? (
        <>
          {canPin && pin}
          {canReply && (
            <button
              type="button"
              onClick={() => onQuoteReply!(msg)}
              className={cn(ACTION, GREY)}
              aria-label="Reply"
              title="Quote-reply"
            >
              <MessageCircle aria-hidden className={ICON} />
            </button>
          )}
          {canLike && (
            <span className="relative flex shrink-0">
              <button
                type="button"
                {...(likeTap.props ?? {
                  onClick: () => onToggleLike!(msg),
                  title: msg.isLiked ? "Unlike" : "Like (or double-click bubble)",
                })}
                className={cn(ACTION, msg.isLiked ? "text-[var(--inf-liked,var(--color-err))]" : GREY, likeOff && "opacity-40 cursor-not-allowed")}
                aria-label={msg.isLiked ? "Unlike" : "Like"}
                aria-pressed={!!msg.isLiked}
              >
                <Heart aria-hidden className={cn(ICON, msg.isLiked && "fill-current")} />
              </button>
              <NotWiredNote open={likeTap.open} className="top-full left-1/2 -translate-x-1/2 mt-1">{likeOff}</NotWiredNote>
            </span>
          )}
          {translate}
        </>
      ) : (
        <>
          {translate}
          {hasMenu && (
            <div ref={menuRef} className="md:flex md:min-w-0 md:items-center md:gap-1.5">
              <button
                ref={triggerRef}
                type="button"
                onClick={() => {
                  if (!panel) setPhone(isPhone());
                  setPanel((v) => (v ? null : "menu"));
                }}
                className={cn(ACTION, panel ? "text-fg" : GREY)}
                aria-label="More message actions"
                aria-haspopup="menu"
                aria-expanded={menuOpen}
                title="More message actions"
              >
                <EllipsisVertical aria-hidden className={ICON} />
              </button>
              {menuOpen && (() => {
                const menuEl = (
                  <div
                    ref={panelRef}
                    role="menu"
                    style={panelStyle}
                    className={cn(
                      MENU,
                      MP.ours.BubbleActions.menu,
                      portaled && cn("fixed right-auto overflow-y-auto", POPUP_Z),
                    )}
                  >
                  {canReply && (
                    <button type="button" role="menuitem" className={ITEM} title="Quote-reply"
                            onClick={() => pick(onQuoteReply!)}>
                      Reply
                    </button>
                  )}
                  {canPin && (pinOff ? (
                    <GreyMenuRow reason={pinOff} role="menuitem" className={ITEM}>
                      {msg.isPinned ? "Unpin" : "Pin"}
                    </GreyMenuRow>
                  ) : (
                    <button type="button" role="menuitem" className={ITEM}
                            title={msg.isPinned ? "Unpin from chat" : "Pin to chat"}
                            onClick={() => pick(onTogglePin!)}>
                      {msg.isPinned ? "Unpin" : "Pin"}
                    </button>
                  ))}
                  {onSaveAsScript && (
                    <button type="button" role="menuitem" className={ITEM}
                            title="Save this message (text, media and price) to Scripts"
                            onClick={() => pick(onSaveAsScript)}>
                      Save as script
                    </button>
                  )}
                  {details && (
                    <button type="button" role="menuitem" className={ITEM}
                            title="When it was sent, by whom, and whether it was seen"
                            onClick={() => setPanel("details")}>
                      Details
                    </button>
                  )}
                  {canUnsend && (
                    <button type="button" role="menuitem" className={cn(MENU_ROW, MP.ours.BubbleActions.menuItem, "text-err hover:bg-err/10")}
                            title={platformRow(platform)?.unsendWithinDay ? "Unsend (within OF's 24h window)" : "Unsend"}
                            onClick={() => pick(onUnsend!)}>
                      Unsend
                    </button>
                  )}
                  </div>
                );
                return portal(menuEl);
              })()}
              {panel === "details" && details && (() => {
                const detailsEl = (
                  <div
                    ref={panelRef}
                    role="dialog"
                    aria-label="Message details"
                    style={panelStyle}
                    className={cn(MENU, MP.ours.BubbleActions.details, portaled && cn("fixed right-auto overflow-y-auto", POPUP_Z))}
                  >
                    <dl>
                      {([
                        ["Sent", fmtSent(msg.createdAt)],
                        ["Sent by", details.sentBy ?? "—"],
                        ["Seen", details.receipt === "seen" ? "Seen" : details.receipt ? "Not yet" : "—"],
                        ["Price", msg.price && msg.price > 0
                          ? `${priceText(platform, Math.round(msg.price * 100), msg)} · ${details.unlocked ? "unlocked" : "not unlocked"}`
                          : "Free"],
                      ] as const).map(([label, value]) => (
                        <div key={label} className={cn(MP.ours.BubbleActions.detailsRow, "flex justify-between")}>
                          <dt className="text-fg-dim">{label}</dt>
                          <dd className="text-fg text-right">{value}</dd>
                        </div>
                      ))}
                    </dl>
                  </div>
                );
                return portal(detailsEl);
              })()}
            </div>
          )}
        </>
      )}
    </div>
  );
}
