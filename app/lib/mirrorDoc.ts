"use client";

import { useEffect, type RefObject } from "react";
import { useQuery } from "@tanstack/react-query";

import { useTheme } from "@/hooks/useTheme";
import { onFrameReady } from "@/lib/mirrorFrame";
import { ofMeQuery, type OfMe } from "@/lib/ofMe";

const ATTRS = ["title", "alt", "aria-label", "placeholder"] as const;

export type MirrorDocArgs<M> = { dark: boolean } & ({ me: M; accountId: string } | { me: null; accountId: string | null });

export const nonBlank = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v : null);

const origText = new WeakMap<Node, string>();
const origAttr = new WeakMap<Element, Map<string, string>>();

export function swapMirrorText(doc: Document, roots: readonly (Node & ParentNode)[], swap: (t: string) => string): void {
  for (const r of roots) {
    const walker = doc.createTreeWalker(r, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      if (/^(?:script|style)$/.test(n.parentElement?.localName ?? "")) continue;
      const t = swap(origText.get(n) ?? n.nodeValue ?? "");
      if (t === n.nodeValue) continue;
      if (!origText.has(n)) origText.set(n, n.nodeValue ?? "");
      n.nodeValue = t;
    }
  }
  for (const el of roots.flatMap((r) => [...r.querySelectorAll(ATTRS.map((a) => `[${a}]`).join(","))])) {
    for (const attr of ATTRS) {
      const cur = el.getAttribute(attr);
      const v = origAttr.get(el)?.get(attr) ?? cur;
      if (v === null || swap(v) === cur) continue;
      let saved = origAttr.get(el);
      if (!saved) origAttr.set(el, (saved = new Map()));
      if (!saved.has(attr) && cur !== null) saved.set(attr, cur);
      el.setAttribute(attr, swap(v));
    }
  }
}

export function useMirrorDoc(
  ref: RefObject<HTMLIFrameElement | null>, src: string, accountId: string | null,
  prepare: (doc: Document, args: MirrorDocArgs<OfMe>) => void,
): void {
  const me = useQuery(ofMeQuery(accountId)).data;
  const dark = useTheme().theme !== "light";
  useEffect(() => {
    const frame = ref.current;
    if (!frame) return;
    return onFrameReady(frame, (doc) => {
      if (doc.body) prepare(doc, me && accountId ? { me, accountId, dark } : { me: null, accountId, dark });
    });
  }, [ref, src, accountId, me, dark, prepare]);
}
