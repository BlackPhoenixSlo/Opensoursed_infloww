import type { QueryClient } from "@tanstack/react-query";

import REGISTRY from "@/lib/perfKinds.json";

type ProgrammaticReload = "chunk_error" | "deploy_notice" | "stale_build";
const NAV_CAUSES = ["signed_in", "logout", "desktop_main", "username_link"] as const;
export type HardNavCause = typeof NAV_CAUSES[number];
export const DESKTOP_CAUSES = [
  "desktop_crash", "desktop_unresponsive", "desktop_reload", "desktop_capture",
  "desktop_reconnect", "desktop_relaunch", "desktop_open_chat",
] as const;
type DesktopCause = typeof DESKTOP_CAUSES[number];
// unrecorded: a reload no app code asked for (browser reload button / F5); discarded: the browser dropped the tab.
export type ReloadCause = ProgrammaticReload | HardNavCause | DesktopCause | "build_changed" | "unrecorded" | "discarded" | "other";
export const RELOAD_CAUSE_KEY = "chatterly:reload-cause";
const BUILD_KEY = "chatterly:loaded-build";
const CAUSES: readonly string[] = REGISTRY.kinds.tab.reloadCause;

const UA: readonly [RegExp, string][] = [
  [/SamsungBrowser\//, "samsung"],
  [/Edg(?:e|A|iOS)?\//, "edge"],
  [/OPR\/|Opera/, "opera"],
  [/Firefox\/|FxiOS\//, "firefox"],
  [/Chrome\/|CriOS\//, "chrome"],
  [/Safari\//, "safari"],
];

export function uaFamily(ua: string): string {
  return UA.find(([re]) => re.test(ua))?.[1] ?? "other";
}

function note(cause: ReloadCause): void {
  try { sessionStorage.setItem(RELOAD_CAUSE_KEY, `${cause}@${Date.now()}`); } catch { }
}

export function reloadFor(cause: ProgrammaticReload, reload: () => void = () => window.location.reload()): void {
  note(cause);
  reload();
}

export function hardNavFor(cause: HardNavCause, url: string, go: (url: string) => void = (u) => window.location.replace(u)): void {
  note(cause);
  go(url);
}

const MAX_AGE_MS = 30_000;

let bootCause: ReloadCause | undefined;

export function takeReloadCause(
  navType?: string, now = Date.now(), discarded = false, build = process.env.NEXT_PUBLIC_BUILD_ID,
): ReloadCause | undefined {
  bootCause = readReloadCause(navType, now, discarded, build);
  return bootCause;
}

export function invalidateForBootCause(qc: Pick<QueryClient, "invalidateQueries">, cause = bootCause): void {
  if (cause === "desktop_capture") void qc.invalidateQueries({ queryKey: ["accounts"], refetchType: "none" });
}

function readReloadCause(navType: string | undefined, now: number, discarded: boolean, build: string | undefined): ReloadCause | undefined {
  let stored: ReloadCause | undefined;
  let prevBuild: string | null = null;
  try {
    prevBuild = sessionStorage.getItem(BUILD_KEY);
    if (build && build !== prevBuild) sessionStorage.setItem(BUILD_KEY, build);
    const v = sessionStorage.getItem(RELOAD_CAUSE_KEY);
    if (v !== null) sessionStorage.removeItem(RELOAD_CAUSE_KEY);
    const [cause, at] = (v ?? "").split("@");
    const age = now - Number(at);
    const wants = (DESKTOP_CAUSES as readonly string[]).includes(cause) ? ["navigate", "reload"]
      : (NAV_CAUSES as readonly string[]).includes(cause) ? ["navigate"] : ["reload"];
    if (CAUSES.includes(cause) && age >= 0 && age <= MAX_AGE_MS && (navType == null || wants.includes(navType))) {
      stored = cause as ReloadCause;
    }
  } catch { }
  if (!stored && navType === "navigate" && build && prevBuild && prevBuild !== build) return "build_changed";
  if (stored || navType !== "reload") return stored;
  return discarded ? "discarded" : "unrecorded";
}
