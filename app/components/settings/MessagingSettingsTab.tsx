"use client";


import { useEffect, useEffectEvent, useState } from "react";
import Link from "next/link";
import { BellOff, Languages } from "lucide-react";

import { usePpvLevels } from "@/lib/appliedSettings";
import { useSettingsBlob } from "@/lib/settingsBlob";
import { BlobNotes, Card, FieldInput, SettingsPanel, Switch } from "@/components/settings/SettingsPanel";

type MessagingBlob = {
  ai_translation: boolean;
  auto_mute_never_buyers: boolean;
  auto_mute_min_ppvs: number;
  prompt?: string;
};
const DEFAULTS: MessagingBlob = { ai_translation: true, auto_mute_never_buyers: true, auto_mute_min_ppvs: 50 };
type Section = "translation" | "mute";

const AI_TRANSLATION = "Enable AI translation in Messages Pro for employees in your organization";
const AUTO_MUTE = "Auto-mute fans who never buy";
const MIN_PPVS = "Manual PPVs with no purchase or tip before auto-mute";
const HELP = "ml-8 text-[length:var(--if-fs-sm)] leading-5 text-[var(--if-fg-2)]";
const LINK = "text-[var(--if-accent)] hover:underline underline-offset-2";
const ALERT = "ml-8 mt-2 text-[length:var(--if-fs-sm)] text-[var(--if-danger)]";
const NUMBER = "w-20 px-2 [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none";

export default function MessagingSettingsTab() {
  const blob = useSettingsBlob<MessagingBlob>("messaging", DEFAULTS);
  const error = blob.save.error;
  const [errorAt, setErrorAt] = useState<Section>("translation");
  const editable = blob.loaded && !blob.save.saving;
  const minPpvs = blob.value.auto_mute_min_ppvs;
  const ppvLevels = usePpvLevels(null);

  const save = (section: Section, patch: Partial<MessagingBlob>) => {
    setErrorAt(section);
    blob.set(patch);
    // undefined: JSON drops the retired `prompt` key, which the relay would refuse if a stored legacy value is over its limit.
    blob.commit({ ...patch, prompt: undefined });
  };
  const saveMin = (el: HTMLInputElement) => {
    const raw = el.value.trim();
    const n = Number(raw);
    if (raw === "" || Number.isNaN(n) || n === minPpvs) {
      el.value = String(minPpvs);
      return;
    }
    save("mute", { auto_mute_min_ppvs: n });
  };
  const dropChange = useEffectEvent(() => blob.reset());
  useEffect(() => {
    if (error) dropChange();
  }, [error]);

  const alert = (section: Section) =>
    error && errorAt === section && <p role="alert" className={ALERT}>{error}</p>;

  return (
    <SettingsPanel title="Messaging settings">
      <BlobNotes className="mb-4" note={blob.save.gateNote} q={blob.query} />
      <div className="flex flex-col gap-6">
        <Card
          title="AI translation"
          icon={<Languages size={20} aria-hidden />}
          control={
            <Switch
              checked={blob.value.ai_translation}
              label={AI_TRANSLATION}
              onChange={editable ? (on) => save("translation", { ai_translation: on }) : undefined}
            />
          }
        >
          <p className={HELP}>
            Lets employees translate chats in{" "}
            <Link href="/messages-pro" className={LINK}>Messages Pro</Link>. Auto-translate also needs the Creator&apos;s
            Translation on in <Link href="/creators" className={LINK}>Manage creators</Link>.
          </p>
          {alert("translation")}
        </Card>
        {ppvLevels && <Card
          title={AUTO_MUTE}
          icon={<BellOff size={20} aria-hidden />}
          control={
            <Switch
              checked={blob.value.auto_mute_never_buyers}
              label={AUTO_MUTE}
              onChange={editable ? (on) => save("mute", { auto_mute_never_buyers: on }) : undefined}
            />
          }
        >
          <p className={HELP}>
            Mutes the chat on OnlyFans once a fan got this many manual PPVs and never bought or tipped.
          </p>
          <label className={`${HELP} mt-2 flex flex-wrap items-center gap-2`}>
            <span>After</span>
            <FieldInput
              key={`${minPpvs}:${error ?? ""}`}
              type="number"
              inputMode="numeric"
              min={10}
              max={1000}
              step={1}
              aria-label={MIN_PPVS}
              data-testid="auto-mute-min-ppvs"
              defaultValue={minPpvs}
              disabled={!editable || !blob.value.auto_mute_never_buyers}
              onBlur={(e) => saveMin(e.currentTarget)}
              onKeyDown={(e) => {
                if (e.key === "Enter") e.currentTarget.blur();
              }}
              className={NUMBER}
            />
            <span>manual PPVs with no purchase or tip</span>
          </label>
          {alert("mute")}
        </Card>}
      </div>
    </SettingsPanel>
  );
}
