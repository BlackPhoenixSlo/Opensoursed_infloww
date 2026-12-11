import { hasHtml, isOfHtml, ofPlainText, ofText } from "@/lib/ofRichText";
import type { SavedReply, VaultMedia } from "@/lib/relay";

export interface PickedTemplate {
  source: "of" | "local";
  text: string;
  displayText: string;
  mediaCount: number;
  price: number;
  lockedText: boolean;
  isWelcome: boolean;
  media: VaultMedia[];
  title?: string;
  previews: number[];
  taggedUsers: number[];
  gifId?: string | null;
  gifUrl?: string | null;
  scriptId?: string | null;
  scriptStep?: number | null;
  replyId?: number;
  removedMediaIds?: number[];
}

export function fromLocal(r: SavedReply): PickedTemplate {
  return {
    source: "local",
    text: hasHtml(r.text) ? ofPlainText(r.text) : r.text,
    displayText: isOfHtml(r.text) ? r.text : ofText(r.text),
    mediaCount: r.media?.length ?? 0,
    price: r.price ?? 0,
    lockedText: !!r.locked_text,
    isWelcome: false,
    title: r.title ?? undefined,
    media: (r.media ?? []).map((m) => ({
      id: m.id,
      type: (m.type as VaultMedia["type"]) || "photo",
      files: m.files ?? null,
    })),
    previews: r.previews ?? [],
    taggedUsers: r.tagged_users ?? [],
    gifId: r.gif_id ?? null,
    gifUrl: r.gif_url ?? null,
    scriptId: r.script_id ?? null,
    scriptStep: r.script_step ?? null,
    replyId: r.id,
    removedMediaIds: r.removed_media_ids ?? [],
  };
}

export function templateMediaToVault(t: PickedTemplate): VaultMedia[] {
  return t.media;
}
