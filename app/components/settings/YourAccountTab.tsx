"use client";


import { Camera } from "lucide-react";
import { useRef, useState } from "react";

import { useUser } from "@/contexts/UserContext";
import { avatarDataUrl } from "@/lib/creatorProfiles";
import { useSettingsBlob } from "@/lib/settingsBlob";
import {
  BlobNotes, Field, FieldInput, NotAppliedYet, Section, SettingsPanel,
} from "@/components/settings/SettingsPanel";
import { SaveRow } from "@/components/settings/StickySaveBar";

type AccountSettings = { agency_name: string; agency_picture?: string; personal_picture?: string; telegram_username?: string };
const DEFAULTS: AccountSettings = { agency_name: "" };

function initials(text: string): string {
  const words = text.trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "?";
  return words.slice(0, 2).map((w) => w[0]).join("").toUpperCase();
}

function Picture({ label, text, src, upload }: {
  label: string;
  text: string;
  src?: string;
  upload: { onPick: (dataUrl: string) => void; onError: (message: string) => void };
}) {
  const file = useRef<HTMLInputElement>(null);
  return (
    <div className="group relative w-[140px] h-[140px] rounded-[8px] overflow-hidden">
      <div
        role="img"
        aria-label={`${label} picture`}
        className="w-full h-full grid place-items-center bg-[var(--if-accent-bg)] text-accent-fg text-[40px] font-[var(--if-fw-title)]"
      >
        {src ? <img src={src} alt="" className="w-full h-full object-cover" /> : initials(text)}
      </div>
      <button
        type="button"
        aria-label={`Upload ${label} picture`}
        onClick={() => file.current?.click()}
        className="absolute inset-0 grid place-items-center bg-black/40 text-white opacity-0 group-hover:opacity-100 focus-visible:opacity-100 [@media(hover:none)]:opacity-100 [@media(hover:none)]:inset-auto [@media(hover:none)]:bottom-2 [@media(hover:none)]:right-2 [@media(hover:none)]:size-9 [@media(hover:none)]:rounded-full [@media(hover:none)]:bg-black/65"
      >
        <Camera aria-hidden size={24} />
      </button>
      <input
        ref={file} type="file" accept="image/*" hidden aria-label={`${label} picture file`}
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) void avatarDataUrl(f, 96).then(upload.onPick).catch(() => upload.onError("not an image"));
          e.target.value = "";
        }}
      />
    </div>
  );
}

export default function YourAccountTab() {
  const username = useUser().user?.username ?? "";
  const blob = useSettingsBlob<AccountSettings>("account", DEFAULTS);
  const agencyName = blob.value.agency_name;
  const [pictureError, setPictureError] = useState<string | null>(null);

  return (
    <SettingsPanel title="Your Account" actions={<SaveRow {...blob.save} gateNote={null} look="settings" />}>
      <Section title="Personal">
        <Field label="Picture">
          <Picture
            label="Personal"
            text={username}
            src={blob.value.personal_picture}
            upload={{
              onPick: (personal_picture) => { setPictureError(null); blob.set({ personal_picture }); },
              onError: setPictureError,
            }}
          />
        </Field>
        <Field label="Username" htmlFor="account-username">
          <FieldInput id="account-username" readOnly value={username} />
        </Field>
        <Field label="Telegram username (recommended)" htmlFor="account-telegram">
          <FieldInput
            id="account-telegram"
            maxLength={32}
            placeholder="@username"
            value={blob.value.telegram_username ?? ""}
            onChange={(e) => blob.set({ telegram_username: e.target.value })}
          />
        </Field>
      </Section>
      <Section title="Agency info">
        <Field label="Picture">
          <Picture
            label="Agency"
            text={agencyName || username}
            src={blob.value.agency_picture}
            upload={{
              onPick: (agency_picture) => { setPictureError(null); blob.set({ agency_picture }); },
              onError: setPictureError,
            }}
          />
          {pictureError && <p role="alert" className="mt-1 text-[length:var(--if-fs-sm)] text-err">{pictureError}</p>}
        </Field>
        <Field label="Agency Name" htmlFor="account-agency-name">
          <FieldInput
            id="account-agency-name"
            value={agencyName}
            onChange={(e) => blob.set({ agency_name: e.target.value })}
          />
        </Field>
      </Section>
      <div className="flex flex-col gap-3">
        <NotAppliedYet fields={["Agency Name"]} />
        <BlobNotes note={blob.save.gateNote} q={blob.query} />
      </div>
    </SettingsPanel>
  );
}
