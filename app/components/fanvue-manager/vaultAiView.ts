import type { Tile } from "@/components/vault/vaultManageActions";

export type AiReading = NonNullable<Tile["_ai"]>;

export type VaultAiView = { open: number | null; playing: boolean };

export type VaultAiAction =
  | { type: "open"; id: number }
  | { type: "close" }
  | { type: "escape" }
  | { type: "expand" }
  | { type: "closePlayer" };

export const INITIAL_VAULT_AI_VIEW: VaultAiView = { open: null, playing: false };

export function vaultAiViewReducer(s: VaultAiView, a: VaultAiAction): VaultAiView {
  switch (a.type) {
    case "open": return { open: a.id, playing: false };
    case "close": return { open: null, playing: false };
    case "escape": return s.playing ? { ...s, playing: false } : { ...s, open: null };
    case "expand": return s.open === null ? s : { ...s, playing: true };
    case "closePlayer": return { ...s, playing: false };
  }
}

export function aiSummary(ai: AiReading | undefined): { text: string | null; tags: string[] } {
  const str = (v: unknown) => (typeof v === "string" && v.trim() ? v.trim() : null);
  const tags = Array.isArray(ai?.tags) ? ai.tags.filter((t): t is string => typeof t === "string" && !!t.trim()) : [];
  return { text: str(ai?.description) ?? str(ai?.video_description), tags };
}
