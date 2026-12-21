import { buildAddPayload, buildRemovePayload, type MediaMove, type VaultWrites } from "@/components/fanvue-manager/vaultWritesForm";

export const writable = (album: { type: string } | null | undefined): boolean => album?.type === "custom";

export function buildMove(s: VaultWrites, from: { type: string } | null): MediaMove | null {
  const add = buildAddPayload(s);
  if (!add) return null;
  return { add, remove: writable(from) ? buildRemovePayload(s) : null };
}
