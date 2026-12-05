"use client";

import { NotAvailable } from "@/components/shell/NotAvailable";
import { useFlags } from "@/components/shell/useFlags";
import { IfCreatorSelect, useSetCreatorParam } from "@/components/ui/infloww";
import { TableSkeleton } from "@/components/ui/Skeleton";
import { useMirrorPick } from "@/lib/mirrorPick";

export function PrivacyMirrorChrome({ label, children }: { label: string; children: React.ReactNode }) {
  const flags = useFlags();
  if (!flags) return <div className="p-4"><TableSkeleton rows={6} /></div>;
  if (!flags.privacy_manager) return <NotAvailable label="Privacy Manager" />;
  return <Chrome label={label}>{children}</Chrome>;
}

function Chrome({ label, children }: { label: string; children: React.ReactNode }) {
  const { live, pick, shown } = useMirrorPick("privacy");
  const pickCreator = useSetCreatorParam();
  return (
    <div className="flex flex-col" data-testid="privacy-mirror-chrome">
      <div className="h-12 shrink-0 flex items-center gap-4 px-6 border-b border-border box-border">
        <h1 className="text-base font-medium text-fg truncate">{label}</h1>
        {live.length > 0 && <IfCreatorSelect accounts={live} value={shown} onChange={pickCreator} searchable />}
        {pick.kind === "none" && (
          <span className="ml-auto truncate text-xs text-fg-dim" data-testid="privacy-no-creator-hint">
            No privacy.com.br creator linked yet
          </span>
        )}
      </div>
      <div style={{ ["--shell-top" as string]: "calc(var(--chrome-top) + 48px)" }}>{children}</div>
    </div>
  );
}
