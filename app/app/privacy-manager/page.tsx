"use client";

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";

import { NotAvailable } from "@/components/shell/NotAvailable";
import { DeniedPagePanel } from "@/components/shell/DeniedPage";
import { useFlags } from "@/components/shell/useFlags";
import { useGrantedPages } from "@/components/shell/useGrantedPages";
import { useIsChatterOnly } from "@/components/shell/useIsChatterOnly";
import { PRIVACY_MANAGER_GROUP, visibleLinks } from "@/lib/nav";
import { withCreator } from "@/lib/mirrorFrame";

const ENTRIES = PRIVACY_MANAGER_GROUP.children;

export default function Page() {
  return (
    <Suspense fallback={null}>
      <Landing />
    </Suspense>
  );
}

function Landing() {
  const router = useRouter();
  const creator = useSearchParams()?.get("creator") ?? null;
  const flags = useFlags();
  const chatterOnly = useIsChatterOnly();
  const grantedPages = useGrantedPages();
  const to = flags ? (visibleLinks(ENTRIES, { chatterOnly, grantedPages, flags })[0]?.href ?? null) : null;
  useEffect(() => {
    if (to) router.replace(withCreator(to, creator));
  }, [to, creator, router]);

  if (!flags || to) return null;
  if (!flags.privacy_manager) return <NotAvailable label="Privacy Manager" />;
  return <DeniedPagePanel />;
}
