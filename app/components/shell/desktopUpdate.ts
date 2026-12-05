import { isOlderVersion, LATEST_DESKTOP_VERSION } from "@/lib/desktopVersion";

export const VERSION_URL = "/download/version.json";

export type Platform = "darwin" | "win32" | "linux";

export interface UpdateInfo {
  version: string;
  scripts: Partial<Record<Platform, string>>;
}

export interface UpdateState {
  info: UpdateInfo | null;
  open: boolean;
  copied: boolean;
}

export type Action =
  | { type: "loaded"; info: UpdateInfo }
  | { type: "toggle" }
  | { type: "copied" }
  | { type: "copyFaded" };

export const INITIAL_UPDATE: UpdateState = { info: null, open: false, copied: false };

export const FALLBACK_INFO: UpdateInfo = { version: LATEST_DESKTOP_VERSION, scripts: {} };

export function updateReducer(state: UpdateState, action: Action): UpdateState {
  switch (action.type) {
    case "loaded":
      return { ...state, info: action.info };
    case "toggle":
      return { ...state, open: !state.open, copied: false };
    case "copied":
      return state.open ? { ...state, copied: true } : state;
    case "copyFaded":
      return state.copied ? { ...state, copied: false } : state;
  }
}

const PLATFORMS: readonly Platform[] = ["darwin", "win32", "linux"];

export function asPlatform(p: string | undefined): Platform | null {
  return PLATFORMS.includes(p as Platform) ? (p as Platform) : null;
}

export function parseUpdateInfo(raw: unknown): UpdateInfo | null {
  if (!raw || typeof raw !== "object") return null;
  const { version, scripts } = raw as { version?: unknown; scripts?: unknown };
  if (typeof version !== "string" || !/^\d+\.\d+\.\d+$/.test(version)) return null;
  const out: UpdateInfo["scripts"] = {};
  if (scripts && typeof scripts === "object") {
    for (const p of PLATFORMS) {
      const s = (scripts as Record<string, unknown>)[p];
      if (typeof s === "string" && /^\/download\/(?![\w.-]*\.\.)\w[\w.-]*$/.test(s)) out[p] = s;
    }
  }
  return { version, scripts: out };
}

export function updateCommand(info: UpdateInfo, platform: Platform | null, origin: string): string | null {
  const script = platform && info.scripts[platform];
  if (!script) return null;
  try {
    const url = new URL(origin);
    if (url.protocol !== "https:" || url.origin !== origin) return null;
  } catch {
    return null;
  }
  return platform === "win32" ? `irm ${origin}${script} | iex` : `curl -fsSL ${origin}${script} | bash`;
}

export const SHELL_NAME: Record<Platform, string> = { darwin: "Terminal", win32: "PowerShell", linux: "a terminal" };

export function needsUpdate(installed: string | undefined, info: UpdateInfo | null, closedFor: string | null): boolean {
  return info !== null && closedFor !== info.version && isOlderVersion(installed, info.version);
}
