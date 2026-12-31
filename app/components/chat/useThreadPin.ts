"use client";


import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import type { OFMessage } from "@/lib/relay";
import {
  afterRender, atBottom, AUTO_PIN_BACKSTOP_MS, distanceFromBottom, mayLoadOlder, nothingToPin, onScrollDecision,
  rowsPrepended, SENTINEL_MARGIN_PX, touchReleases, type Point, type Scroll,
} from "./threadPin";

const MEDIA_SETTLED = ["load", "loadedmetadata", "error"] as const;

export function useThreadPin({
  messages, hasOlder, loadingOlder, olderFailed = false, headSettled = false, onLoadOlder, onBottom,
}: {
  messages: OFMessage[];
  hasOlder: boolean;
  loadingOlder: boolean;
  olderFailed?: boolean;
  headSettled?: boolean;
  onLoadOlder: () => void;
  onBottom?: (container: HTMLElement) => void;
}) {
  const onLoadOlderRef = useRef(onLoadOlder);
  const onBottomRef = useRef(onBottom);
  const headRef = useRef({ hasOlder, headSettled });
  useLayoutEffect(() => {
    onLoadOlderRef.current = onLoadOlder;
    onBottomRef.current = onBottom;
    headRef.current = { hasOlder, headSettled };
  });
  const containerRef = useRef<HTMLDivElement | null>(null);
  const topSentinelRef = useRef<HTMLDivElement | null>(null);
  const lastLenRef = useRef(0);
  // Until pinned, the top-sentinel observer would fire at scrollTop 0 and yank the view to old messages.
  const firstLoadPendingRef = useRef(true);
  const [showJumpLatest, setShowJumpLatest] = useState(false);
  const showJumpRef = useRef(false);
  const [autoPinActive, setAutoPinActive] = useState(true);
  const committedRef = useRef<OFMessage[] | null>(null);
  const snapshotRef = useRef<{ for: OFMessage[]; pre: Scroll | null } | null>(null);
  if (messages !== committedRef.current && snapshotRef.current?.for !== messages) {
    const prev = committedRef.current;
    const needSnapshot =
      !firstLoadPendingRef.current &&
      lastLenRef.current > 0 &&
      messages.length > 0 &&
      (messages.length !== lastLenRef.current || (prev != null && rowsPrepended(prev, messages)));
    const c = needSnapshot ? containerRef.current : null;
    snapshotRef.current = {
      for: messages,
      pre: c ? { scrollHeight: c.scrollHeight, scrollTop: c.scrollTop, clientHeight: c.clientHeight } : null,
    };
  }
  // Our own scrollTop writes emit `scroll` like a user scroll; this flag lets onScroll ignore them.
  const programmaticScrollRef = useRef(false);
  const atBottomRef = useRef(true);

  const releasePin = useCallback(() => {
    if (!firstLoadPendingRef.current) return;
    firstLoadPendingRef.current = false;
    setAutoPinActive(false);
  }, []);

  useLayoutEffect(() => {
    const prev = committedRef.current ?? [];
    committedRef.current = messages;
    const pre = snapshotRef.current?.for === messages ? snapshotRef.current.pre : null;
    snapshotRef.current = null;
    const c = containerRef.current;
    if (!c) return;
    const prepended = rowsPrepended(prev, messages);
    if (!firstLoadPendingRef.current && lastLenRef.current > 0 && messages.length === lastLenRef.current && !prepended) {
      if (atBottomRef.current) {
        programmaticScrollRef.current = true;
        c.scrollTop = c.scrollHeight;
      }
      return;
    }
    const d = afterRender({
      prevLen: lastLenRef.current, len: messages.length,
      pre, scrollHeight: prepended ? c.scrollHeight : 0, prepended,
    });
    lastLenRef.current = messages.length;
    if (d.kind === "initial") {
      const pinBottom = () => {
        programmaticScrollRef.current = true;
        atBottomRef.current = true;
        c.scrollTop = c.scrollHeight;
      };
      pinBottom();
      requestAnimationFrame(pinBottom);
      return;
    }
    if (firstLoadPendingRef.current) {
      programmaticScrollRef.current = true;
      atBottomRef.current = true;
      c.scrollTop = c.scrollHeight;
      return;
    }
    if (d.kind === "pin") {
      programmaticScrollRef.current = true;
      atBottomRef.current = true;
      c.scrollTop = c.scrollHeight;
      if (!prepended) onBottomRef.current?.(c);
    } else if (d.kind === "anchor") {
      c.scrollTop = d.top;
    }
  }, [messages, releasePin]);

  const hasMessages = messages.length > 0;

  useEffect(() => {
    if (!hasMessages || !firstLoadPendingRef.current) return;
    // Armed once per chat; inside the [messages] effect its cleanup cleared it and nothing re-armed it.
    const t = setTimeout(releasePin, AUTO_PIN_BACKSTOP_MS);
    return () => clearTimeout(t);
  }, [hasMessages, releasePin]);

  const repinRafRef = useRef<number | null>(null);
  const repin = useCallback(() => {
    if (!firstLoadPendingRef.current || repinRafRef.current != null) return;
    repinRafRef.current = requestAnimationFrame(() => {
      repinRafRef.current = null;
      const c = containerRef.current;
      if (c && firstLoadPendingRef.current) {
        programmaticScrollRef.current = true;
        atBottomRef.current = true;
        c.scrollTop = c.scrollHeight;
      }
    });
  }, []);

  const releaseIfNothingToPin = useCallback(() => {
    const c = containerRef.current;
    const head = headRef.current;
    if (!c || !firstLoadPendingRef.current || head.hasOlder || !head.headSettled) return;
    const media = c.querySelectorAll<HTMLImageElement | HTMLVideoElement>("img, video");
    if (nothingToPin({
      ...head, scrollHeight: c.scrollHeight, clientHeight: c.clientHeight,
      mediaPending: Array.from(media).some((m) => (m instanceof HTMLImageElement ? !m.complete : m.readyState < 1)),
    })) releasePin();
  }, [releasePin]);

  useEffect(() => {
    if (hasMessages) releaseIfNothingToPin();
  }, [hasMessages, hasOlder, headSettled, messages, releaseIfNothingToPin]);

  useEffect(() => {
    const c = containerRef.current;
    if (!c || !hasMessages || !autoPinActive) return;
    const mo = new MutationObserver(repin);
    mo.observe(c, { childList: true, subtree: true });
    return () => mo.disconnect();
  }, [hasMessages, autoPinActive, repin]);

  useEffect(() => {
    if (!hasMessages) return;
    const c = containerRef.current;
    if (!c) return;
    const onMediaSettled = (e: Event) => {
      const t = e.target as HTMLElement | null;
      if (t?.tagName !== "IMG" && t?.tagName !== "VIDEO") return;
      repin();
      releaseIfNothingToPin();
    };
    // Media events do not bubble: capture phase. A ResizeObserver misses them (borderBox constant, only scrollHeight grows).
    for (const ev of MEDIA_SETTLED) c.addEventListener(ev, onMediaSettled, true);
    const release = (e: Event) => {
      if (!e.isTrusted) return;
      releasePin();
    };
    let touch0: Point | null = null;
    const onTouchStart = (e: TouchEvent) => {
      const t = e.touches[0];
      touch0 = t ? { x: t.clientX, y: t.clientY } : null;
    };
    const onTouchMove = (e: TouchEvent) => {
      const t = e.touches[0];
      if (!touchReleases(touch0, t ? { x: t.clientX, y: t.clientY } : null)) return;
      release(e);
    };
    c.addEventListener("wheel", release, { passive: true });
    c.addEventListener("touchstart", onTouchStart, { passive: true });
    c.addEventListener("touchmove", onTouchMove, { passive: true });
    c.addEventListener("keydown", release);
    const onScroll = () => {
      const distance = distanceFromBottom(c);
      const wasAtBottom = atBottomRef.current;
      atBottomRef.current = atBottom(distance);
      const d = onScrollDecision({
        programmatic: programmaticScrollRef.current,
        pending: firstLoadPendingRef.current,
        distance,
      });
      if (d.showJump !== showJumpRef.current) {
        showJumpRef.current = d.showJump;
        setShowJumpLatest(d.showJump);
      }
      programmaticScrollRef.current = false;
      if (d.release) releasePin();
      if (!firstLoadPendingRef.current && atBottomRef.current && !wasAtBottom) onBottomRef.current?.(c);
    };
    c.addEventListener("scroll", onScroll, { passive: true });
    let lastHeight: number | null = null;
    const ro = typeof ResizeObserver !== "undefined"
      ? new ResizeObserver((entries) => {
          const h = entries[0]?.contentRect?.height;
          if (h == null) return;
          if (lastHeight !== null && h !== lastHeight) {
            atBottomRef.current = atBottom(distanceFromBottom(c));
          }
          lastHeight = h;
        })
      : null;
    ro?.observe(c);
    return () => {
      if (repinRafRef.current != null) cancelAnimationFrame(repinRafRef.current);
      repinRafRef.current = null;
      ro?.disconnect();
      for (const ev of MEDIA_SETTLED) c.removeEventListener(ev, onMediaSettled, true);
      c.removeEventListener("wheel", release);
      c.removeEventListener("touchstart", onTouchStart);
      c.removeEventListener("touchmove", onTouchMove);
      c.removeEventListener("keydown", release);
      c.removeEventListener("scroll", onScroll);
    };
  }, [hasMessages, releasePin, repin, releaseIfNothingToPin]);

  const fillsRef = useRef(0);
  useEffect(() => {
    const el = topSentinelRef.current;
    if (!el || !hasOlder || olderFailed) return;
    const io = new IntersectionObserver(
      (entries) => {
        const pending = firstLoadPendingRef.current;
        if (!mayLoadOlder({
          pending, headSettled, fills: fillsRef.current, intersecting: entries.some((e) => e.isIntersecting),
          hasOlder, loadingOlder, failed: olderFailed,
        })) return;
        if (pending) fillsRef.current += 1;
        onLoadOlderRef.current();
      },
      { root: containerRef.current, rootMargin: `${SENTINEL_MARGIN_PX}px 0px 0px 0px` },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [hasOlder, loadingOlder, olderFailed, autoPinActive, hasMessages, headSettled, messages.length]);

  const jumpToLatest = () => {
    const c = containerRef.current;
    if (!c) return;
    c.scrollTo({ top: c.scrollHeight, behavior: "smooth" });
  };

  const jumpToMessage = useCallback((id: number | string) => {
    const el = containerRef.current?.querySelector(`[data-msg-id="${CSS.escape(String(id))}"]`);
    el?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, []);

  return { containerRef, topSentinelRef, showJumpLatest, autoPinActive, jumpToLatest, jumpToMessage };
}
