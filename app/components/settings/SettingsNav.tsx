"use client";


import { useEffect, useRef } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";

import { useUser } from "@/contexts/UserContext";
import { useIsChatterOnly } from "@/components/shell/useIsChatterOnly";
import { PHONE } from "@/hooks/useIsDesktop";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { useLeftCreatorSalesEnabled } from "@/lib/appliedSettings";
import { enqueueIdlePreload, prefetchRouteFull, routePreloadTask } from "@/lib/idlePreload";
import { SETTINGS_TABS, visibleLinks, type NavLink } from "@/lib/nav";
import { cn } from "@/lib/utils";
import { IfSelect } from "@/components/ui/infloww";

export default function SettingsNav() {
  const pathname = usePathname();
  const router = useRouter();
  const navRef = useRef<HTMLElement>(null);
  const { user } = useUser();
  const salesArchiveEnabled = useLeftCreatorSalesEnabled();
  useEffect(() => {
    const active = navRef.current?.querySelector<HTMLElement>('[aria-current="page"]');
    if (typeof active?.scrollIntoView === "function") active.scrollIntoView({ block: "nearest" });
  }, [pathname]);
  const tabs = visibleLinks(SETTINGS_TABS, {
    chatterOnly: useIsChatterOnly(),
    grantedPages: null,
    master: user?.is_admin === true,
  }).filter((t) => t.href !== "/settings/backup" || salesArchiveEnabled);

  const phone = useMediaQuery(PHONE);
  const others = tabs.filter((t) => t.href !== pathname).map((t) => t.href).join(" ");
  useEffect(() => {
    if (!phone || !others) return;
    return enqueueIdlePreload(others.split(" ").map((href) => routePreloadTask((h) => prefetchRouteFull(router, h), href)));
  }, [phone, others, router]);

  const item = (t: NavLink) => {
    const active = pathname === t.href;
    const Icon = t.icon;
    return (
      <Link
        key={t.href}
        href={t.href}
        data-settings="tab"
        aria-current={active ? "page" : undefined}
        onPointerEnter={() => { if (!active) prefetchRouteFull(router, t.href); }}
        onFocus={() => { if (!active) prefetchRouteFull(router, t.href); }}
        className={cn(
          "shrink-0 whitespace-nowrap flex items-center transition-colors",
          "h-[var(--if-tab-h)] px-[var(--if-row-px)] gap-[var(--if-row-px)] text-[length:var(--if-fs-lg)]",
          active
            ? "bg-[var(--if-accent-bg)] text-[var(--if-accent)]"
            : "text-[var(--if-fg-3)] [html[data-theme=light]_&]:text-[var(--if-fg-2)] hover:text-[var(--if-fg)] [html[data-theme=light]_&]:hover:text-[var(--if-fg)]",
        )}
      >
        {Icon && <Icon aria-hidden strokeWidth={1.5} className="w-5 h-5 shrink-0" />}
        <span className="truncate">{t.label}</span>
      </Link>
    );
  };

  const current = tabs.find((t) => t.href === pathname)?.href ?? null;
  return (
    <>
      <IfSelect
        aria-label="Settings tab"
        className="md:hidden w-full"
        value={current}
        placeholder="Choose a tab"
        options={tabs.map((t) => ({ value: t.href, label: t.label }))}
        onChange={(href) => router.push(href)}
      />
      <nav
        ref={navRef}
        data-settings="tab-list"
        className="hidden md:flex md:flex-col md:overflow-x-hidden md:overflow-y-auto no-scrollbar md:h-full md:w-1/4 @min-[1200px]:w-[18.75%] md:shrink-0 md:bg-[var(--if-list-bg)]"
      >
        {tabs.map(item)}
      </nav>
    </>
  );
}
