"use client";

import { UserPlus } from "lucide-react";

import { HbButton } from "@/components/ui/infloww";
import type { PlatformRow } from "@/lib/platform";

export const DESKTOP_ONLY_LINE = "The extension and keys are desktop-only. On a phone, link a creator with Browser login.";
export const ROW_LINK_TITLE = "Link creator account";

const PASTE_LINKER = { pinsAccount: true, modalSubmit: true, recovery: false };

export const LINKERS: Record<PlatformRow["relink"], { pinsAccount: boolean; modalSubmit: boolean; recovery: boolean }> = {
  browserbase: { pinsAccount: false, modalSubmit: false, recovery: true },
  fansly: PASTE_LINKER,
  fanvue: { pinsAccount: true, modalSubmit: false, recovery: false },
  privacy: PASTE_LINKER,
  loyalfans: { pinsAccount: true, modalSubmit: false, recovery: false },
};

export const profileLine = (row: PlatformRow | undefined, username: string | null | undefined): string | undefined =>
  row?.profileHost && username ? `${row.profileHost}/${username}` : undefined;

export const SECTIONS = {
  paste: { id: "add-creator-paste-curl", name: "Extension", platform: "onlyfans", method: "extension" },
  browserbase: { id: "add-creator-browserbase", name: "Browserbase login", platform: "onlyfans", method: "browser" },
  fansly: { id: "add-creator-fansly", name: "Fansly paste session", platform: "fansly", method: "extension" },
  fanslyBrowser: { id: "add-creator-fansly-browser", name: "Fansly browser login", platform: "fansly", method: "browser" },
  fanvue: { id: "add-creator-fanvue", name: "Fanvue consent", platform: "fanvue", method: "consent" },
  privacy: { id: "add-creator-privacy", name: "privacy.com.br paste session", platform: "privacy", method: "extension" },
  privacyBrowser: {
    id: "add-creator-privacy-browser", name: "privacy.com.br browser login", platform: "privacy", method: "browser",
  },
  loyalfans: { id: "add-creator-loyalfans", name: "LoyalFans browser login", platform: "loyalfans", method: "browser" },
} as const;

export type SectionKey = keyof typeof SECTIONS;

export const relinkSection = (platform: string | null): SectionKey | undefined =>
  platform === "browserbase" ? platform
    : (Object.keys(SECTIONS) as SectionKey[]).find((k) => SECTIONS[k].platform === platform && SECTIONS[k].method === "browser");

export function AddCreatorButton({ onClick }: { onClick: () => void }) {
  return <HbButton size="lg" icon={UserPlus} onClick={onClick} className="px-3">Add creator</HbButton>;
}
