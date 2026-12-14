// @vitest-environment node
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { VAULT_CARD_GREYED } from "./vaultPickerSheet";

const APP_DIR = join(__dirname, "..", "..");

const GUARDED_FILES = [
  "components/chat/MessageMediaLightbox.tsx",
  "components/chat/MessageList.tsx",
  "components/chat/vaultPickerSheet.ts",
  "components/vault/VaultSelectionBar.tsx",
  "components/vault/VaultInternalFoldersModal.tsx",
  "components/settings/StickySaveBar.tsx",
];

describe("NMP compositor layer guard", () => {
  it("VAULT_CARD_GREYED avoids backdrop-filter GPU surfaces on grid tiles while VaultPickerTile keeps sent tiles grayscale", () => {
    expect(VAULT_CARD_GREYED).not.toMatch(/backdrop-/);
    const tileSrc = readFileSync(join(APP_DIR, "components/chat/VaultPickerTile.tsx"), "utf8");
    expect(tileSrc).toContain('greyed && "grayscale"');
  });

  it("MessageList error banner keeps an opaque error tint without backdrop-blur", () => {
    const src = readFileSync(join(APP_DIR, "components/chat/MessageList.tsx"), "utf8");
    expect(src).toContain("bg-err-panel");
    const css = readFileSync(join(APP_DIR, "app/globals.css"), "utf8");
    expect(css).toMatch(/--color-err-panel:\s*color-mix\(in srgb, var\(--color-err\) 10%, var\(--color-panel\)\)/);
    expect(src).not.toMatch(/\bbackdrop-(blur|grayscale)\b/);
  });

  it.each(GUARDED_FILES)("%s contains no gratuitous backdrop-filter layers", (rel) => {
    const src = readFileSync(join(APP_DIR, rel), "utf8");
    expect(src).not.toMatch(/\bbackdrop-(blur|grayscale)\b/);
  });
});
