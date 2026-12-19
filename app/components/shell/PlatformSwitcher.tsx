"use client";

/**
 * PlatformSwitcher — Infloww's platform selector at the top of the sidebar
 * (`SelectPlatform`, index.9f50f370.js @11125100).
 *
 * The trigger is the platform's logo and name with a chevron, and a red dot
 * when any platform has unread messages; the 60px rail draws the logo and the
 * dot only. It opens a list of the platforms, each with a check on the active
 * one, its logo, its name and a pink chip (`HBChip signal:"stop"`) counting
 * its unread, "99+" past 99. Infloww always lists OnlyFans and Fansly, then mym
 * and Fanvue behind feature flags (@11128150) an agency with them sees. Fanvue
 * is a table row whose pages are the Fanvue Manager; we have no mym yet, so it
 * follows as a disabled "Coming soon" row: nothing to pick, no backend.
 *
 * Infloww's OnlyFans count is the unread messages summed over its creators
 * (`useOnlyfansNotification`, @11123200), Fansly's the Fansly store's unread
 * count. Ours sums the roster's unread (conversations with unread messages,
 * useRosterCounts) over each platform's accounts with a session.
 *
 * Picking a platform (`changePlatform`, @11121052) saves it; PlatformSync
 * then drops a scope on a creator of the other platform and leaves a page only
 * the other platform shows, as it does for a switch from another window.
 */

import { useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { usePathname } from "next/navigation";
import { Check, ChevronDown, ChevronUp } from "lucide-react";

import { useOutsideClose } from "@/components/ui/Menu";
import { useAccounts } from "@/hooks/useAccounts";
import { useRosterCounts, type RosterCount } from "@/hooks/useRosterCounts";
import { rosterUnreadText } from "@/lib/format";
import { isFanvuePath } from "@/lib/popoutRoute";
import {
  PLATFORMS, PLATFORM_NAME, accountPlatform, isPlatform, setPlatform, usePlatform,
  type Platform,
} from "@/lib/platform";
import type { AccountMeta } from "@/lib/relay";
import { cn } from "@/lib/utils";
import { CreatorPlatformBadge, PlatformLogo, useCreatorPlatformName } from "./PlatformBadge";

export { CreatorPlatformBadge, PlatformLogo, useCreatorPlatformName };

/** Infloww's flagged mym, listed disabled. Its mark is drawn after Infloww's row (white wordmark), not its paths. */
const MYM = {
  name: "mym",
  logo: (
    <svg aria-hidden data-testid="platform-logo-mym" viewBox="0 0 24 24" className="w-6 h-6 shrink-0">
      <text x="12" y="15" textAnchor="middle" fontSize="9" fontWeight="700" fill="currentColor">mym</text>
    </svg>
  ),
};

const ROW = "flex items-center gap-3 h-10 px-2 rounded-lg text-[14px] font-medium transition-colors";
const rowTone = (checked: boolean) => (checked ? "bg-nav-hover text-nav-fg-active" : "text-nav-fg hover:bg-nav-hover");

function ComingSoonRow({ name, logo }: { name: string; logo: ReactNode }) {
  return (
    <button
      type="button"
      role="menuitem"
      disabled
      aria-disabled
      title={`${name} is coming soon`}
      className={cn(ROW, "text-nav-fg opacity-50 cursor-not-allowed")}
    >
      <Check aria-hidden className="w-4 h-4 shrink-0 invisible" />
      {logo}
      <span className="flex-1 text-left">{name}</span>
      <span className="h-5 px-1.5 rounded-full bg-nav-surface text-[12px] leading-5 whitespace-nowrap">Coming soon</span>
    </button>
  );
}

export interface PlatformUnread { count: number }

/** Unread per platform: the roster's unread summed over that platform's accounts with a session. */
export function platformUnread(
  accounts: readonly Pick<AccountMeta, "id" | "platform" | "has_session">[] | undefined,
  counts: Record<string, RosterCount>,
): Record<Platform, PlatformUnread> {
  const out = Object.fromEntries(PLATFORMS.map((p) => [p.key, { count: 0 }])) as Record<Platform, PlatformUnread>;
  for (const a of accounts ?? []) {
    const c = counts[a.id];
    const p = accountPlatform(a);
    if (!a.has_session || !c || !isPlatform(p)) continue;
    out[p].count += c.unread;
  }
  return out;
}

export function usePlatformUnread(): Record<Platform, PlatformUnread> {
  const accounts = useAccounts().data?.accounts;
  const counts = useRosterCounts();
  return useMemo(() => platformUnread(accounts, counts), [accounts, counts]);
}

export default function PlatformSwitcher({ collapsed = false }: { collapsed?: boolean }) {
  const platform = usePlatform();
  const unread = usePlatformUnread();
  const shown: Platform = isFanvuePath(usePathname() ?? "/") ? "fanvue" : platform;
  const menuRef = useRef<HTMLDivElement>(null);
  const { open, setOpen, ref } = useOutsideClose(menuRef);
  const [pos, setPos] = useState<{ top: number; left: number; width?: number } | null>(null);
  const anyUnread = PLATFORMS.some(({ key }) => unread[key].count > 0);
  const name = PLATFORM_NAME[shown];

  useLayoutEffect(() => {
    if (!open) {
      setPos(null);
      return;
    }
    const update = () => {
      const r = ref.current?.getBoundingClientRect();
      if (!r) return;
      setPos(
        collapsed
          ? { top: r.top, left: r.right + 8 }
          : { top: r.bottom + 8, left: r.left, width: r.width > 0 ? r.width : undefined },
      );
    };
    update();
    window.addEventListener("resize", update);
    window.addEventListener("scroll", update, true);
    return () => {
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", update, true);
    };
  }, [open, collapsed, ref]);

  const pick = (p: Platform) => {
    setOpen(false);
    setPlatform(p);
  };

  const Chevron = open ? ChevronUp : ChevronDown;
  return (
    <div ref={ref} className={cn("relative shrink-0 mb-6", collapsed ? "w-12" : "w-full")}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={collapsed ? `Platform: ${name}` : undefined}
        title={collapsed ? name : undefined}
        className={cn(
          "relative flex items-center gap-3 h-12 rounded-xl bg-nav-surface hover:bg-nav-hover transition-colors",
          collapsed ? "w-12 justify-center" : "w-full px-4",
        )}
      >
        <PlatformLogo platform={shown} />
        {!collapsed && (
          <>
            <span className="flex-1 text-left text-[16px] font-medium text-nav-fg-active">{name}</span>
            {anyUnread && <span data-testid="platform-unread-dot" aria-hidden className="w-2 h-2 rounded-full bg-pink" />}
            <Chevron aria-hidden className="w-5 h-5 text-nav-fg" />
          </>
        )}
        {collapsed && anyUnread && (
          <span data-testid="platform-unread-dot" aria-hidden className="absolute top-1.5 right-1.5 w-2 h-2 rounded-full bg-pink" />
        )}
      </button>
      {open && pos && createPortal(
        <div
          ref={menuRef}
          role="menu"
          aria-label="Platform"
          style={{ top: pos.top, left: pos.left, width: pos.width }}
          className={cn(
            "fixed z-50 flex flex-col gap-1 p-2 rounded-lg border border-nav-surface bg-chrome shadow-lg",
            collapsed && "w-56",
          )}
        >
          {PLATFORMS.map(({ key: p }) => (
            <button
              key={p}
              type="button"
              role="menuitemradio"
              aria-checked={p === shown}
              onClick={() => pick(p)}
              className={cn(ROW, rowTone(p === shown))}
            >
              <Check aria-hidden className={cn("w-4 h-4 shrink-0", p !== shown && "invisible")} />
              <PlatformLogo platform={p} className="w-6 h-6" />
              <span className="flex-1 text-left">{PLATFORM_NAME[p]}</span>
              {unread[p].count > 0 && (
                <span
                  aria-label={`${unread[p].count} unread`}
                  className="min-w-5 h-5 px-1.5 rounded-full bg-pink text-white text-[12px] leading-5 text-center"
                >
                  {rosterUnreadText(unread[p].count)}
                </span>
              )}
            </button>
          ))}
          <ComingSoonRow name={MYM.name} logo={MYM.logo} />
        </div>,
        document.body,
      )}
    </div>
  );
}
