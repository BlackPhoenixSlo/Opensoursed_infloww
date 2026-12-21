"use client";

import { type ReactNode, useReducer, useState } from "react";
import { ChevronDown, Plus, Wrench } from "lucide-react";

import { AccountChips } from "@/components/AccountChips";
import { addMediaShown, initialPanels, panelsReducer, type VaultProPanel, type VaultProPanels } from "@/components/growth/vaultProPanels";
import { VaultAccountProvider, useVaultAccount } from "@/components/vault/VaultAccount";
import { RAIL_CLASS, railRowClass } from "@/components/vault/VaultFolderRail";
import { VaultBrowseMemory } from "@/components/vault/VaultBrowseMemory";
import VaultManagePanel, { VAULT_GRID_CLASS, VAULT_PANES_CLASS } from "@/components/vault/VaultManagePanel";
import VaultMediaToolbar from "@/components/vault/VaultMediaToolbar";
import { VaultTour, useVaultTour, type VaultTourStep } from "@/components/vault/VaultTour";
import { useLazyModule } from "@/lib/lazyModule";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { vaultImportMod } from "@/components/vault/vaultChunks";
import { accountPlatform, copyPlatformName } from "@/lib/platform";
import { cn } from "@/lib/utils";

const NO_CREATOR = "No model accounts with a live session.";

const UPLOAD_TOUR: VaultTourStep[] = [
  {
    target: "[aria-label='Upload steps'] > li:nth-child(1) h3",
    title: "First, you’ll need to link a fan account",
    content:
      "Easily start uploading content by linking your fan account. Once you link this account, the Vault will automatically upload media files.",
  },
  {
    target: "[aria-label='Upload steps'] > li:nth-child(2) h3",
    title: "Next, choose the media you want to upload",
    content: "You can drag and drop media file(s) here or select them from your computer",
  },
  {
    target: "[aria-label='Upload steps'] > li:nth-child(3) h3",
    title: "Then, add your media details",
    content:
      "Add all necessary information to your media files, like tags, descriptions, and suggested prices. You can also batch-edit your media to make the process faster and more efficient.",
  },
];

export const sessionDroppedText = (name: string, platform: string) =>
  `${name}'s ${platform} session has dropped — nothing on this page can load until it is re-captured. ` +
  "Pick another model above to keep working.";

function PanelToggle({ open, onClick, icon, label }: { open: boolean; onClick: () => void; icon: ReactNode; label: string }) {
  return (
    <button
      type="button"
      aria-expanded={open}
      onClick={onClick}
      className={cn(
        "h-8 px-3 inline-flex items-center gap-1.5 rounded-md border text-sm transition-colors",
        open ? "border-accent text-accent bg-accent/10" : "border-border text-fg hover:border-fg-dim",
      )}
    >
      {icon}
      {label}
      <ChevronDown size={14} aria-hidden className={cn("transition-transform", open && "rotate-180")} />
    </button>
  );
}

function VaultHeader({ panels, addOpen, onToggle }: {
  panels: VaultProPanels;
  addOpen: boolean;
  onToggle: (panel: VaultProPanel) => void;
}) {
  const { accountId, account, accounts, sessionLost, setAccountId } = useVaultAccount();
  const options = account && !accounts.some((a) => a.id === account.id) ? [account, ...accounts] : accounts;
  const platform = copyPlatformName(account ? accountPlatform(account) : null);
  return (
    <header>
      <div className="flex items-center gap-2 flex-wrap">
        <h1 className="text-2xl font-semibold mr-1">Vault Pro</h1>
        <AccountChips variant="select" accountId={accountId} accounts={options} onChange={setAccountId} />
        {accountId !== null && (
          <div className="flex items-center gap-2 ml-auto">
            <PanelToggle open={addOpen} onClick={() => onToggle("addMedia")} icon={<Plus size={14} aria-hidden />} label="Add media" />
            <PanelToggle open={panels.tools} onClick={() => onToggle("tools")} icon={<Wrench size={14} aria-hidden />} label="Tools" />
          </div>
        )}
      </div>
      {sessionLost && (
        /* Don't re-adopt another account: it would remount the page and lose staged imports and selection. */
        <p className="mt-2 text-xs text-warn" title={EXTRA_LABEL}>
          {sessionDroppedText(account?.nickname || account?.id || "This model", platform)}
        </p>
      )}
    </header>
  );
}

const noop = () => {};

function VaultEmptyFrame() {
  return (
    <div className={VAULT_PANES_CLASS}>
      <aside className={RAIL_CLASS}>
        <div className={railRowClass(true)}>
          <div className="text-sm font-medium">All media</div>
          <div className="text-[11px] text-fg-dim mt-0.5">empty</div>
        </div>
        <div className="px-3 py-1.5 border-b border-border">
          <span className="text-[10px] uppercase tracking-wide text-fg-dim">Folders</span>
        </div>
      </aside>
      <section className="flex flex-1 min-h-0 min-w-0 flex-col">
        <VaultMediaToolbar
          disabled
          search=""
          onSearch={noop}
          sort="newest"
          onSort={noop}
          type="all"
          onType={noop}
          typeCounts={null}
          loadedCount={0}
          onRefresh={noop}
          onSelectAll={noop}
          selectMode={false}
          onToggleSelect={noop}
        />
        <div className={VAULT_GRID_CLASS}>
          <p title={EXTRA_LABEL} className="text-sm text-fg-dim py-10 text-center">{NO_CREATOR}</p>
        </div>
      </section>
    </div>
  );
}

function VaultProBody() {
  const { accountId, ready } = useVaultAccount();
  const importUi = useLazyModule(vaultImportMod, accountId !== null);
  const [uploadTour, closeUploadTour] = useVaultTour("uploadPageStep", accountId !== null && !!importUi);
  const [panels, dispatchPanels] = useReducer(panelsReducer, initialPanels);
  const [uploadBusy, setUploadBusy] = useState(false);
  const addOpen = addMediaShown(panels, { tour: uploadTour, uploadBusy });
  return (
    <div className="max-w-shell mx-auto p-3 sm:p-6 space-y-3 sm:space-y-5">
      <VaultHeader panels={panels} addOpen={addOpen} onToggle={(panel) => {
        if (panel === "addMedia" && uploadBusy) return;
        dispatchPanels({ type: "toggle", panel });
      }} />
      {uploadTour && <VaultTour steps={UPLOAD_TOUR} variant="guide" placement="right" onClose={closeUploadTour} />}
      {/* Keyed on the model so a switch REMOUNTS: stale selected media ids from the old model once got written into the new model's folder. Nothing mounts until the model is known (accountId is a plain string below). */}
      {accountId === null ? (
        ready ? (
          <VaultEmptyFrame />
        ) : (
          <p role="status" aria-label="Loading" className="text-sm text-fg-dim">Loading models…</p>
        )
      ) : (
        <div key={accountId} className="space-y-3 sm:space-y-5">
          {/* Hidden, not unmounted: staged files and a running import keep their state while closed. */}
          {importUi && <div hidden={!addOpen}><importUi.default onBusyChange={setUploadBusy} /></div>}
          <VaultManagePanel toolsOpen={panels.tools} />
        </div>
      )}
    </div>
  );
}

export default function VaultProPage() {
  return (
    <VaultAccountProvider>
      {/* Above the per-model key: each model's grid view survives a switch, never the other's. `sort` resets. */}
      <VaultBrowseMemory>
        <VaultProBody />
      </VaultBrowseMemory>
    </VaultAccountProvider>
  );
}
