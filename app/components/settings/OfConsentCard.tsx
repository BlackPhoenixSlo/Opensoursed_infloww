"use client";

import { TriangleAlert } from "lucide-react";

import { useAccountCan } from "@/hooks/useAccountRow";
import { useOfConsent, useSetOfConsent } from "@/hooks/useOfConsent";
import { localWhen } from "@/lib/format";

export function OfConsentCard({ accountId }: { accountId: string }) {
  if (useAccountCan(accountId, "accept_consent") !== true) return null;
  return <ConsentControls accountId={accountId} />;
}

function ConsentControls({ accountId }: { accountId: string }) {
  const q = useOfConsent(accountId);
  const setM = useSetOfConsent();
  const d = q.data;
  if (q.isError) {
    return (
      <p role="alert" className="rounded-lg border border-err/30 bg-err/10 p-3 text-xs text-err">
        Could not load OnlyFans consent setting: {q.error.message}
      </p>
    );
  }
  if (!d) return null;
  const ch = d.changed;
  return (
    <div data-testid="consent-card" className="rounded-lg border border-border p-3 space-y-1 text-sm">
      {d.required && (
        <p data-testid="consent-warn" role="alert"
          className="flex items-start gap-1.5 text-xs font-medium text-warn">
          <TriangleAlert aria-hidden className="mt-px w-3.5 h-3.5 shrink-0" />
          OnlyFans is rejecting media sends: consent form needed
        </p>
      )}
      <label className="flex items-start gap-2 font-medium text-fg">
        <input type="checkbox" data-testid="consent-box" className="mt-0.5 shrink-0"
          checked={d.auto_accept} disabled={setM.isPending}
          onChange={(e) => setM.mutate({ accountId, autoAccept: e.target.checked })} />
        Auto-accept OnlyFans consent
      </label>
      <p className="text-xs text-fg-dim">
        On by default. Without it OnlyFans can reject media sends with &quot;Consent not accepted&quot;
        under state consent rules (e.g. North Carolina, Alabama).
      </p>
      <p className="text-xs text-fg-dim">
        Creator must have signed OF&apos;s consent form (onlyfans.com/my/consent-form). When on, we
        confirm consent on each media send for them.
      </p>
      {ch && (
        <p data-testid="consent-who" className="text-xs text-fg-dim">
          {ch.enabled ? "Turned on" : "Turned off"} by {ch.username ?? "unknown"} · {localWhen(ch.at)}
        </p>
      )}
      {setM.error && <p className="text-xs text-err">{setM.error.message}</p>}
    </div>
  );
}
