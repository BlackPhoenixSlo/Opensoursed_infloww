"use client";

import type { RefObject } from "react";

import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { addMirrorStyle, nonBlank as str, swapMirrorText, useMirrorDoc, type MirrorDocArgs } from "@/lib/mirrorDoc";
import type { OfMe } from "@/lib/ofMe";

const CHROME_STYLE_ID = "oi-loyalfans-chrome";
const BAR = "56px";
const TALL = `{height:calc(100vh + ${BAR})!important}`;
const CHROME_CSS = [
  "[data-oi-nav],app-header header{display:none!important}",
  `app-root{margin-top:-${BAR}!important}`,
  `.messages-container,app-messages,app-messages .mat-drawer-container,app-manage-creator-lists,app-manage-creator-lists section,.broadcast-container,app-tube-marketing .wrapper,app-stats-and-analytics${TALL}`,
  ".head-nav,.image-store__header{top:0!important}",
  "app-manage-creator-lists aside,.automation-preview-wrapper{top:0!important;height:100vh!important;max-height:none!important}",
  ".sidebar-cards-wrapper{top:24px!important}",
  ".swiper{overflow-x:auto!important;scroll-snap-type:x mandatory;scrollbar-width:none}.swiper-wrapper{transform:none!important}.swiper-slide{width:100%!important;scroll-snap-align:start}",
  ".creators-virtual-scroll-grid .scroll-placeholder{display:none!important}.creators-virtual-scroll-grid .grid-container{position:relative!important}",
  "body>.tooltip{display:none!important}.messages-aside-settings-container{background-color:var(--bg)!important}",
  "@media(min-width:1000px) and (max-width:1279.98px){.messages-content-user .messages-user.active{position:static!important;inset:auto!important;z-index:auto!important;width:min(340px,calc(100vw - 702px))!important;flex-shrink:0}.messages-content-user .messages-user.active .messages-user-wrapper{width:100%!important}}",
  "@media(max-width:1290px){.creators-virtual-scroll-grid .grid-container{--grid-columns:4!important}}@media(max-width:1040px){.creators-virtual-scroll-grid .grid-container{--grid-columns:3!important}}",
  "@media(max-width:790px){.creators-virtual-scroll-grid .grid-container{grid-template-columns:repeat(2,minmax(0,1fr))!important}}",
  "@media(max-width:1023px){.settings-content .new-title{display:flex!important;padding:0 10px!important}}",
  "@media(max-width:999.98px){",
  ".cdk-overlay-connected-position-bounding-box{left:8px!important;right:8px!important;width:auto!important;align-items:flex-end!important}",
  ".cdk-overlay-connected-position-bounding-box>.cdk-overlay-pane{left:auto!important;right:0!important;max-width:100%!important}",
  "}",
  "@media(max-width:767px){",
  "app-manage-creator-lists div.wrapper{top:0!important}.mobile-messages-container{top:0!important;height:100vh!important}",
  "app-stats-and-analytics{flex-direction:column;height:auto!important;padding:64px 8px 20px!important}",
  "app-stats-and-analytics>nav{width:100%!important}app-stats-and-analytics>main,app-stats-and-analytics>main>*{height:auto!important;overflow:visible!important}",
  "app-stats-and-analytics .expanded .widgets{grid-template-columns:minmax(0,1fr)!important}app-stats-and-analytics .expanded .widgets>*{grid-column:1!important;grid-row:auto!important}app-stats-and-analytics .kpis{display:grid!important;grid-template-columns:1fr 1fr!important}",
  ".settings-wrapper .lmf-container{display:flex!important;flex-direction:column!important}",
  ".settings-wrapper .left-col,app-stats-and-analytics>nav{order:1}.settings-wrapper .settings-content:has(app-profile){order:2}",
  "app-summary .main-container{display:block!important}app-summary .main-container>*{width:auto!important;margin-bottom:12px}",
  "app-mass-message-sidebar{display:none!important}",
  "}",
].join("");

const CAPTURED_MIDDLE = 720;

function anchorMenus(doc: Document): void {
  const box = ".cdk-overlay-connected-position-bounding-box";
  for (const el of doc.querySelectorAll<HTMLElement>(`${box},${box}>.cdk-overlay-pane`)) {
    const { style } = el;
    if (parseFloat(style.right) > CAPTURED_MIDDLE) Object.assign(style, { left: "0px", right: "auto" });
    else if (el.matches(box) && parseFloat(style.left) > CAPTURED_MIDDLE) Object.assign(style, { left: "auto", right: "0px" });
  }
}

const PLACEHOLDER = /@yourmodel/g;
const HANDLE_SPOTS = ".user-handle,.user-info__slug,.username-field-wrapper";

type Me = Pick<OfMe, "username" | "name" | "avatar">;

export function prepareLoyalfansDoc(doc: Document, args: MirrorDocArgs<Me>): void {
  const { dark } = args;
  addMirrorStyle(doc, CHROME_STYLE_ID, CHROME_CSS);
  doc.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
  doc.documentElement.classList.toggle("dark", dark);
  doc.body.classList.toggle("darkMode", dark);
  anchorMenus(doc);
  if (!args.me) return;
  const { me, accountId } = args;

  const username = str(me.username);
  const handle = username && `@${username}`;
  const name = str(me.name);
  swapMirrorText(doc, [doc.body], (t, el) => t.replace(PLACEHOLDER, (m) => (el?.closest(HANDLE_SPOTS) ? handle : name) ?? m));
  const avatar = str(me.avatar);
  if (avatar) for (const el of doc.querySelectorAll("[data-oi-avatar]")) el.setAttribute("src", proxyImage(avatar, accountId, null, thumbWidth(136), "cover"));
}

export function useLoyalfansDoc(ref: RefObject<HTMLIFrameElement | null>, src: string, accountId: string | null): void {
  useMirrorDoc(ref, src, accountId, prepareLoyalfansDoc);
}
