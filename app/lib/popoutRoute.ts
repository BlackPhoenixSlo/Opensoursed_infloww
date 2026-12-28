import type { MouseEvent } from "react";

import { POPOUT_MODE_ROUTES } from "@/lib/chatSlots";
import type { FanId } from "@/lib/fanId";
import { inNativeShell } from "@/lib/nativeShell";

export function fanDeepLinkHref(accountId: string, fanId: FanId): string {
  return `/messages-pro/${encodeURIComponent(accountId)}/${fanId}`;
}

export function isPopoutRoute(pathname: string): boolean {
  return pathname === "/messages-pro" || pathname.startsWith("/messages-pro/") || POPOUT_MODE_ROUTES.has(pathname);
}

export function rendersAlone(pathname: string, native: boolean): boolean {
  return !native && isPopoutRoute(pathname);
}

export function hasCreatorColumn(pathname: string): boolean {
  return pathname === "/of-manager" || pathname.startsWith("/of-manager/");
}

export const isFanvuePath = (pathname: string): boolean =>
  pathname === "/fanvue-manager" || pathname.startsWith("/fanvue-manager/");

export const isLoyalfansPath = (pathname: string): boolean =>
  pathname === "/loyalfans-manager" || pathname.startsWith("/loyalfans-manager/");

export const POPOUT_WINDOW = "messages-pro";
export const POPOUT_FEATURES = "popup,width=1470,height=915";
const POPOUT_RAISE_MS = 300;
let popoutRaiseTimer: number | undefined;

export function openPopout(href: string): void {
  window.clearTimeout(popoutRaiseTimer);
  const w = window.open("", POPOUT_WINDOW, POPOUT_FEATURES);
  let showing: string | null = null;
  let query = "";
  try {
    if (w) {
      showing = w.location.pathname;
      query = w.location.search;
    }
  } catch {}
  if (!w || showing === null) {
    window.open(href, POPOUT_WINDOW, POPOUT_FEATURES);
    return;
  }
  const elsewhere = href === "/messages-pro" ? POPOUT_MODE_ROUTES.has(showing) : `${showing}${query}` !== href;
  const wasOpen = isPopoutRoute(showing);
  if (!wasOpen || elsewhere) w.location.href = href;
  w.focus();
  if (wasOpen) popoutRaiseTimer = window.setTimeout(() => {
    popoutRaiseTimer = undefined;
    if (w.closed) {
      window.open(href, POPOUT_WINDOW, POPOUT_FEATURES);
      return;
    }
    try {
      if (w.document.hasFocus()) return;
    } catch {}
    if (window.fasttShell?.isDesktop === true) window.open(elsewhere ? href : `${showing}${query}`, "_blank");
    else if (elsewhere) {
      w.close();
      window.open(href, POPOUT_WINDOW, POPOUT_FEATURES);
    }
  }, POPOUT_RAISE_MS);
}

export function onPopoutClick(e: MouseEvent, href: string): void {
  if (inNativeShell() || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  openPopout(href);
}
