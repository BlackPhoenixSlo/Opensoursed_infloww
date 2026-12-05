"use client";

import { useSyncExternalStore } from "react";

type ListenerHandle = { remove: () => Promise<void> };
type PermissionState = { receive: "granted" | "denied" | "prompt" | "prompt-with-rationale" };

declare global {
  interface Window {
    Capacitor?: {
      isNativePlatform?: () => boolean;
      getPlatform?: () => string;
      Plugins: {
        PushNotifications?: {
          checkPermissions(): Promise<PermissionState>;
          requestPermissions(): Promise<PermissionState>;
          register(): Promise<void>;
          addListener(
            event: "registration",
            cb: (token: { value: string }) => void,
          ): ListenerHandle | Promise<ListenerHandle>;
          addListener(
            event: "registrationError",
            cb: (err: { error: string }) => void,
          ): ListenerHandle | Promise<ListenerHandle>;
          addListener(
            event: "pushNotificationActionPerformed",
            cb: (action: { actionId: string; notification: { data?: Record<string, unknown> } }) => void,
          ): ListenerHandle | Promise<ListenerHandle>;
          addListener(
            event: "pushNotificationReceived",
            cb: (notification: unknown) => void,
          ): ListenerHandle | Promise<ListenerHandle>;
        };
        Share?: { share(opts: { url?: string; title?: string; text?: string }): Promise<unknown> };
        AndroidShell?: {
          saveFile?: (file: { name: string; mime: string; data: string }) => Promise<{ name?: string; folder?: string } | undefined>;
          info?: () => Promise<{ pushReady?: unknown } | undefined>;
        };
      };
    };
    SHELL_LEAVE_TO?: unknown;
    SHELL_SERVER_URL?: string;
  }
}

export function inNativeShell(): boolean {
  return typeof window !== "undefined" && window.Capacitor?.isNativePlatform?.() === true;
}

export function nativePlatform(): "ios" | "android" | null {
  if (!inNativeShell()) return null;
  const p = window.Capacitor?.getPlatform?.();
  return p === "ios" || p === "android" ? p : null;
}

export async function nativeShare(url: string): Promise<boolean> {
  const share = inNativeShell() ? window.Capacitor?.Plugins.Share : undefined;
  if (!share) return false;
  await share.share({ url });
  return true;
}

function isHttpUrl(text: string): boolean {
  if (/\s/.test(text)) return false;
  try {
    const { protocol } = new URL(text);
    return protocol === "http:" || protocol === "https:";
  } catch {
    return false;
  }
}

export async function shareOrCopy(text: string): Promise<"shared" | "copied" | null> {
  // browsers must reach writeText before any await: Safari drops clipboard writes outside the click
  if (inNativeShell() && isHttpUrl(text)) {
    try {
      if (await nativeShare(text)) return "shared";
    } catch { }
  }
  if (!navigator.clipboard?.writeText) return null;
  await navigator.clipboard.writeText(text);
  return "copied";
}

const LEFT_SERVER = "native-shell:left-server";

export function navigateToServer(to: string): void {
  try {
    window.sessionStorage.setItem(LEFT_SERVER, to);
  } catch { }
  window.location.replace(to);
}

export function leaveTarget(raw: unknown, here: string, loaded?: string): string | null {
  if (typeof raw !== "string") return null;
  try {
    const to = new URL(raw);
    if ((to.protocol !== "https:" && to.protocol !== "http:") || to.username || to.password) return null;
    const at = new URL(here);
    const old = loaded ? new URL(loaded) : null;
    const isSubdomainOf = (server: URL) => at.protocol === server.protocol && at.port === server.port
      && at.hostname.endsWith(`.${server.hostname}`);
    const stillOnOld = old && old.origin !== to.origin && (at.origin === old.origin || isSubdomainOf(old));
    if (to.origin === at.origin || (isSubdomainOf(to) && !stillOnOld)) return null;
    const target = `${to.origin}/`;
    try {
      if (typeof window !== "undefined" && window.sessionStorage.getItem(LEFT_SERVER) === target) return null;
    } catch { }
    return target;
  } catch {
    return null;
  }
}

const MARKER = /(?:^|\s)InflowwwwApp\/([A-Za-z0-9.-]+)(?=\s|$)/;

export function shellTopic(): string | null {
  if (typeof navigator === "undefined") return null;
  return MARKER.exec(navigator.userAgent)?.[1] ?? null;
}

const subscribe = () => () => {};
const serverRendersInShellSoHiddenUiNeverFlashes = () => true;

export function useInNativeShell(): boolean {
  return useSyncExternalStore(subscribe, inNativeShell, serverRendersInShellSoHiddenUiNeverFlashes);
}

const serverRendersBrowserSoShellOnlyUiNeverReachesBrowsers = () => false;

export function useNativeShellConfirmed(): boolean {
  return useSyncExternalStore(subscribe, inNativeShell, serverRendersBrowserSoShellOnlyUiNeverReachesBrowsers);
}

function isBlank(url: string): boolean {
  if (url.trim() === "") return true;
  try {
    return new URL(url).href === "about:blank";
  } catch {
    return false;
  }
}

function sameOrigin(url: string | URL): URL | null {
  try {
    const u = new URL(url, window.location.href);
    return u.origin === window.location.origin ? u : null;
  } catch {
    return null;
  }
}

let uninstall: (() => void) | null = null;

export function install(): () => void {
  if (uninstall) return uninstall;
  if (!inNativeShell()) return () => {};
  const original = window.open;
  const wrapped: typeof window.open = (...args) => {
    const url = String(args[0] ?? "");
    if (isBlank(url)) return null;
    const u = sameOrigin(url);
    if (!u) return original.apply(window, args);
    window.location.assign(u.href);
    return null;
  };
  window.open = wrapped;
  const takeBlankLinkOnWindowBubbleAfterReactHandlers = (e: MouseEvent) => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const a = e.target instanceof Element ? e.target.closest("a") : null;
    if (!(a instanceof HTMLAnchorElement) || a.target.toLowerCase() !== "_blank") return;
    const u = sameOrigin(a.href);
    if (!u) return;
    e.preventDefault();
    window.location.assign(u.href);
  };
  window.addEventListener("click", takeBlankLinkOnWindowBubbleAfterReactHandlers);
  uninstall = () => {
    if (window.open === wrapped) window.open = original;
    window.removeEventListener("click", takeBlankLinkOnWindowBubbleAfterReactHandlers);
    uninstall = null;
  };
  return uninstall;
}
