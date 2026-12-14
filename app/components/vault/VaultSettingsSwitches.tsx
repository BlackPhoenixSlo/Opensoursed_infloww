"use client";


import { useMutation, useQueryClient } from "@tanstack/react-query";

import { IfSwitch } from "@/components/ui/infloww";
import { setVaultSetting, useVaultSettings, type VaultSettings } from "@/hooks/useVaultSettings";

const ROWS: { key: keyof VaultSettings; label: string; help: string }[] = [
  {
    key: "folder_price_final",
    label: "Folder price is final",
    help: "Full AI Chat sells media from a priced folder at exactly the saved price: no AI pricing, no tease price, no haggling. Off: the AI decides the price.",
  },
  {
    key: "standard_folders",
    label: "Standard folders",
    help: "Sorts described media into a fixed list of categories. Media in Needs Review is not sold until you file it.",
  },
  {
    key: "hide_standard_folders",
    label: "Show only original folders",
    help: "Uses the creator’s OnlyFans folders. Describe adds searchable details without filing media.",
  },
  {
    key: "solo_sequences",
    label: "Sequences: solo only",
    help: "Fill never puts partner (BG/GG) content into Sequences.",
  },
];

export default function VaultSettingsSwitches({ accountId }: { accountId: string }) {
  const qc = useQueryClient();
  const settings = useVaultSettings(accountId);
  const save = useMutation({
    mutationFn: ({ key, value }: { key: keyof VaultSettings; value: boolean }) =>
      setVaultSetting(qc, accountId, { [key]: value }),
  });
  if (!settings.data) return null;
  const data = settings.data;
  const saving = save.isPending ? save.variables.key : null;
  return (
    <section data-testid="vault-settings-switches" className="space-y-3 border-t border-border pt-3">
      {ROWS.map((row) => (
        <div key={row.key} className="space-y-1">
          <IfSwitch
            checked={data[row.key]}
            loading={saving === row.key}
            disabled={saving !== null}
            onChange={(value) => save.mutate({ key: row.key, value })}
            label={data.hide_standard_folders && row.key === "standard_folders" ? "Review hold for automatic sales" : row.label}
          />
          <p className="text-xs text-fg-dim">{data.hide_standard_folders && row.key === "standard_folders"
            ? "Keeps media marked Needs Review out of automatic offers." : row.help}</p>
        </div>
      ))}
      {save.isError && <p role="alert" className="text-xs text-err">Couldn&apos;t save. Try again.</p>}
    </section>
  );
}
