"use client";

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";

import { DeniedPagePanel } from "@/components/shell/DeniedPage";
import { NotAvailable } from "@/components/shell/NotAvailable";
import { useFlags } from "@/components/shell/useFlags";
import { useGrantedPages } from "@/components/shell/useGrantedPages";
import { useIsChatterOnly } from "@/components/shell/useIsChatterOnly";
import type { FeatureFlag } from "@/lib/appliedSettings";
import { withCreator } from "@/lib/creatorHref";
import type { NavFilter } from "@/lib/nav";

type Props = { label: string; flag: FeatureFlag; first: (f: NavFilter) => string | null };

export function ManagerLanding(props: Props) {
  return (
    <Suspense fallback={null}>
      <Landing {...props} />
    </Suspense>
  );
}

function Landing({ label, flag, first }: Props) {
  const router = useRouter();
  const creator = useSearchParams()?.get("creator") ?? null;
  const flags = useFlags();
  const chatterOnly = useIsChatterOnly();
  const grantedPages = useGrantedPages();
  const to = flags ? first({ chatterOnly, grantedPages, flags }) : null;
  useEffect(() => {
    if (to) router.replace(withCreator(to, creator));
  }, [to, creator, router]);

  if (!flags || to) return null;
  if (!flags[flag]) return <NotAvailable label={label} />;
  return <DeniedPagePanel />;
}
