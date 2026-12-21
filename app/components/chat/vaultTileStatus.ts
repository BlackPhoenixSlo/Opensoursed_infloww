import type { FanVaultEntry } from "@/hooks/useFanVaultHistory";
import { fmtCents, fmtPrice, money } from "@/lib/format";
import type { VaultMedia } from "@/lib/relay";

export type TileStatus = "unlocked" | "free" | "locked" | "on-wall";
export type WallState = "free" | "priced" | null;

const cur = (e: FanVaultEntry) => (e.currency === undefined ? "USD" : e.currency);
export const paidText = (e: FanVaultEntry): string => money(e.total_paid_cents, cur(e), fmtCents);
export const askText = (e: FanVaultEntry): string => money(e.last_price_cents, cur(e), fmtPrice);

export function resolveStatus(entry: FanVaultEntry | undefined, onWall: boolean): TileStatus | null {
  // Unlocked dominates: a chatter must not resell paid content.
  if (entry?.was_purchased) return "unlocked";
  if (entry) {
    return entry.last_price_cents > 0 ? "locked" : "free";
  }
  if (onWall) return "on-wall";
  return null;
}

export function wallStateOf(wall: { set: ReadonlySet<number>; priceById: ReadonlyMap<number, number> }, id: number): WallState {
  if (!wall.set.has(id)) return null;
  return wall.priceById.has(id) ? "priced" : "free";
}

const wallTag = (wall: WallState) => (wall === "free" ? "on wall (free)" : "on wall");

export function describeTile(m: VaultMedia, entry: FanVaultEntry, wall: WallState): string {
  const base = `${m.type} · ${m.id}`;
  const wallNote = wall ? ` · also ${wallTag(wall)}` : "";
  if (entry.was_purchased) {
    const paid = entry.total_paid_cents > 0
      ? ` (${paidText(entry)})`
      : "";
    return `${base} · UNLOCKED (fan paid)${paid}${wallNote}`;
  }
  const kind = entry.last_price_cents > 0
    ? `locked · sent at ${askText(entry)}`
    : "sent free";
  return `${base} · ${kind} (${entry.send_count}×)${wallNote}`;
}

export function tileGreyed(entry: FanVaultEntry | undefined, wall: WallState): boolean {
  const status = resolveStatus(entry, wall !== null);
  return status === "unlocked" || status === "free" || wall === "free";
}

export function tileTitle(m: VaultMedia, entry: FanVaultEntry | undefined, wall: WallState): string | null {
  if (entry) return describeTile(m, entry, wall);
  if (wall) return `${m.type} · ${m.id} · ${wallTag(wall)}`;
  return null;
}
