"use client";

import Link from "next/link";

import { FanslyPosts } from "@/components/fansly-manager/FanslyPosts";
import { useGrantedPages } from "@/components/shell/useGrantedPages";
import { IfBody, ifButtonClass } from "@/components/ui/infloww";
import { deniedPage } from "@/lib/navData";

const COMPOSER = "/analytics/message-dashboard";

export function FanslyHome({ accountId }: { accountId: string }) {
  const canCompose = deniedPage(COMPOSER, useGrantedPages()) === null;
  return (
    <IfBody className="space-y-4">
      {canCompose && (
        <Link
          href={`${COMPOSER}?${new URLSearchParams({ tab: "myfeed", creator: accountId, compose: "1" })}`}
          className={ifButtonClass("primary")}
        >
          New post
        </Link>
      )}
      <FanslyPosts accountId={accountId} />
    </IfBody>
  );
}
