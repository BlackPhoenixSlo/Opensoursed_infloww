import { plainRefusal } from "@/lib/refusalDetail";

const TAKEN_ID = "Another Creator on a different platform already uses this account id. Ask the owner.";
const NO_PROXY = "This Creator has no proxy. Add one first, then try again.";
const RETRY_SOON = "The server isn't ready yet. Try again in a minute.";
const UPDATING = "The server is updating. Try again in a minute.";
const DELETING = "This Creator is still being deleted. Try again in a few minutes.";

const CODE_TEXT = new Map<string, string>([
  ["not_owner", "This Creator isn't yours to link here. Refresh the page; if it stays, ask the owner."],
  ["held_elsewhere", "This Creator is held by another agency."],
  ["left", "This Creator was removed. Ask the owner to add them again."],
  ["lives_in_cell", "This Creator is already set up on another server. Refresh the page, then try again."],
  ["PlatformCollision", TAKEN_ID],
  ["platform_collision", TAKEN_ID],
  ["purge_running", DELETING],
  ["no_proxy_refused", NO_PROXY],
  ["proxy_binding_conflict", "Another Creator just took that proxy. Try again."],
  ["proxy_binding_inventory_pending", RETRY_SOON],
  ["placement_unavailable", RETRY_SOON],
  ["control_unreachable", RETRY_SOON],
  ["platform_not_admitted", "This platform isn't turned on for this server yet. Ask the owner."],
  ["bad_reservation", "The server couldn't read this account id. Copy the session again, then paste it."],
  ["writes_paused", UPDATING],
  ["cell_held", UPDATING],
]);

export const refusalCodeText = (code: string): string | null => CODE_TEXT.get(code) ?? null;

const refusedCode = (code: string) => `The server refused this (${code}). Ask the owner.`;

export function connectRefusal(status: number, body: unknown): string | null {
  const said = plainRefusal({ status, body })?.text;
  if (said !== undefined) {
    const bare = typeof (body as { detail?: unknown } | null)?.detail === "string" && /^[A-Za-z0-9_:]+$/.test(said);
    return refusalCodeText(said) ?? (bare ? refusedCode(said) : said);
  }
  const code = (body as { detail?: { error?: unknown } | null } | null)?.detail?.error;
  if (typeof code !== "string" || !code) return null;
  return refusalCodeText(code) ?? refusedCode(code);
}

export const refusalOrRaw = (status: number, body: unknown): string =>
  connectRefusal(status, body) ?? (typeof body === "string" ? body : JSON.stringify(body ?? null, null, 2));
