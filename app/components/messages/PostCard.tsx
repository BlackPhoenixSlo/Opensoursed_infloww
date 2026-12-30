"use client";


import { useState } from "react";
import { Lock } from "lucide-react";

import { IfButton } from "@/components/ui/infloww";
import { postPlainText, postThumbUrl, type OFPost } from "@/hooks/usePosts";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";

function priceLabel(price: OFPost["price"]): string | null {
  const n = typeof price === "string" ? Number(price) : price ?? 0;
  if (!Number.isFinite(n) || (n as number) <= 0) return null;
  return `$${n}`;
}

interface PostCardProps {
  post: OFPost;
  accountId: string;
  onDelete?: (postId: number) => void;
  deleting?: boolean;
  onEdit?: (post: OFPost) => void;
  editOff?: string | null;
  onTogglePin?: (post: OFPost) => void;
  pinning?: boolean;
  rank?: number;
}

export function PostCard({
  post,
  accountId,
  onDelete,
  deleting,
  onEdit,
  editOff,
  onTogglePin,
  pinning,
  rank,
}: PostCardProps) {
  const text = postPlainText(post);
  const media = (post.media ?? []).filter(Boolean);
  const price = priceLabel(post.price);

  const priceNum = typeof post.price === "string" ? Number(post.price) : post.price ?? 0;
  const isPaidPost = Number.isFinite(priceNum) && (priceNum as number) > 0;
  const previewIds = new Set(
    [...(post.previews ?? []), ...(post.preview ?? [])].filter((id) => typeof id === "number"),
  );
  // Paid post locks every media except `previews`; OF also sets canView:false on media a fan hasn't unlocked.
  const isLocked = (m: { id: number; canView?: boolean }) =>
    m.canView === false || (isPaidPost && !previewIds.has(m.id));
  const when = post.postedAt || post.postedAtPrecise;
  const dateStr = when
    ? new Date(when).toLocaleDateString(undefined, {
        month: "short",
        day: "numeric",
        year: "numeric",
      })
    : "";

  return (
    <article className="border border-border rounded-xl bg-panel p-3 space-y-2">
      <div className="flex flex-wrap md:flex-nowrap items-center gap-2 text-[11px] text-fg-dim">
        {rank != null && (
          <span className="px-1.5 py-0.5 rounded bg-info/15 text-info font-semibold">#{rank}</span>
        )}
        {post.isPinned && (
          <span className="px-1.5 py-0.5 rounded bg-accent/15 text-accent font-medium">Pinned</span>
        )}
        {isPaidPost && (
          <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-pink/15 text-pink font-semibold">
            <Lock className="h-3 w-3" aria-hidden />Paid wall{price ? ` · ${price}` : ""}
          </span>
        )}
        <span>{dateStr}</span>
        {(onTogglePin || onEdit || onDelete) && (
          <div className="ml-auto flex items-center gap-4">
            {onTogglePin && (
              <IfButton variant="link" onClick={() => onTogglePin(post)} disabled={pinning}>
                {pinning ? "…" : post.isPinned ? "Unpin" : "Pin"}
              </IfButton>
            )}
            {onEdit && (
              <IfButton variant="link" onClick={() => onEdit(post)} disabled={!!editOff} title={editOff ?? undefined}>Edit</IfButton>
            )}
            {onDelete && (
              <DeleteControl deleting={!!deleting} onConfirm={() => onDelete(post.id)} />
            )}
          </div>
        )}
      </div>

      {text && <p className="text-sm text-fg whitespace-pre-wrap break-words">{text}</p>}

      {media.length > 0 && (
        <div className="grid grid-cols-3 sm:grid-cols-4 gap-1.5">
          {media.slice(0, 8).map((m) => {
            const url = postThumbUrl(m);
            return (
              <div
                key={m.id}
                className="relative aspect-square rounded-lg overflow-hidden bg-bg border border-border"
              >
                {url ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    src={proxyImage(url, accountId, null, thumbWidth(160), "cover")}
                    alt=""
                    loading="lazy"
                    decoding="async"
                    className="w-full h-full object-cover"
                  />
                ) : (
                  <div className="w-full h-full flex items-center justify-center text-[10px] text-fg-dim">
                    {m.type || "media"}
                  </div>
                )}
                {(m.type === "video" || m.type === "gif") && (
                  <span className="absolute bottom-1 right-1 text-[9px] px-1 rounded bg-black/60 text-white uppercase">
                    {m.type}
                  </span>
                )}
                {isPaidPost && (
                  isLocked(m) ? (
                    <span className="absolute top-1 left-1 inline-flex items-center gap-0.5 text-[9px] px-1 py-0.5 rounded bg-pink/90 text-white font-medium">
                      <Lock className="h-2.5 w-2.5" aria-hidden />Paid
                    </span>
                  ) : (
                    <span className="absolute top-1 left-1 text-[9px] px-1 py-0.5 rounded bg-ok/90 text-white font-medium">
                      Free
                    </span>
                  )
                )}
              </div>
            );
          })}
        </div>
      )}

      <div className="flex items-center gap-4 text-[11px] text-fg-dim pt-0.5">
        <span>♥ {post.favoritesCount ?? post.likesCount ?? 0}</span>
        <span>💬 {post.commentsCount ?? 0}</span>
        {media.length > 8 && <span>+{media.length - 8} more</span>}
        {post.tipsAmount && post.tipsAmount !== "$0" && <span>tips {post.tipsAmount}</span>}
      </div>
    </article>
  );
}

function DeleteControl({
  deleting,
  onConfirm,
}: {
  deleting: boolean;
  onConfirm: () => void;
}) {
  const [armed, setArmed] = useState(false);

  if (deleting) {
    return <span className="text-[14px] text-err">Deleting…</span>;
  }

  if (!armed) {
    return (
      <IfButton variant="link" onClick={() => setArmed(true)}>Delete</IfButton>
    );
  }

  return (
    <span className="flex flex-row-reverse md:flex-row items-center gap-4">
      <IfButton variant="link" onClick={onConfirm} className="text-err hover:text-err/80">Confirm</IfButton>
      <IfButton variant="link" onClick={() => setArmed(false)}>Cancel</IfButton>
    </span>
  );
}
