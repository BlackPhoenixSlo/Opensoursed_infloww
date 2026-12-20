"use client";



import { memo, type PointerEvent, type ReactNode } from "react";

import { useTileScrubSlot } from "@/components/chat/TileScrubVideo";
import { progressiveVideoSrc, videoPosterFrames, isDrmOnlyVideo } from "@/lib/vaultVideoSrc";
import { aiCaptionFor, useCaptionOverlay, VaultAiCaptionOverlay } from "@/components/chat/vaultAiCaption";
import { tilePreview } from "@/components/chat/vaultTilePreview";
import { HOVER_DELAY_MS, SCRUB_FRAMES, useHoverPreview } from "@/hooks/useHoverPreview";
import { type ThumbRetry } from "@/hooks/useThumbAutoRefresh";
import { type VaultMediaStat } from "@/hooks/useVaultMediaStats";
import { type VaultMedia } from "@/lib/relay";
import { VAULT_TILE_CSS_PX, proxyImage, proxyScrubFrame, thumbWidth } from "@/lib/mediaUrl";
import { fmtDuration } from "@/lib/format";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";

interface AiMeta {
  describe_status?: string | null;
  manual_order?: number | null;
  description?: string | null;
  video_description?: string | null;
  tags?: string[] | null;
}

export interface VaultTileProps {
  media: VaultMedia & { _ai?: AiMeta };
  accountId: string | null;
  onClick?: (m: VaultMedia) => void;
  onPlay?: (m: VaultMedia) => void;
  selected?: boolean;
  selectMode?: boolean;
  checked?: boolean;
  onCheck?: (m: VaultMedia) => void;
  showOrder?: boolean;
  onOrder?: (m: VaultMedia, value: number | null) => void;
  aiCaption?: boolean;
  stats?: VaultMediaStat;
  thumbs: ThumbRetry;
}

type ResolvedTileProps = Omit<VaultTileProps, "aiCaption"> & { captionOn: boolean };

function VaultTileFrame({
  media: m,
  onClick,
  onPlay,
  selected,
  selectMode,
  checked,
  onCheck,
  showOrder,
  onOrder,
  captionOn,
  stats,
  thumb,
  dur,
  isVideo,
  drmOnly,
  onPointerEnter,
  onPointerLeave,
  previewMedia,
  slot,
}: ResolvedTileProps & {
  thumb: { src: string; onError: () => void };
  dur: string;
  isVideo: boolean;
  drmOnly: boolean;
  onPointerEnter?: (e: PointerEvent<HTMLDivElement>) => void;
  onPointerLeave?: (e: PointerEvent<HTMLDivElement>) => void;
  previewMedia?: ReactNode;
  slot?: ReactNode;
}) {
  const caption = captionOn ? aiCaptionFor(m) : null;
  const described = m._ai?.describe_status === "described";
  const hasStats = !!stats && stats.sent > 0;
  const badgeBottom = hasStats ? "bottom-6" : "bottom-1";

  function handleClick() {
    if (selectMode) onCheck?.(m);
    else onClick?.(m);
  }

  return (
    <div
      onPointerEnter={onPointerEnter}
      onPointerLeave={onPointerLeave}
      onClick={handleClick}
      title={`#${m.id} · ${m.type}${dur ? ` · ${dur}` : ""}`}
      className={`group/tile relative aspect-square rounded-lg overflow-hidden bg-bg-elev-1 border cursor-pointer transition-colors ${
        selected || checked ? "border-accent ring-2 ring-accent/40" : "border-border hover:border-fg-dim/50"
      }`}
    >
      {thumb.src ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          src={thumb.src}
          alt=""
          aria-hidden
          loading="lazy"
          decoding="async"
          onError={thumb.onError}
          className="absolute inset-0 w-full h-full object-cover"
        />
      ) : (
        <div className="absolute inset-0 grid place-items-center text-[10px] text-fg-dim">{m.type}</div>
      )}

      {previewMedia}

      <div
        aria-hidden
        className="pointer-events-none absolute inset-0 bg-black/35 opacity-0 transition-opacity group-hover/tile:opacity-100"
      />

      {caption && <VaultAiCaptionOverlay caption={caption} lifted={hasStats} />}

      {slot}

      {(selectMode || onCheck) && (
        <span
          role="checkbox"
          aria-checked={!!checked}
          aria-label={checked ? `Deselect media #${m.id}` : `Select media #${m.id}`}
          tabIndex={0}
          onClick={(e) => {
            e.stopPropagation();
            onCheck?.(m);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              e.stopPropagation();
              onCheck?.(m);
            }
          }}
          className={`absolute top-1 right-1 z-[1] w-5 h-5 rounded-full border-2 grid place-items-center text-[11px] select-none transition-opacity ${
            checked
              ? "bg-accent border-accent text-white opacity-100"
              : selectMode
                ? "bg-black/40 border-white/70 text-transparent opacity-100"
                : "bg-black/40 border-white/70 text-transparent opacity-0 pointer-events-none md:group-hover/tile:opacity-100 md:group-hover/tile:pointer-events-auto focus-visible:opacity-100"
          }`}
        >
          ✓
        </span>
      )}

      {showOrder && (
        <input
          type="number"
          defaultValue={m._ai?.manual_order ?? ""}
          onClick={(e) => e.stopPropagation()}
          onBlur={(e) => {
            const v = e.target.value.trim();
            onOrder?.(m, v === "" ? null : Number(v));
          }}
          placeholder="#"
          title={`${EXTRA_LABEL}\nSet # to reorder this folder`}
          className="hidden md:block absolute top-1 left-1 w-10 px-1 py-0.5 rounded bg-black/60 text-white text-[11px] border border-white/40 outline-none"
        />
      )}

      {/* In a folder view the order input owns this corner on desktop; it is hidden on phone, so the dot takes it back. */}
      {described && (
        <div
          className={`absolute top-1 left-1 w-2.5 h-2.5 rounded-full bg-ok ring-1 ring-black/40${
            showOrder ? " md:hidden" : ""
          }`}
          title="described"
        />
      )}

      {/* A nested <button> is illegal inside the clickable tile: role="button" + stopPropagation instead. */}
      {isVideo && onPlay && (
        <span
          role="button"
          tabIndex={0}
          onClick={(e) => {
            e.stopPropagation();
            onPlay(m);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              e.stopPropagation();
              onPlay(m);
            }
          }}
          title="Preview video"
          className={`absolute ${badgeBottom} right-1 px-1.5 py-0.5 rounded bg-black/60 hover:bg-black/85 text-white text-[10px] leading-none cursor-pointer select-none`}
        >
          ▶ {dur}
        </span>
      )}
      {isVideo && !onPlay && (
        <div className={`absolute ${badgeBottom} right-1 px-1.5 py-0.5 rounded bg-black/60 text-white text-[10px] leading-none pointer-events-none`}>
          {dur || "▶"}
        </div>
      )}
      {m.type === "gif" && (
        <div className={`absolute ${badgeBottom} right-1 px-1.5 py-0.5 rounded bg-black/60 text-white text-[10px] leading-none pointer-events-none`}>
          GIF
        </div>
      )}
      {drmOnly && (
        <div className={`absolute ${badgeBottom} left-1 px-1 py-0.5 rounded bg-warn/80 text-white text-[9px] leading-none pointer-events-none`}>
          DRM
        </div>
      )}
      {hasStats && (
        <div
          data-testid="vault-tile-stats"
          title="1:1 chat sends (mass sends not counted)"
          className="absolute inset-x-0 bottom-0 flex items-center justify-between gap-1 bg-black/65 px-1.5 py-0.5 text-[10px] leading-tight text-white tabular-nums pointer-events-none"
        >
          <span>Sent {stats.sent}</span>
          {stats.unlock_rate != null && <span>{Math.round(stats.unlock_rate * 100)}%</span>}
        </div>
      )}
    </div>
  );
}

function VaultVideoTile(props: ResolvedTileProps) {
  const { media: m, accountId, selectMode, thumbs } = props;
  const hover = useHoverPreview(HOVER_DELAY_MS);
  const thumb = thumbs.tile(m);
  const dur = fmtDuration(m.duration);
  const rawVideoSrc = progressiveVideoSrc(m);
  const posterFrames = videoPosterFrames(m);
  const drmOnly = isDrmOnlyVideo(m);
  const posterCount = accountId ? posterFrames.length : 0;

  const { live, canBuild, slot } = useTileScrubSlot({
    id: m.id, rawSrc: rawVideoSrc, accountId, still: thumb.src || null, stopHover: hover.stop,
    disabled: selectMode,
  });
  const pv = tilePreview(hover.state, {
    id: m.id,
    posterCount,
    drmOnly,
    canBuild,
  });

  const previewMedia = (pv.showPosters || pv.showScrub) ? (
    <>
      {pv.showPosters &&
        posterFrames.map((u, idx) => idx < pv.posterStart ? null : (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            key={`pf-${idx}`}
            src={proxyImage(u, accountId, m.id, thumbWidth(VAULT_TILE_CSS_PX), "cover")}
            alt=""
            aria-hidden
            decoding="async"
            onLoad={hover.onPosterLoad}
            style={{ opacity: idx === pv.posterIdx ? 1 : 0 }}
            className="absolute inset-0 w-full h-full object-cover transition-opacity duration-200"
          />
        ))}
      {pv.showScrub &&
        Array.from({ length: SCRUB_FRAMES }).map((_, idx) => (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            key={`sf-${idx}`}
            src={proxyScrubFrame(rawVideoSrc, accountId, idx, m.duration, hover.state.sid, m.id)}
            alt=""
            aria-hidden
            decoding="async"
            {...hover.frameProps(idx)}
            style={{ opacity: idx === pv.scrubVisibleIdx ? 1 : 0 }}
            className="absolute inset-0 w-full h-full object-cover transition-opacity duration-200"
          />
        ))}
    </>
  ) : null;

  return (
    <VaultTileFrame
      {...props}
      thumb={thumb}
      dur={dur}
      isVideo
      drmOnly={drmOnly}
      previewMedia={previewMedia}
      slot={slot}
      onPointerEnter={(e) => {
        if (e.pointerType === "mouse" && !live && (canBuild || posterCount > 0)) {
          hover.start(m.id, m.duration ?? 0, canBuild ? rawVideoSrc : null, accountId);
        }
      }}
      onPointerLeave={(e) => {
        if (e.pointerType === "mouse") hover.stop();
      }}
    />
  );
}

function VaultStaticTile(props: ResolvedTileProps) {
  const thumb = props.thumbs.tile(props.media);
  const dur = fmtDuration(props.media.duration);
  return <VaultTileFrame {...props} thumb={thumb} dur={dur} isVideo={false} drmOnly={false} />;
}

function VaultTileWithStoreCaption(props: Omit<VaultTileProps, "aiCaption">) {
  const [captionOn] = useCaptionOverlay("manager");
  return props.media.type === "video"
    ? <VaultVideoTile {...props} captionOn={captionOn} />
    : <VaultStaticTile {...props} captionOn={captionOn} />;
}

const VaultTile = memo(function VaultTile(props: VaultTileProps) {
  if (props.aiCaption === undefined) return <VaultTileWithStoreCaption {...props} />;
  return props.media.type === "video"
    ? <VaultVideoTile {...props} captionOn={props.aiCaption} />
    : <VaultStaticTile {...props} captionOn={props.aiCaption} />;
});

export default VaultTile;
