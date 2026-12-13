"use client";

import { useLayoutEffect, useRef, type RefObject } from "react";

import { EXIT_GHOST, SWIPED_ATTR } from "@/hooks/layerMarks";
import { prefersReducedMotion } from "@/hooks/prefersReducedMotion";

// Longer than the longest exit in globals.css (.exit-ghost.sheet-*, 200ms).
const GHOST_MS = 260;
const MAX_NODES = 1500;
const LIVE_MEDIA = "video, audio, iframe, canvas, object, embed";

export function useExitGhost(active: boolean, ...refs: RefObject<HTMLElement | null>[]) {
  const refsRef = useRef(refs);
  refsRef.current = refs;
  const lookRef = useRef<(() => void) | null>(null);

  useLayoutEffect(() => {
    if (!active) return;
    const seen: ({ node: HTMLElement; parent: ParentNode | null } | null)[] = refsRef.current.map(() => null);
    const scrolled = new Map<Element, [number, number]>();
    const onScroll = (e: Event) => {
      const t = e.target;
      if (!(t instanceof Element)) return;
      const top = t.scrollTop;
      const left = t.scrollLeft;
      if (top || left) scrolled.set(t, [top, left]);
      else scrolled.delete(t);
    };
    const bound = new Set<HTMLElement>();
    const look = () => refsRef.current.forEach((r, i) => {
      const node = r.current;
      if (!node?.parentNode) return;
      seen[i] = { node, parent: node.parentNode };
      if (!bound.has(node)) {
        bound.add(node);
        node.addEventListener("scroll", onScroll, { capture: true, passive: true });
      }
    });
    lookRef.current = look;
    look();
    const frame = requestAnimationFrame(look);
    return () => {
      lookRef.current = null;
      cancelAnimationFrame(frame);
      look();
      for (const node of bound) node.removeEventListener("scroll", onScroll, { capture: true });
      bound.clear();
      if (!prefersReducedMotion()) {
        for (const s of seen) if (s) leaveGhost(s.node, s.parent, scrolled);
      }
      scrolled.clear();
    };
  }, [active]);

  useLayoutEffect(() => {
    if (active) lookRef.current?.();
  });
}

function leaveGhost(node: HTMLElement, parent: ParentNode | null, scrolled: Map<Element, [number, number]>) {
  if (!parent?.isConnected) return;
  const skip = `[${SWIPED_ATTR}], ${LIVE_MEDIA}`;
  if (node.matches(skip) || node.querySelector(skip)) return;
  if (node.getElementsByTagName("*").length > MAX_NODES) return;
  const offsets: [number, number, number][] = [];
  if (scrolled.size > 0) {
    const originals = [node, ...node.getElementsByTagName("*")];
    for (let i = 0; i < originals.length; i++) {
      const pos = scrolled.get(originals[i]);
      if (pos) offsets.push([i, pos[0], pos[1]]);
    }
  }
  const ghost = node.cloneNode(true) as HTMLElement;
  const copies = [ghost, ...ghost.getElementsByTagName("*")];
  // React throws on a non-React radio sharing a name with the original, and ids would duplicate.
  for (const el of copies) {
    if (el.hasAttribute("id")) el.removeAttribute("id");
    if (el.hasAttribute("name")) el.removeAttribute("name");
  }
  ghost.setAttribute("aria-hidden", "true");
  ghost.inert = true;
  ghost.classList.add(EXIT_GHOST);
  parent.insertBefore(ghost, node.parentNode === parent ? node.nextSibling : null);
  for (const [i, top, left] of offsets) {
    copies[i].scrollTop = top;
    copies[i].scrollLeft = left;
  }
  const drop = window.setTimeout(() => ghost.remove(), GHOST_MS);
  queueMicrotask(() => {
    if (node.isConnected) { window.clearTimeout(drop); ghost.remove(); }
  });
}
