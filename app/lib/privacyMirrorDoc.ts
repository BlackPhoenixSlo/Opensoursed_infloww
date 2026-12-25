"use client";

import type { RefObject } from "react";

import { nonBlank as str, swapMirrorText, useMirrorDoc, type MirrorDocArgs } from "@/lib/mirrorDoc";
import type { OfMe } from "@/lib/ofMe";

const LIGHT = "light-mode";
const DARK = "dark-mode";
const APP_WC = ".app-wc";

const PH_RE = /(?<!\p{L})(?:(yourmodel)|Your\s+Model)(?!\p{L})/gu;

const shadowRoots = (root: Document | ShadowRoot): ShadowRoot[] =>
  [...root.querySelectorAll("*")].flatMap((el) => (el.shadowRoot ? [el.shadowRoot, ...shadowRoots(el.shadowRoot)] : []));

function setTheme(doc: Document, dark: boolean) {
  const html = doc.documentElement;
  html.setAttribute("data-theme", dark ? "dark" : "light");
  html.classList.toggle(DARK, dark);
  html.classList.toggle(LIGHT, !dark);
  doc.body.classList.toggle(LIGHT, !dark);
  for (const r of shadowRoots(doc)) for (const el of new Set([...r.children, ...r.querySelectorAll(APP_WC)])) el.classList.toggle(DARK, dark);
}

function endChatSkeleton(doc: Document) {
  for (const r of shadowRoots(doc)) for (const el of r.querySelectorAll(".vac-rooms-container > .skeleton-wrapper")) {
    el.className = "vac-list-empty";
    el.textContent = "Chats are in Messages Pro.";
  }
}

export function preparePrivacyDoc(doc: Document, args: MirrorDocArgs<Pick<OfMe, "username" | "name">>): void {
  if (!doc.documentElement) return;
  setTheme(doc, args.dark);
  endChatSkeleton(doc);
  const username = args.me && str(args.me.username);
  const name = args.me && str(args.me.name);
  swapMirrorText(doc, [doc, ...shadowRoots(doc)], (t) => t.replace(PH_RE, (m, u?: string) => (u ? username : name) ?? m));
}

export function usePrivacyDoc(ref: RefObject<HTMLIFrameElement | null>, src: string, accountId: string | null): void {
  useMirrorDoc(ref, src, accountId, preparePrivacyDoc);
}
