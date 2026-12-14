"use client";

import { type FanChatMediaItem } from "@/hooks/useFanChatMedia";
import { blurImageClass, useBlurMode } from "@/hooks/useBlurMode";
import { money } from "@/lib/format";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { MP } from "@/lib/messagesPro";
import { stripOFHtml } from "@/lib/ofHtml";
import { extraTitle } from "@/lib/openinflowwwwExtras";
import { type VaultMedia } from "@/lib/relay";
import { cn } from "@/lib/utils";
import { vaultFilesFromChat } from "@/lib/vaultFiles";
import { fmtFullDateTime, ofPriceMinor, pickThumbs } from "./fanDrawerSales";
import { type PickedTemplate } from "./TemplatePicker";

export function PricePill({ cents, currency }: { cents: number; currency: string | null }) {
  const text = money(cents, currency);
  return text.startsWith("$") ? <><span className="opacity-90">$</span>{text.slice(1)}</> : <>{text}</>;
}

export function UnsoldPpvsSection({
  items, loading, failed, onRetry, accountId, currency, digits, onComposeWith,
}: {
  items: FanChatMediaItem[];
  currency: string | null;
  digits: number;
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
  accountId: string;
  onComposeWith?: (t: PickedTemplate) => void;
}) {
  const status = cn(MP.ours.FanDrawer.status, "text-fg-dim");
  return (
    <div title={extraTitle("Unsold PPVs")} className="space-y-2">
      {items.length > 0 ? items.map((m) => (
        <UnsoldPpvRow
          key={m.id}
          item={m}
          accountId={accountId}
          currency={currency}
          digits={digits}
          onComposeWith={onComposeWith}
        />
      )) : loading ? (
        <div className={status}>Loading unsold PPVs…</div>
      ) : failed ? (
        <div className={status}>
          Couldn&apos;t load unsold PPVs.{" "}
          <button type="button" onClick={onRetry} className="underline hover:text-fg">Retry</button>
        </div>
      ) : (
        <div className={status}>No unsold PPVs sent.</div>
      )}
    </div>
  );
}

function UnsoldPpvRow({
  item, accountId, currency, digits, onComposeWith,
}: {
  item: FanChatMediaItem;
  currency: string | null;
  digits: number;
  accountId: string;
  onComposeWith?: (t: PickedTemplate) => void;
}) {
  const text = stripOFHtml(item.text);
  const priceCents = ofPriceMinor(item.price, digits);
  const thumbs = pickThumbs(item.media);
  const [blurMode] = useBlurMode();
  const handleSend = () => {
    if (!onComposeWith) return;
    const media: VaultMedia[] = item.media.map((mm) => ({
      id: mm.id,
      type: (mm.type as VaultMedia["type"]) || "photo",
      duration: mm.duration,
      files: vaultFilesFromChat(mm.files),
    }));
    onComposeWith({
      source: "of",
      text,
      displayText: item.text,
      mediaCount: item.mediaCount ?? media.length,
      price: item.price ?? 0,
      lockedText: false,
      isWelcome: false,
      media,
      previews: [],
      taggedUsers: [],
    });
  };
  return (
    <div className="rounded-md bg-[var(--inf-card,var(--color-bg-elev-1))] border border-[var(--inf-card-border,var(--color-border))] overflow-hidden">
      <div className="flex items-center gap-2 px-2 py-1.5">
        <span className={cn(MP.ours.FanDrawer.pricePill, "inline-flex items-center bg-warn text-white")}>
          <PricePill cents={priceCents} currency={currency} />
        </span>
        <span className={cn(MP.ours.FanDrawer.rowDate, "text-fg-dim flex-1 min-w-0 truncate")}>
          {fmtFullDateTime(item.createdAt)}
        </span>
        {onComposeWith && (
          <button
            type="button"
            onClick={handleSend}
            className={cn(MP.ours.FanDrawer.sendToChat, "bg-accent hover:bg-accent-hover text-white")}
            title="Load this PPV into the composer"
          >
            Send to chat
          </button>
        )}
      </div>
      {thumbs.length > 0 && (
        <div className="flex gap-1.5 overflow-x-auto px-2 pb-2 -mt-0.5">
          {thumbs.map((t, i) => (
            <div
              key={i}
              className="relative shrink-0 w-16 h-16 rounded-md bg-bg-elev-2 border border-border overflow-hidden"
            >
              {t.rawUrl ? (
                <img
                  src={proxyImage(t.rawUrl, accountId, null, thumbWidth(64), "cover")}
                  alt=""
                  loading="lazy"
                  decoding="async"
                  className={cn("w-full h-full object-cover", blurImageClass(blurMode))}
                />
              ) : (
                <div className={cn(MP.ours.FanDrawer.thumbEmpty, "w-full h-full grid place-items-center text-fg-dim")}>—</div>
              )}
              {t.isVideo && (
                <span className="absolute inset-0 grid place-items-center bg-black/20 text-white text-base pointer-events-none">
                  ▶
                </span>
              )}
            </div>
          ))}
        </div>
      )}
      {text && (
        <div className={cn(MP.ours.FanDrawer.unsoldText, "text-fg-dim line-clamp-2 whitespace-pre-wrap break-words")}>
          {text}
        </div>
      )}
    </div>
  );
}
