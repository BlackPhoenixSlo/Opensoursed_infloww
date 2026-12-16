"use client";


import { useEffect, useReducer, useRef } from "react";
import { fetchRenewing } from "@/lib/actorRenew";
import { cellMode } from "@/lib/cellFlag";
import { sameUserId } from "@/lib/fanId";
import { registerIdentityReset } from "@/lib/identityReset";
import { cachedImg, imgIdentity, isCacheableImgResp, rememberImgResult } from "@/lib/imgBlobs";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { MEDIA_TILE_INIT, mediaTileLoadKey, mediaTileReducer } from "./mediaTileState";

// Keyed by string: Fansly snowflake ids exceed 2^53, numeric keys collide.
const mediaIdToHash = new Map<string, string>();
export const MEDIA_HASH_CAP = 2000;

export function rememberMediaHash(mediaId: string, hash: string): void {
  if (!mediaIdToHash.has(mediaId) && mediaIdToHash.size >= MEDIA_HASH_CAP) {
    mediaIdToHash.delete(mediaIdToHash.keys().next().value!);
  }
  mediaIdToHash.set(mediaId, hash);
}

export function mediaHashCount(): number {
  return mediaIdToHash.size;
}

registerIdentityReset(() => mediaIdToHash.clear());

let sharedIO: IntersectionObserver | null = null;
let sharedCtor: typeof IntersectionObserver | null = null;
const onVisible = new WeakMap<Element, () => void>();

function sharedObserver(): IntersectionObserver {
  if (!sharedIO || sharedCtor !== IntersectionObserver) {
    sharedCtor = IntersectionObserver;
    const io = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        const cb = entry.isIntersecting ? onVisible.get(entry.target) : undefined;
        if (!cb) continue;
        io.unobserve?.(entry.target);
        onVisible.delete(entry.target);
        cb();
      }
    }, { rootMargin: "200px" });
    sharedIO = io;
  }
  return sharedIO;
}

function observeOnce(el: Element, cb: () => void): () => void {
  const obs = sharedObserver();
  onVisible.set(el, cb);
  obs.observe(el);
  return () => {
    obs.unobserve?.(el);
    onVisible.delete(el);
  };
}

function rewriteToByHash(legacyUrl: string, hash: string): string {
  const qIdx = legacyUrl.indexOf("?");
  if (qIdx < 0) return legacyUrl;
  const search = new URLSearchParams(legacyUrl.slice(qIdx + 1));
  search.delete("u");
  return `/img/by-hash/${hash}?${search.toString()}`;
}

interface MediaTileProps {
  mediaId: number | string | null | undefined;
  proxiedUrl: string;
  eager: boolean;
  className?: string;
  alt?: string;
}

export function MediaTile({
  mediaId,
  proxiedUrl,
  eager,
  className,
  alt = "",
}: MediaTileProps) {
  const [state, dispatch] = useReducer(mediaTileReducer, MEDIA_TILE_INIT);
  const placeholderRef = useRef<HTMLDivElement | null>(null);
  const liveUrlRef = useRef<string | null>(null);
  const pendingRevokeRef = useRef<string | null>(null);
  const loadedIdRef = useRef<string | null>(null);

  const renderedUrl = state.kind === "loaded" ? state.url : null;
  useEffect(() => {
    const stale = pendingRevokeRef.current;
    if (stale && stale !== renderedUrl) {
      pendingRevokeRef.current = null;
      if (typeof URL.revokeObjectURL === "function") URL.revokeObjectURL(stale);
    }
  }, [renderedUrl]);

  useEffect(() => () => {
    const url = liveUrlRef.current;
    const pending = pendingRevokeRef.current;
    liveUrlRef.current = null;
    pendingRevokeRef.current = null;
    loadedIdRef.current = null;
    if (typeof URL.revokeObjectURL === "function") {
      if (url) URL.revokeObjectURL(url);
      if (pending && pending !== url) URL.revokeObjectURL(pending);
    }
  }, []);

  const identity = proxiedUrl ? imgIdentity(proxiedUrl) ?? proxiedUrl : "";
  const urlRef = useRef(proxiedUrl);
  urlRef.current = proxiedUrl;
  const loadKey = mediaTileLoadKey(state, proxiedUrl);

  useEffect(() => {
    if (!loadKey) return;
    if (loadedIdRef.current === identity && liveUrlRef.current) {
      if (state.kind !== "loaded" || state.url !== liveUrlRef.current) {
        dispatch({ type: "loaded", url: liveUrlRef.current });
      }
      return;
    }
    // loading="lazy" does not cancel in-flight fetches on unmount; abort frees the 6 HTTP slots for the next chat.
    const ctrl = new AbortController();
    let cancelled = false;
    let stopObserving: (() => void) | null = null;

    const fetchOnce = async (urlToFetch: string, allowFallback: boolean): Promise<{ blob: Blob; cacheable: boolean } | null> => {
      const resp = await (cellMode() ? fetchRenewing : fetch)(urlToFetch, {
        signal: ctrl.signal,
        priority: eager ? "high" : "low",
        headers: { Accept: "image/webp,*/*" },
      });
      if (!resp.ok) {
        // by-hash 404 (hash evicted) / 410 (OF signed URL aged out): the legacy /img?u= URL repopulates it.
        if (allowFallback && (resp.status === 404 || resp.status === 410)) {
          if (mediaId != null) mediaIdToHash.delete(String(mediaId));
          return fetchOnce(urlRef.current, false);
        }
        return null;
      }
      const hash = resp.headers.get("x-img-hash");
      if (hash && mediaId != null) rememberMediaHash(String(mediaId), hash);
      return { blob: await resp.blob(), cacheable: isCacheableImgResp(resp) };
    };

    const load = async (): Promise<{ blob: Blob; cacheable: boolean } | null> => {
      const knownHash = mediaId != null ? mediaIdToHash.get(String(mediaId)) : undefined;
      const initial = knownHash
        ? rewriteToByHash(urlRef.current, knownHash)
        : urlRef.current;
      return fetchOnce(initial, knownHash != null);
    };

    const start = async () => {
      const shared = cachedImg(identity);
      let blob = shared ? await shared : null;
      if (cancelled) return;
      if (!blob) {
        blob = await rememberImgResult(identity, load());
      }
      // Aborted (chat switch, scroll-away) is not a failure: don't paint the failed state.
      if (cancelled) return;
      if (blob) {
        const url = URL.createObjectURL(blob);
        const prev = liveUrlRef.current;
        liveUrlRef.current = url;
        loadedIdRef.current = identity;
        if (prev && prev !== url) {
          if (pendingRevokeRef.current && pendingRevokeRef.current !== prev && typeof URL.revokeObjectURL === "function") {
            URL.revokeObjectURL(pendingRevokeRef.current);
          }
          pendingRevokeRef.current = prev;
        }
        dispatch({ type: "loaded", url });
      } else {
        dispatch({ type: "failed", at: urlRef.current });
      }
    };

    if (eager || cachedImg(identity)) {
      start();
    } else if (placeholderRef.current) {
      stopObserving = observeOnce(placeholderRef.current, () => {
        stopObserving = null;
        start();
      });
    } else {
      start();
    }

    return () => {
      cancelled = true;
      ctrl.abort();
      stopObserving?.();
    };
  // proxiedUrl is read via urlRef: a re-signed URL is the same bytes and must not restart a successful load.
  }, [identity, mediaId, eager, loadKey]);

  if (state.kind === "failed") {
    return (
      <div
        ref={placeholderRef}
        className={cn(
          "w-full h-full bg-bg/30 grid place-items-center opacity-70",
          MP.ours.MediaTile.skeleton, MP.ours.MediaTile.failedLabel,
          className,
        )}
      >
        failed
      </div>
    );
  }
  if (state.kind !== "loaded") {
    return (
      <div
        ref={placeholderRef}
        className={cn("w-full h-full bg-bg/30", MP.ours.MediaTile.skeleton, className)}
      />
    );
  }
  return (
    <img
      src={state.url}
      alt={alt}
      decoding="async"
      className={cn("w-full h-full object-cover", className)}
    />
  );
}

export function pickEagerMediaIds(
  messages: { id: number | string; fromUser?: { id?: number | string };
              media?: { id?: number | string }[] }[],
  ownerUserId: number | string | null,
): Set<string> {
  const out = new Set<string>();
  let haveOut = false;
  let haveIn = false;
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    const firstMediaId = m.media?.[0]?.id;
    if (firstMediaId == null) continue;
    const isOutgoing = sameUserId(m.fromUser?.id, ownerUserId);
    if (isOutgoing && !haveOut) {
      out.add(String(firstMediaId));
      haveOut = true;
    } else if (!isOutgoing && !haveIn) {
      out.add(String(firstMediaId));
      haveIn = true;
    }
    if (haveOut && haveIn) break;
  }
  return out;
}
