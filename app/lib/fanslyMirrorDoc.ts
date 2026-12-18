"use client";

import type { RefObject } from "react";

import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { nonBlank as str, swapMirrorText, useMirrorDoc, type MirrorDocArgs } from "@/lib/mirrorDoc";
import type { OfMe } from "@/lib/ofMe";

export const FANSLY_LIGHT_CLASS = "bright-theme";
export const FANSLY_CHROME_STYLE_ID = "oi-fansly-chrome";
const FANSLY_CHROME_CSS = "[data-oi-nav]{display:none!important}.middle-side{margin-left:0!important}";

const PH = { username: "yourmodel", name: "Your Model" };
const PH_RE = new RegExp(`${PH.username}|${PH.name}`, "g");

type Me = Pick<OfMe, "username" | "name" | "avatar" | "header">;

function setImage(el: HTMLElement, url: string) {
  if (el.localName === "img") el.setAttribute("src", url);
  else el.style.backgroundImage = `url("${url}")`;
}

export function prepareFanslyDoc(doc: Document, args: MirrorDocArgs<Me>): void {
  if (!doc.getElementById(FANSLY_CHROME_STYLE_ID)) {
    const style = doc.createElement("style");
    style.id = FANSLY_CHROME_STYLE_ID;
    style.textContent = FANSLY_CHROME_CSS;
    (doc.head ?? doc.documentElement).appendChild(style);
  }
  doc.documentElement.classList.toggle(FANSLY_LIGHT_CLASS, !args.dark);
  if (!args.me || !doc.body) return;
  const { me, accountId } = args;

  const username = str(me.username);
  const name = str(me.name);
  swapMirrorText(doc, [doc.body], (t) => t.replace(PH_RE, (m) => (m === PH.username ? username : name) ?? m));
  const avatar = str(me.avatar);
  if (avatar) for (const el of doc.querySelectorAll<HTMLElement>("[data-oi-avatar]")) setImage(el, proxyImage(avatar, accountId, null, thumbWidth(136), "cover"));
  const header = str(me.header);
  if (header) for (const el of doc.querySelectorAll<HTMLElement>("[data-oi-banner]")) setImage(el, proxyImage(header, accountId, null, thumbWidth(780)));
}

export function useFanslyDoc(ref: RefObject<HTMLIFrameElement | null>, src: string, accountId: string | null): void {
  useMirrorDoc(ref, src, accountId, prepareFanslyDoc);
}
