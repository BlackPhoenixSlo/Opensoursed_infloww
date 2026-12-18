import type { PickedTemplate } from "@/components/chat/pickedTemplate";
import type { VaultMedia } from "@/lib/relay";
import { VAULT_PICK_MAX, readPrice } from "@/lib/sendGuards";

export interface ScriptDraft {
  text: string;
  at: readonly [number, number];
  media: VaultMedia[];
  price: string;
}

export type ScriptPick = Pick<PickedTemplate, "text" | "media" | "price">;

export type ScriptExtras = { media: VaultMedia[]; price: string };

export const SCRIPT_REPLACE_ASK = "Replace this trigger's media/price (used by every collection)?";

export function scriptInsert(d: ScriptDraft, pick: ScriptPick): {
  text: string;
  caret: number;
  fill?: ScriptExtras;
  ask?: ScriptExtras;
} {
  const clamp = (n: number) => Math.max(0, Math.min(n, d.text.length));
  const a = Math.min(clamp(d.at[0]), clamp(d.at[1]));
  const b = Math.max(clamp(d.at[0]), clamp(d.at[1]));
  const out = { text: d.text.slice(0, a) + pick.text + d.text.slice(b), caret: a + pick.text.length };
  const media = pick.media.slice(0, VAULT_PICK_MAX);
  if (!media.length && !(pick.price > 0)) return out;
  const extras = { media, price: pick.price > 0 ? String(Math.round(pick.price * 100) / 100) : "" };
  return !d.media.length && readPrice(d.price) === 0 ? { ...out, fill: extras } : { ...out, ask: extras };
}
