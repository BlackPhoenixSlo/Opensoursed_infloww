"use client";

import { NotAvailable } from "@/components/shell/NotAvailable";
import { StandInHint } from "@/components/shell/StandInHint";
import { useFlags } from "@/components/shell/useFlags";
import { IfCreatorSelect, useSetCreatorParam } from "@/components/ui/infloww";
import { TableSkeleton } from "@/components/ui/Skeleton";
import { useMirrorPick } from "@/lib/mirrorPick";

export function LoyalfansMirrorChrome({ label, children }: { label: string; children: React.ReactNode }) {
  const flags = useFlags();
  if (!flags) return <div className="p-4"><TableSkeleton rows={6} /></div>;
  if (!flags.loyalfans_manager) return <NotAvailable label="LoyalFans Manager" />;
  return <Chrome label={label}>{children}</Chrome>;
}

function Chrome({ label, children }: { label: string; children: React.ReactNode }) {
  const { failed, live, pick, shown } = useMirrorPick("loyalfans");
  const pickCreator = useSetCreatorParam();
  return (
    <div className="flex flex-col" data-testid="loyalfans-mirror-chrome">
      <div className="h-12 shrink-0 flex items-center gap-4 px-6 border-b border-border box-border">
        <h1 className="text-base font-medium text-fg truncate">{label}</h1>
        {live.length > 0 && <IfCreatorSelect accounts={live} value={shown} onChange={pickCreator} searchable />}
        {pick.kind === "none" && !failed && (
          <span className="ml-auto truncate text-xs text-fg-dim" data-testid="loyalfans-no-creator-hint">
            No LoyalFans creator linked yet
          </span>
        )}
      </div>
      <div style={{ ["--shell-top" as string]: "calc(var(--chrome-top) + 48px)" }} className="flex flex-col h-chat">
        {pick.kind === "standIn" && <StandInHint accountId={pick.accountId} testId="loyalfans-standin-hint" />}
        {pick.kind === "loading" ? <div className="p-4"><TableSkeleton rows={6} /></div> : children}
      </div>
    </div>
  );
}
