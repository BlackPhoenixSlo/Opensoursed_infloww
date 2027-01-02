import { parseJSON, persistJSON, readJSON } from "./persist";
import { createStoredValue } from "./storageSync";
import { POPOUT_MODE_ROUTES } from "@/lib/chatSlots";
import type { FanId } from "@/lib/fanId";

export const SETTINGS_KEY = "chatterly:money-rail:settings:v1";
export const SMALL_ROW_CHOICES = [0, 1, 2, 3, 4] as const;
export const BIG_ROW_CHOICES = [5, 6, 7, 8] as const;

export const SURFACE_VALUES = ["inbox", "popup", "group", "other"] as const;

export type Surface = (typeof SURFACE_VALUES)[number];

export const onMessagesProSurface = (s: Surface) => s === "inbox" || s === "popup";

export function surfaceOf(pathname: string | null): Surface {
  if (pathname?.startsWith("/group")) return "group";
  if (pathname === "/messages-pro" || (pathname !== null && POPOUT_MODE_ROUTES.has(pathname))) return "inbox";
  if (pathname?.startsWith("/messages-pro/")) return "popup";
  return "other";
}

export interface RailSettings {
  smallRows: number;
  bigRows: number;
  accounts: string[] | null;
  surfaces: Surface[] | null;
}

export const DEFAULT_SETTINGS: RailSettings = {
  smallRows: 1,
  bigRows: 6,
  accounts: null,
  surfaces: ["inbox", "group"],
};

function clampChoice(v: unknown, choices: readonly number[], fallback: number): number {
  return typeof v === "number" && choices.includes(v) ? v : fallback;
}

// Empty and complete picks both mean everywhere: a rail hidden on every surface has its only un-hide control inside itself.
export function parseSurfaces(v: unknown): Surface[] | null {
  if (!Array.isArray(v)) return null;
  const picked = SURFACE_VALUES.filter((s) => v.includes(s));
  return picked.length > 0 && picked.length < SURFACE_VALUES.length ? picked : null;
}

export function railVisibleOn(settings: RailSettings, surface: Surface): boolean {
  return !settings.surfaces || settings.surfaces.includes(surface);
}

export function withRailOn(settings: RailSettings, surface: Surface, on: boolean): RailSettings {
  const current = settings.surfaces ?? SURFACE_VALUES;
  const next = on ? [...current, surface] : current.filter((s) => s !== surface);
  return { ...settings, surfaces: parseSurfaces(next) };
}

function normalizeSettings(p: Partial<RailSettings>): RailSettings {
  return {
    smallRows: clampChoice(p.smallRows, SMALL_ROW_CHOICES, DEFAULT_SETTINGS.smallRows),
    bigRows: clampChoice(p.bigRows, BIG_ROW_CHOICES, DEFAULT_SETTINGS.bigRows),
    accounts:
      // An empty array would be a permanently blank rail; treat as all, same as null.
      Array.isArray(p.accounts) && p.accounts.length > 0
        ? p.accounts.filter((a): a is string => typeof a === "string")
        : null,
    surfaces:
      // null = user chose everywhere; missing = a save from before surfaces existed, so the house default.
      p.surfaces === null
        ? null
        : Array.isArray(p.surfaces)
          ? parseSurfaces(p.surfaces)
          : DEFAULT_SETTINGS.surfaces,
  };
}

function decodeSettings(raw: string | null): RailSettings {
  const p = parseJSON<Partial<RailSettings>>(raw);
  return p ? normalizeSettings(p) : DEFAULT_SETTINGS;
}

export const SETTINGS_EVENT = "chatterly:money-rail:settings";

// null = not read yet: server and first client render can't know the pick, so callers must not decide on it.
const stored = createStoredValue<RailSettings | null>(SETTINGS_KEY, SETTINGS_EVENT, null, decodeSettings, (s) => JSON.stringify(s));

export const readSettings = () => stored.read() ?? DEFAULT_SETTINGS;
export const { set: writeSettings, use: useRailSettings } = stored;
export const updateSettings = (fn: (cur: RailSettings) => RailSettings) => stored.update((cur) => fn(cur ?? DEFAULT_SETTINGS));
export const setRailOn = (surface: Surface, on: boolean) => updateSettings((cur) => withRailOn(cur, surface, on));

export function resolveRailAccounts(
  settings: RailSettings,
  active: readonly { id: string }[],
): string[] {
  const activeIds = active.map((a) => a.id);
  if (!settings.accounts) return activeIds;
  const picked = activeIds.filter((id) => settings.accounts!.includes(id));
  return picked.length > 0 ? picked : activeIds;
}


export interface DockState {
  open: boolean;
  x: number | null;
  y: number | null;
  anchor: "top" | "bottom";
}

export const DEFAULT_DOCK: DockState = { open: false, x: null, y: null, anchor: "bottom" };

function stateKey(surface: Surface): string {
  return `chatterly:money-rail:v2:${surface}`;
}

export function readDock(surface: Surface): DockState {
  const p = readJSON<Partial<DockState>>(stateKey(surface));
  if (!p) return DEFAULT_DOCK;
  return {
    open: p.open === true,
    x: typeof p.x === "number" && Number.isFinite(p.x) ? p.x : null,
    y: typeof p.y === "number" && Number.isFinite(p.y) ? p.y : null,
    anchor: p.anchor === "bottom" ? "bottom" : "top",
  };
}

export function writeDock(surface: Surface, s: DockState): void {
  persistJSON(stateKey(surface), s);
}


if (typeof window !== "undefined") {
  try { window.localStorage.removeItem("chatterly:money-rail:snapshot:v1"); } catch { }
}

export interface NotificationUser {
  id?: FanId;
  name?: string;
  username?: string;
  avatar?: string;
  displayName?: string | null;
}
export interface NotificationItem {
  id?: number | string;
  type?: string;
  text?: string;
  description?: string;
  createdAt?: string;
  user?: NotificationUser;
  fromUser?: NotificationUser;
  replacePairs?: Record<string, string>;
  cents?: number;
  currency?: string | null;
  [k: string]: unknown;
}
export type LiveRow = NotificationItem & { alsoIds?: readonly string[] };

export const rowIds = (r: LiveRow): readonly string[] => [...(r.id == null ? [] : [String(r.id)]), ...(r.alsoIds ?? [])];

export const SEEN_KEY = "chatterly:money-rail:seen:v1";

export function unseenCountOf(items: readonly { ts: number }[], seenTs: number): number {
  let n = 0;
  for (const it of items) if (it.ts > seenTs) n++;
  return n;
}
