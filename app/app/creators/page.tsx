"use client";


import { Suspense, useCallback, useEffect, useRef, useState, type ComponentProps } from "react";
import { useSearchParams } from "next/navigation";

import MirrorFreshnessBanner from "@/components/setup/MirrorFreshnessBanner";
import AccountsTable from "@/components/setup/AccountsTable";
import type AddCreatorModalType from "@/components/setup/AddCreatorModal";
import {
  AddCreatorButton, DESKTOP_ONLY_LINE, relinkSection, type SectionKey,
} from "@/components/setup/addCreatorMeta";

import { addCreatorModalMod } from "@/components/setup/creatorChunks";
import { addCreatorKey } from "@/components/setup/addCreatorWizard";
import {
  takeConsentWindowMark, takeLinkContext, takePendingLinkContext, type LinkContext, type Resume,
} from "@/components/setup/fanvueConnect";
import { useExtensionProbe } from "@/components/setup/useExtensionProbe";
import { InflowwPageHeader } from "@/components/ui/infloww";
import { useUser } from "@/contexts/UserContext";
import { PHONE } from "@/hooks/useIsDesktop";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { lazyModule, useLazyModule, useLazyModuleState } from "@/lib/lazyModule";
import { EXTRA_LABEL, EXTRAS_OVERFLOW_LABEL } from "@/lib/openinflowwwwExtras";

const keysExtrasMod = lazyModule(() => import("@/components/setup/CreatorKeysExtras"));

export default function SetupPage() {
  const { user: me } = useUser();
  const isPhone = useMediaQuery(PHONE);
  const extInstalled = useExtensionProbe(!isPhone);
  const [extrasOpen, setExtrasOpen] = useState(false);
  const keysExtras = useLazyModuleState(keysExtrasMod, extrasOpen);
  const KeysExtras = keysExtras.mod?.default;
  const [adding, setAdding] = useState<Pick<ComponentProps<typeof AddCreatorModalType>, "at" | "draft" | "linkAnother" | "accountId" | "fanvueResume" | "linkContext"> | null>(null);
  const AddCreatorModal = useLazyModule(addCreatorModalMod, !!adding)?.default;
  const openAt = useCallback((at: SectionKey) => setAdding({ at }), []);
  const resumeFanvue = useCallback(
    (fanvueResume: Resume, linkContext?: LinkContext) => setAdding({ fanvueResume, linkContext }), [],
  );
  return (
    <div className="flex flex-col bg-hb-bg md:h-[calc(100dvh-var(--shell-top,3.5rem))]">
      <InflowwPageHeader title="Manage creators" actions={<AddCreatorButton onClick={() => setAdding({})} />} />
      <Suspense fallback={null}>
        <RelinkParam open={openAt} />
        <FanvueReturnParam open={resumeFanvue} />
      </Suspense>
      {adding && AddCreatorModal && (
        <AddCreatorModal
          key={addCreatorKey(adding)}
          extInstalled={extInstalled}
          onClose={() => setAdding(null)}
          at={adding.at}
          draft={adding.draft}
          linkAnother={adding.linkAnother}
          accountId={adding.accountId}
          fanvueResume={adding.fanvueResume}
          linkContext={adding.linkContext}
        />
      )}

      <AccountsTable onLink={(at, accountId) => setAdding({ at, accountId })} onAdd={(from) => setAdding(from)}>
        {me?.is_admin && <MirrorFreshnessBanner />}

        <p className="md:hidden text-sm text-fg-dim" title={EXTRA_LABEL}>{DESKTOP_ONLY_LINE}</p>

        {/* Founder only: the relay 403s the house keys for anyone else; ungated, every tenant fires a guaranteed 403. */}
        {me?.is_admin && !isPhone && (
          <details className="hidden md:block" onToggle={(e) => { if (!e.currentTarget.open) return; setExtrasOpen(true); if (keysExtras.failed) keysExtras.retry(); }}>
            <summary title={EXTRAS_OVERFLOW_LABEL} className="cursor-pointer text-[12px] text-muted">
              {EXTRAS_OVERFLOW_LABEL}
            </summary>
            {extrasOpen && KeysExtras && <KeysExtras />}
          </details>
        )}
      </AccountsTable>
    </div>
  );
}

function dropParams(...names: string[]) {
  const url = new URL(window.location.href);
  for (const n of names) url.searchParams.delete(n);
  window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
}

function RelinkParam({ open }: { open: (at: SectionKey) => void }) {
  const at = useSearchParams().get("relink");
  useEffect(() => {
    if (at === null) return;
    dropParams("relink");
    const section = relinkSection(at);
    if (section) open(section);
  }, [at, open]);
  return null;
}

function FanvueReturnParam({ open }: { open: (resume: Resume, context?: LinkContext) => void }) {
  const params = useSearchParams();
  const linkId = params.get("fanvue_link");
  const error = params.get("fanvue_link_error");
  const read = useRef<string | null>(null);
  useEffect(() => {
    const key = `${linkId}|${error}`;
    if ((linkId === null && error === null) || read.current === key) return;
    read.current = key;
    dropParams("fanvue_link", "fanvue_link_error");
    const popup = takeConsentWindowMark();
    const context = linkId ? takeLinkContext(linkId) : popup ? undefined : takePendingLinkContext();
    if (popup && !context) {
      window.close();
      if (window.closed) return;
    }
    open(linkId ? { linkId } : { error: error || "expired" }, context);
  }, [linkId, error, open]);
  return null;
}
