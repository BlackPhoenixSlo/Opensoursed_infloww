"use client";

import { User } from "lucide-react";
import { useState } from "react";

import { HB_DIM } from "@/components/setup/creatorFlowUi";
import { textAvatar } from "@/lib/ofMirrorAvatar";
import { cn } from "@/lib/utils";

export function AccountChip({ accountId, name, username, avatar, sub }: {
  accountId: string; name?: string | null; username?: string | null; avatar?: string | null;
  sub?: string;
}) {
  const [broken, setBroken] = useState(false);
  const letters = textAvatar((name || username || "").trim());
  const handle = sub ?? (username ? `@${username}` : null);
  const named = !!(name || username);
  return (
    <div className="flex items-center gap-3">
      {avatar && !broken
        ? <img src={avatar} alt="" onError={() => setBroken(true)} className="h-10 w-10 shrink-0 rounded-full object-cover" />
        : (
          <span aria-hidden className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-white/[.09] text-sm font-medium">
            {letters || <User className="h-5 w-5 text-muted" />}
          </span>
        )}
      <span className="min-w-0">
        <span className="block truncate text-sm font-medium">{name || username || accountId}</span>
        {(handle || named) && (
          <span className={cn("block truncate text-xs", HB_DIM)}>
            {handle && <span>{handle}</span>}
            {handle && named && " · "}
            {named && <span>ID {accountId}</span>}
          </span>
        )}
      </span>
    </div>
  );
}
