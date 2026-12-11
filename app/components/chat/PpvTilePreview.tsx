"use client";

import { createPortal } from "react-dom";

import ImageLightbox from "@/components/vault/ImageLightbox";
import { proxyImage } from "@/lib/mediaUrl";
import type { VaultMedia } from "@/lib/relay";
import { VaultVideoPreview } from "./VaultVideoPreview";

export function PpvTilePreview({
  media, accountId, onClose,
}: {
  media: VaultMedia;
  accountId: string | null;
  onClose: () => void;
}) {
  return createPortal(
    media.type === "video" ? (
      <VaultVideoPreview media={media} accountId={accountId} onClose={onClose} />
    ) : (
      <ImageLightbox
        accountId={accountId ?? ""}
        mediaId={media.id}
        fallbacks={enlargeFallbacks(media, accountId)}
        onClose={onClose}
      />
    ),
    document.body,
  );
}

function enlargeFallbacks(m: VaultMedia, accountId: string | null): string[] {
  const f = m.files;
  return [
    m._localPreview,
    ...[f?.full?.url, f?.preview?.url, f?.thumb?.url].map((u) => proxyImage(u, accountId, m.id)),
  ].filter((u): u is string => !!u);
}
