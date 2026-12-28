"use client";

import { useEffect, type RefObject } from "react";
import { useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";

import { useTheme } from "@/hooks/useTheme";
import { onFrameReady, routeFrameLinks } from "@/lib/mirrorFrame";
import { ofMeQuery, type OfMe } from "@/lib/ofMe";

const ATTRS = ["title", "alt", "aria-label", "placeholder"] as const;

export type MirrorDocArgs<M> = { dark: boolean } & ({ me: M; accountId: string } | { me: null; accountId: string | null });

export const nonBlank = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v : null);

const origText = new WeakMap<Node, string>();
const origAttr = new WeakMap<Element, Map<string, string>>();

export function swapMirrorText(doc: Document, roots: readonly (Node & ParentNode)[], swap: (t: string, el: Element | null) => string): void {
  for (const r of roots) {
    const walker = doc.createTreeWalker(r, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      if (/^(?:script|style)$/.test(n.parentElement?.localName ?? "")) continue;
      const t = swap(origText.get(n) ?? n.nodeValue ?? "", n.parentElement);
      if (t === n.nodeValue) continue;
      if (!origText.has(n)) origText.set(n, n.nodeValue ?? "");
      n.nodeValue = t;
    }
  }
  for (const el of roots.flatMap((r) => [...r.querySelectorAll(ATTRS.map((a) => `[${a}]`).join(","))])) {
    for (const attr of ATTRS) {
      const cur = el.getAttribute(attr);
      const v = origAttr.get(el)?.get(attr) ?? cur;
      const next = v === null ? null : swap(v, el);
      if (next === null || next === cur) continue;
      let saved = origAttr.get(el);
      if (!saved) origAttr.set(el, (saved = new Map()));
      if (!saved.has(attr) && cur !== null) saved.set(attr, cur);
      el.setAttribute(attr, next);
    }
  }
}

export function addMirrorStyle(doc: Document, id: string, css: string): void {
  if (doc.getElementById(id)) return;
  const style = doc.createElement("style");
  style.id = id;
  style.textContent = css;
  (doc.head ?? doc.documentElement).appendChild(style);
}

export function useFrameLinks(
  ref: RefObject<HTMLIFrameElement | null>, key: string, prefix: string, creator: string | null,
  setLoaded?: (key: string | null) => void,
): void {
  const router = useRouter();
  useEffect(() => {
    const frame = ref.current;
    if (!frame) return;
    const stop = onFrameReady(frame, (doc) => {
      const unroute = routeFrameLinks(doc, prefix, creator, (href) => router.push(href));
      if (doc.readyState === "complete" && doc.URL !== "about:blank") setLoaded?.(key);
      return unroute;
    });
    return () => {
      stop();
      setLoaded?.(null);
    };
  }, [ref, key, prefix, creator, router, setLoaded]);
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
