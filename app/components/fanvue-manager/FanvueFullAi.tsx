"use client";

import Link from "next/link";

import { MODE_LABEL } from "@/components/automations/FullAiModeControl";
import { DeniedPagePanel } from "@/components/shell/DeniedPage";
import { useFlags } from "@/components/shell/useFlags";
import { useGrantedPages } from "@/components/shell/useGrantedPages";
import { useIsChatterOnly } from "@/components/shell/useIsChatterOnly";
import { IfCard } from "@/components/ui/infloww";
import { Skeleton } from "@/components/ui/Skeleton";
import { useFullAiMode } from "@/hooks/useFullAiMode";
import { withCreator } from "@/lib/creatorHref";
import { AUTOMATION_PAGES, findNavLink, visibleLinks, type NavLink } from "@/lib/nav";
import { useManagerControl } from "@/lib/useManagerControl";

import { useFanvueCreator } from "./fanvueCreator";
import { ReadFrame } from "./ReadFrame";

const FULL_AI = "/full-ai-chatter";
type PageHref = (typeof AUTOMATION_PAGES)[number];

function useAutomationLinks(): (NavLink & { href: PageHref })[] {
  const filter = { chatterOnly: useIsChatterOnly(), grantedPages: useGrantedPages(), flags: useFlags() };
  const links = AUTOMATION_PAGES.flatMap((href) => {
    const l = findNavLink(href);
    return l ? [{ ...l, href }] : [];
  });
  return visibleLinks(links, filter) as (NavLink & { href: PageHref })[];
}

export function FullAiCard({ badge = true }: { badge?: boolean }) {
  const links = useAutomationLinks();
  if (links.length === 0) return null;
  return (
    <IfCard title="Full AI and automations" className="lg:col-span-2">
      {badge && links.some((l) => l.href === FULL_AI) && <ModeBadge />}
      <ul className="mt-3 flex flex-wrap gap-2">
        {links.map((l) => <AutomationLink key={l.href} href={l.href} label={l.label} />)}
      </ul>
    </IfCard>
  );
}

function ModeBadge() {
  const { accountId } = useFanvueCreator();
  const q = useFullAiMode(accountId);
  const control = useManagerControl("/home#full-ai-mode");
  if (!control) return null;
  return (
    <div className="mt-4 flex items-center gap-2 text-[14px] text-fg-dim">
      <span>Full AI mode</span>
      <ReadFrame query={q} failed="Couldn't load the Full AI mode."
        skeleton={<Skeleton className="h-5 w-16" />}>
        {(m) => (
          <span className="rounded-full bg-bg-elev-2 px-2 text-[12px] text-fg" {...control.props}>
            {MODE_LABEL[m.mode]}
          </span>
        )}
      </ReadFrame>
    </div>
  );
}

function AutomationLink({ href, label }: { href: PageHref; label: string }) {
  const { accountId } = useFanvueCreator();
  const control = useManagerControl(`nav#${href}`);
  if (!control) return null;
  const cls = "inline-flex rounded-md border border-border px-3 py-1.5 text-[14px]";
  return (
    <li className="relative">
      {control.greyed ? (
        <span tabIndex={0} className={`${cls} text-fg-dim opacity-60`} {...control.props}>{label}</span>
      ) : (
        <Link href={withCreator(href, accountId)} className={`${cls} text-fg hover:text-accent`} {...control.props}>{label}</Link>
      )}
      {control.note}
    </li>
  );
}

export function FanvueAutomations() {
  if (useAutomationLinks().length === 0) return <DeniedPagePanel />;
  return (
    <div className="grid grid-cols-1 gap-4 p-4 lg:grid-cols-2 lg:p-6">
      <FullAiCard badge={false} />
    </div>
  );
}
