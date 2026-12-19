"use client";


import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { useEffect, useId, useRef, useState, type ReactElement, type RefObject } from "react";
import { createPortal } from "react-dom";
import { ChevronDown } from "lucide-react";

import { NotWiredNote, useNotWiredNote } from "@/components/chat/NotWired";
import PlatformSwitcher, { usePlatformUnread } from "@/components/shell/PlatformSwitcher";
import { withCreator } from "@/lib/creatorHref";
import { rosterUnreadText } from "@/lib/format";
import { Share04Line } from "@/components/shell/inflowwIcons";
import { useGrantedPages } from "@/components/shell/useGrantedPages";
import { useFlags } from "@/components/shell/useFlags";
import { useIsChatterOnly } from "@/components/shell/useIsChatterOnly";
import { useNativeShellConfirmed } from "@/lib/nativeShell";
import {
  POPOUT_FEATURES,
  SIDEBAR_FOOTER,
  drawnSidebar,
  isDivider,
  isFanvuePath,
  isGroup,
  isPopoutRoute,
  onPopoutClick,
  sidebarFor,
  sidebarHref,
  visibleLinks,
  type NavGroup,
  type NavLink,
  type NavNode,
} from "@/lib/nav";
import { usePlatform } from "@/lib/platform";
import { cn } from "@/lib/utils";
import { version } from "@/package.json";

const ROW = "flex items-center gap-2 h-9 rounded-lg text-[16px] font-medium transition-colors";
const ROW_IDLE = "text-nav-fg hover:bg-nav-hover";
const ROW_ACTIVE = "bg-nav-hover text-nav-fg-active";

function activeHref(pathname: string, links: NavLink[]): string | null {
  let best: string | null = null;
  for (const { href } of links) {
    const hit = href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(href + "/");
    if (hit && (!best || href.length > best.length)) best = href;
  }
  return best;
}

type GreyedLinkProps = {
  "aria-disabled": "true";
  title: string;
  "data-oi-reason": string;
  "aria-describedby": string;
  onClick: (e: React.MouseEvent) => void;
  onKeyDown: (e: React.KeyboardEvent) => void;
};

function GreyedNav({ reason, text, children }: { reason: string; text: string; children: (p: GreyedLinkProps) => ReactElement }) {
  const note = useNotWiredNote();
  const descId = useId();
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    e.preventDefault();
    e.stopPropagation();
    note.show();
  };
  return (
    <span role="none" className="relative flex flex-col">
      {children({ "aria-disabled": "true", title: text, "data-oi-reason": reason, "aria-describedby": descId, onClick: note.onClick, onKeyDown })}
      <span id={descId} className="sr-only">{text}</span>
      <NotWiredNote open={note.open} className="top-full left-0 mt-1">{text}</NotWiredNote>
    </span>
  );
}

function useManagerHref(pathname: string) {
  const creator = useSearchParams()?.get("creator") ?? null;
  return (to: string) => (isFanvuePath(to) && isFanvuePath(pathname) ? withCreator(to, creator) : to);
}

function flatten(nodes: NavNode[]): NavLink[] {
  return nodes.flatMap((n) => (isDivider(n) ? [] : isGroup(n) ? n.children : [n]));
}

export default function Sidebar({
  id,
  className,
  onNavigate,
  collapsed = false,
}: {
  id?: string;
  className?: string;
  onNavigate?: () => void;
  collapsed?: boolean;
}) {
  const pathname = usePathname() ?? "/";
  const filter = {
    chatterOnly: useIsChatterOnly(), grantedPages: useGrantedPages(), flags: useFlags(),
  };
  const platform = usePlatform();
  const native = useNativeShellConfirmed();
  const unread = usePlatformUnread()[platform];
  const nodes = drawnSidebar(sidebarFor(platform, pathname), filter);
  const footer = visibleLinks(SIDEBAR_FOOTER, filter);
  const active = activeHref(sidebarHref(pathname, filter.grantedPages), [...flatten(nodes), ...footer]);
  const where = `${platform} ${active}`;
  const activeGroup = nodes.find((n): n is NavGroup => isGroup(n) && n.children.some((c) => c.href === active))?.label ?? null;
  const [openKeys, setOpenKeys] = useState<Set<string>>(() => new Set(activeGroup ? [activeGroup] : []));
  useEffect(() => {
    if (!activeGroup) return;
    setOpenKeys((prev) => (prev.has(activeGroup) ? prev : new Set(prev).add(activeGroup)));
  }, [where, activeGroup]);
  const toggleGroup = (label: string) => {
    setOpenKeys((prev) => {
      const next = new Set(prev);
      if (next.has(label)) next.delete(label);
      else next.add(label);
      return next;
    });
  };
  const carry = useManagerHref(pathname);
  const navRef = useRef<HTMLElement>(null);
  useEffect(() => {
    navRef.current?.querySelector<HTMLElement>('[aria-current="page"]')?.scrollIntoView?.({ block: "nearest" });
  }, [where]);

  const link = (l: NavLink, sub = false, footer = false) => {
    const Icon = l.icon;
    // Messages Pro (and a page inside it) opens in its own window and this page stays put.
    const onClick = (e: React.MouseEvent) => {
      if (isPopoutRoute(l.href)) onPopoutClick(e, l.href);
      onNavigate?.();
    };
    const greyed = (render: (g: Partial<GreyedLinkProps>) => ReactElement) =>
      l.greyed ? <GreyedNav key={l.href} {...l.greyed}>{render}</GreyedNav> : render({});
    if (collapsed) {
      return <RailLink key={l.href} link={l} active={active} onNavigate={onNavigate} carry={carry} />;
    }
    const row = greyed((g) => (
      <Link
        key={l.href}
        href={carry(l.href)}
        onClick={onClick}
        data-track="nav-link"
        data-oi-control={l.control}
        {...g}
        aria-current={active === l.href ? "page" : undefined}
        className={cn(
          ROW,
          "min-w-0",
          footer ? "px-2" : "px-3",
          sub && "pl-4",
          l.popout && "h-11 pr-[68px]",
          active === l.href ? ROW_ACTIVE : ROW_IDLE,
        )}
      >
        {Icon && <Icon aria-hidden className="w-5 h-5 shrink-0" />}
        <span className="truncate">{l.label}</span>
      </Link>
    ));
    if (!l.popout) return row;
    return (
      <div key={l.href} className="relative flex flex-col">
        {row}
        <div className="absolute right-3 inset-y-0 flex items-center gap-2 pointer-events-none">
          {unread.count > 0 && (
            <span
              aria-label={`${unread.count} unread`}
              className="min-w-4 h-4 px-1 rounded-full bg-pink text-white text-[12px] leading-4 text-center"
            >
              {rosterUnreadText(unread.count)}
            </span>
          )}
          {!native && <button
            type="button"
            data-track="nav-popout"
            onClick={() => {
              window.open(l.href, "_blank", POPOUT_FEATURES);
              onNavigate?.();
            }}
            title={`Open another ${l.label} window`}
            aria-label={`Open another ${l.label} window`}
            className="pointer-events-auto w-7 h-7 rounded-md bg-nav-surface hover:bg-nav-hover grid place-items-center text-nav-fg-active"
          >
            <Share04Line aria-hidden className="w-4 h-4" />
          </button>}
        </div>
      </div>
    );
  };

  return (
    <aside
      id={id}
      className={cn(
        "max-w-full shrink-0 flex-col bg-chrome pt-3 pb-4 transition-[width] duration-200",
        collapsed ? "w-[60px] px-3 items-center" : "w-64 px-3",
        className,
      )}
    >
      <PlatformSwitcher collapsed={collapsed} />

      <nav
        ref={navRef}
        aria-label="Main"
        className={cn("flex-1 min-h-0 overflow-y-auto overscroll-contain no-scrollbar flex flex-col gap-2", collapsed && "items-center")}
      >
        {nodes.map((n, i) => {
          if (isDivider(n)) return <div key={`d${i}`} className="shrink-0 self-stretch h-px bg-nav-surface my-2" />;
          if (!isGroup(n)) return link(n);
          if (collapsed) return <RailGroup key={n.label} group={n} active={active} onNavigate={onNavigate} carry={carry} />;
          const holdsActive = n.children.some((c) => c.href === active);
          const open = openKeys.has(n.label);
          const Icon = n.icon;
          return (
            <div key={n.label}>
              <button
                type="button"
                data-track="nav-group"
                onClick={() => toggleGroup(n.label)}
                aria-expanded={open}
                className={cn(ROW, "w-full px-3", holdsActive ? ROW_ACTIVE : ROW_IDLE)}
              >
                <Icon aria-hidden className="w-5 h-5 shrink-0" />
                <span className="flex-1 text-left truncate">{n.label}</span>
                <ChevronDown aria-hidden className={cn("w-5 h-5 transition-transform", open && "rotate-180")} />
              </button>
              {open && (
                <div className="flex flex-col gap-2 pl-4 mt-2">
                  {n.children.map((c) => link(c, true))}
                </div>
              )}
            </div>
          );
        })}
      </nav>

      <div className={cn("shrink-0 self-stretch flex flex-col gap-2 pt-4 mt-2 border-t border-nav-surface", collapsed && "items-center")}>
        {footer.map((l) => link(l, false, true))}
        {!collapsed && <div className="text-[14px] font-medium text-nav-fg px-3 pt-2">Version {version}</div>}
      </div>
    </aside>
  );
}

// rc-menu's subMenuOpenDelay / subMenuCloseDelay.
const FLYOUT_DELAY_MS = 100;
// Infloww keeps the flyout under its own top bar: Math.max(54, ...).
const flyoutMinTop = () => parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--chrome-top")) || 52;
const FLYOUT_MAX_HEIGHT = 400;

function useRailFlyout<T extends HTMLElement>(label: string, itemCount: number, onNavigate?: () => void) {
  const triggerRef = useRef<T>(null);
  const flyoutRef = useRef<HTMLDivElement>(null);
  const timer = useRef<number | undefined>(undefined);
  const [pos, setPos] = useState<{ top: number; left: number; maxHeight: number } | null>(null);
  const open = pos !== null;
  const flyoutId = `rail-${label.replace(/\W+/g, "-").toLowerCase()}`;

  useEffect(() => () => window.clearTimeout(timer.current), []);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: PointerEvent) => {
      const target = e.target as Node;
      if (triggerRef.current?.contains(target) || flyoutRef.current?.contains(target)) return;
      window.clearTimeout(timer.current);
      setPos(null);
    };
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, [open]);

  const show = () => {
    const r = triggerRef.current?.getBoundingClientRect();
    if (!r) return;
    const want = Math.min(FLYOUT_MAX_HEIGHT, itemCount * 44 + 8);
    const top = Math.max(flyoutMinTop(), Math.min(r.top, window.innerHeight - want - 8));
    setPos({ top, left: r.right + 4, maxHeight: Math.min(FLYOUT_MAX_HEIGHT, window.innerHeight - top - 8) });
  };
  const hide = () => setPos(null);
  const clear = () => window.clearTimeout(timer.current);
  const later = (fn: () => void) => {
    clear();
    timer.current = window.setTimeout(fn, FLYOUT_DELAY_MS);
  };
  const hover = { onMouseEnter: () => later(show), onMouseLeave: () => later(hide) };
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key !== "Escape" || !open) return;
    hide();
    triggerRef.current?.focus();
  };
  const pick = (e: React.MouseEvent, l: NavLink) => {
    clear();
    hide();
    if (isPopoutRoute(l.href)) onPopoutClick(e, l.href);
    onNavigate?.();
  };

  return { triggerRef, flyoutRef, flyoutId, pos, open, show, hide, clear, hover, onKeyDown, pick };
}

function RailFlyout({
  id, label, items, pos, active, hover, onKeyDown, onPick, carry, flyoutRef,
}: {
  id: string;
  label: string;
  items: NavLink[];
  pos: { top: number; left: number; maxHeight: number } | null;
  active: string | null;
  hover: { onMouseEnter: () => void; onMouseLeave: () => void };
  onKeyDown: (e: React.KeyboardEvent) => void;
  onPick: (e: React.MouseEvent, l: NavLink) => void;
  carry: ReturnType<typeof useManagerHref>;
  flyoutRef: RefObject<HTMLDivElement | null>;
}) {
  if (!pos) return null;
  return createPortal(
    <div
      ref={flyoutRef}
      id={id}
      role="menu"
      aria-label={label}
      {...hover}
      onKeyDown={onKeyDown}
      style={{ top: pos.top, left: pos.left, maxHeight: pos.maxHeight }}
      className="fixed z-50 min-w-[180px] overflow-y-auto flex flex-col gap-2 p-2 rounded-lg border border-nav-surface bg-chrome shadow-lg"
    >
      {items.map((c) => {
        const item = (g: Partial<GreyedLinkProps>) => (
          <Link
            key={c.href}
            href={carry(c.href)}
            role="menuitem"
            data-track="nav-link"
            data-oi-control={c.control}
            onClick={(e) => onPick(e, c)}
            {...g}
            aria-current={active === c.href ? "page" : undefined}
            className={cn(ROW, "shrink-0 px-3 whitespace-nowrap", active === c.href ? ROW_ACTIVE : ROW_IDLE)}
          >
            {c.label}
          </Link>
        );
        return c.greyed ? <GreyedNav key={c.href} {...c.greyed}>{item}</GreyedNav> : item({});
      })}
    </div>,
    document.body,
  );
}

function RailLink({ link: l, active, onNavigate, carry }: {
  link: NavLink; active: string | null; onNavigate?: () => void; carry: ReturnType<typeof useManagerHref>;
}) {
  const Icon = l.icon;
  const isActive = active === l.href;
  const { triggerRef, flyoutRef, flyoutId, pos, open, hover, onKeyDown, pick } = useRailFlyout<HTMLAnchorElement>(l.label, 1, onNavigate);
  const trigger = (g: Partial<GreyedLinkProps>) => (
    <Link
      ref={triggerRef}
      href={carry(l.href)}
      {...hover}
      onClick={(e) => pick(e, l)}
      data-track="nav-link"
      data-oi-control={l.control}
      {...g}
      onKeyDown={(e) => {
        onKeyDown(e);
        g.onKeyDown?.(e);
      }}
      aria-label={l.label}
      aria-current={isActive ? "page" : undefined}
      aria-controls={open ? flyoutId : undefined}
      className={cn(ROW, "w-9 justify-center shrink-0", isActive || open ? ROW_ACTIVE : ROW_IDLE)}
    >
      {Icon && <Icon aria-hidden className="w-5 h-5 shrink-0" />}
    </Link>
  );

  return (
    <>
      {l.greyed ? <GreyedNav {...l.greyed}>{trigger}</GreyedNav> : trigger({})}
      <RailFlyout id={flyoutId} label={l.label} items={[l]} pos={pos} active={active} hover={hover} onKeyDown={onKeyDown} onPick={pick} carry={carry} flyoutRef={flyoutRef} />
    </>
  );
}

function RailGroup({ group, active, onNavigate, carry }: {
  group: NavGroup; active: string | null; onNavigate?: () => void; carry: ReturnType<typeof useManagerHref>;
}) {
  const Icon = group.icon;
  const holdsActive = group.children.some((c) => c.href === active);
  const { triggerRef, flyoutRef, flyoutId, pos, open, show, hide, clear, hover, onKeyDown, pick } = useRailFlyout<HTMLButtonElement>(group.label, group.children.length, onNavigate);

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        data-track="nav-group"
        {...hover}
        onClick={() => {
          clear();
          if (open) hide();
          else show();
        }}
        onKeyDown={onKeyDown}
        title={group.label}
        aria-label={group.label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? flyoutId : undefined}
        className={cn(ROW, "w-9 justify-center shrink-0", holdsActive || open ? ROW_ACTIVE : ROW_IDLE)}
      >
        <Icon aria-hidden className="w-5 h-5 shrink-0" />
      </button>
      <RailFlyout
        id={flyoutId}
        label={group.label}
        items={group.children}
        pos={pos}
        active={active}
        hover={hover}
        onKeyDown={onKeyDown}
        onPick={pick}
        carry={carry}
        flyoutRef={flyoutRef}
      />
    </>
  );
}
