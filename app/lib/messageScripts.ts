import type { SavedReplyDraft } from "@/hooks/useSavedReplies";
import type { FanVaultEntry } from "@/hooks/useFanVaultHistory";
import type { PickedTemplate } from "@/components/chat/pickedTemplate";
import type { OFMedia, OFMessage } from "@/lib/relay";
import { vaultFilesFromChat } from "@/lib/vaultFiles";
import { giphyUrl } from "@/lib/ofMedia";
import { hasOfFormatting, ofPlainText, ofText } from "@/lib/ofRichText";
import { fanIdFromParam, mediaVaultId } from "@/lib/fanId";

export function scriptDraftFromMessage(msg: OFMessage): SavedReplyDraft {
  const price = msg.price && msg.price > 0 ? msg.price : 0;
    // free previews lead since the composer reads the first previews.length tiles as the free ones
  const previewSet = new Set((price > 0 ? msg.previews ?? [] : []).map(String));
  const isPreview = (m: OFMedia) => previewSet.has(String(m.id));
  const toDraft = (m: OFMedia) => {
    const id = fanIdFromParam(String(mediaVaultId(m)));
    return id == null ? [] : [{ id: id as number, type: m.type, files: vaultFilesFromChat(m.files) }];
  };
  const media = msg.media ?? [];
  const free = media.filter(isPreview).flatMap(toDraft);
  const raw = msg.text ?? "";
  const plain = ofPlainText(raw);
  const text = hasOfFormatting(raw) ? ofText(raw) : plain;
  return {
    title: plain.split("\n")[0].slice(0, 40) || null,
    text,
    price,
    lockedText: price > 0 && !!msg.lockedText,
    media: [...free, ...media.filter((m) => !isPreview(m)).flatMap(toDraft)],
    previews: free.map((m) => m.id),
    gifId: msg.giphyId ?? null,
    gifUrl: msg.giphyId ? giphyUrl(msg.giphyId) : null,
  };
}

export function scriptDraftHasContent(msg: OFMessage): boolean {
  const d = scriptDraftFromMessage(msg);
  return !!d.text || !!d.media?.length || !!d.gifId;
}

export function scriptPickWarning(
  t: PickedTemplate,
  byMedia: Record<string, FanVaultEntry> | undefined,
  { onlyIfAllBought = false }: { onlyIfAllBought?: boolean } = {},
): string | null {
  const owned = byMedia ? t.media.filter((m) => byMedia[String(m.id)]?.was_purchased).length : 0;
  const bought = onlyIfAllBought && owned < t.media.length ? 0 : owned;
  const deleted = t.removedMediaIds?.length ?? 0;
  if (!bought && !deleted) return null;
  const lines = ["Use script?"];
  if (bought) {
    lines.push(bought === t.media.length
      ? "This fan already bought the media in this script."
      : `This fan already bought ${bought} of the ${t.media.length} media in this script.`);
  }
  if (deleted) lines.push("One or more of the media files in this script have been deleted from the vault.");
  return lines.join("\n\n");
}
