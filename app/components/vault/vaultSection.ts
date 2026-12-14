import type { VaultSection } from "@/components/vault/vaultBrowseReducer";
import type { AiMediaSummary } from "@/hooks/useVaultCache";
import type { VaultTypeCounts } from "@/lib/relay";

export const SECTIONS: readonly { key: VaultSection; label: string }[] = [
  { key: "of", label: "OnlyFans media" },
  { key: "ai", label: "AI media" },
];

export function allRowLabel(section: VaultSection): string {
  return section === "ai" ? "All AI media" : "All media";
}

const n = (v: number) => v.toLocaleString("en-US");

export function aiMediaLine(s: AiMediaSummary | undefined): string {
  if (!s) return "Loading AI media counts…";
  const rule = `Up to ${n(s.photo_limit)} eligible photos and ${n(s.video_limit)} eligible videos, newest first.`;
  const customs = s.left_out_customs ?? 0;
  const others = s.left_out_other_person ?? 0;
  const left = customs + others > 0
    ? ` Excluded ${n(customs)} in custom folders and ${n(others)} with another person.` : "";
  if (s.total === 0) return `${rule} No eligible media.${left}`;
  const kind = (label: string, done: number, total: number) =>
    `${label} · ${n(done)} of ${n(total)} described (${n(total - done)} remaining).`;
  const progress = s.described_photos == null || s.described_videos == null
    ? `${n(s.described)} of ${n(s.total)} items described. Photo and video breakdown unavailable.`
    : `${kind("Photos", s.described_photos, s.photos)} ${kind("Videos", s.described_videos, s.videos)}`;
  return `${rule} ${progress}${left}`;
}

export function aiMediaCounts(s: AiMediaSummary | undefined): VaultTypeCounts | null {
  return s ? { photosCount: s.photos, videosCount: s.videos, gifsCount: 0, audiosCount: 0 } : null;
}
