import { pillTotal, type LeakCounts, type LeakPill } from "./leakView";

export type RemovalStatus = "none" | "unknown" | "pending" | "active" | "former";
export type RemovalView = "offer" | "hidden" | "starting" | "track" | "past";

export type Removal = {
  status: RemovalStatus;
  view: RemovalView;
  notices_updated_at: string | null;
  stale: boolean;
  counts: Record<string, number> | null;
  offer_snoozed_until: string | null;
};

export type OfferAngle = "came_back" | "cached" | "live_30d" | "new_week" | "visible" | "clean";

export type RemovalOffer = { contact_url: string; angle: OfferAngle; n: number };

export const CONTACT_CTA = "Contact us to start removal";
export const CONTACT_HELP = "Opens a message to the Removal team";
export const INACTIVE_BODY = "Removal is done personally by the Removal team. They check every Leak is correct with you first, "
  + "then file and follow up each takedown. There is nothing to switch on here.";
export const ACTIVE_TITLE = "Removal active — managed by the Removal team";
export const ACTIVE_BODY = "They check each Leak, file the notices and follow up. Counts update after each daily check.";
export const MESSAGE_TEAM = "Message the Removal team";
export const POPUP_BODY = "These were found automatically by bots searching Google, Mega and pirate sites, so some may be wrong. "
  + "The Removal team personally checks every Leak with you before any takedown is filed.";
export const POPUP_HELP = "Opens a message to the Removal team. Nothing is filed until you agree.";
export const NOT_NOW = "Not now";
export const REMOVAL_STARTING = "Removal starting";
export const NOTICES_NEVER = "Notices not updated yet";

const LEAD: Record<Exclude<OfferAngle, "clean">, (n: number) => string> = {
  came_back: (n) => (n === 1 ? "1 leak came back" : `${n} leaks came back`) + " in the last 30 days.",
  cached: (n) => (n === 1 ? "1 leak is gone from the site but still shows" : `${n} leaks are gone from the site but still show`) + " in Google.",
  live_30d: (n) => (n === 1 ? "1 leak has been up" : `${n} leaks have been up`) + " for 30 days or more.",
  new_week: (n) => (n === 1 ? "1 new leak" : `${n} new leaks`) + " this week.",
  visible: (n) => (n === 1 ? "1 leak is up" : `${n} leaks are up`) + " right now.",
};

export const leadLine = (o: RemovalOffer): string =>
  o.angle === "clean" ? "No live leaks found. The Removal team also handles removals if you need them." : LEAD[o.angle](o.n);

export const firstName = (name: string) => name.trim().split(/\s+/)[0] || name;

export const canOffer = (removal: Removal | null, offer: RemovalOffer | null): offer is RemovalOffer =>
  !!offer && !!removal && removal.view !== "hidden" && !removal.offer_snoozed_until;

export const showRemovalArea = (removal: Removal | null, offer: RemovalOffer | null): removal is Removal =>
  !!removal && removal.view !== "hidden" && (removal.view !== "offer" || !canOffer(removal, offer));

export const inactiveTitle = (name: string) => `Removal is not active for ${firstName(name)}`;

export const popupTitle = (name: string) => `Start removal for ${name}`;

export type FoundCounts = Pick<LeakCounts, LeakPill>;

export function foundLine(c: FoundCounts): [string, string] {
  const total = pillTotal(c);
  return [`${total} ${total === 1 ? "Leak" : "Leaks"} found`, `${c.live} live`];
}

const TILE: [string, string][] = [
  ["noticed", "Notices sent"], ["gone_after_notice", "Gone after notice"], ["live_after_notice", "Still up after notice"],
  ["came_back_30d", "Came back"],
];

export const trackTiles = (counts: Record<string, number> | null): [string, number][] =>
  counts ? TILE.filter(([k]) => typeof counts[k] === "number").map(([k, label]) => [label, counts[k]]) : [];

export function removalSummary(rows: { name: string; service_status: RemovalStatus | null }[]): string | null {
  const known = rows.filter((r): r is typeof r & { service_status: RemovalStatus } =>
    r.service_status != null && r.service_status !== "unknown");
  if (!known.length) return null;
  const names = (s: RemovalStatus[]) => known.filter((r) => s.includes(r.service_status)).map((r) => firstName(r.name)).join(", ");
  const on = known.filter((r) => r.service_status === "active");
  const starting = names(["pending"]);
  const off = names(["none", "former"]);
  return [
    `Active for ${on.length} of ${known.length} ${known.length === 1 ? "Creator" : "Creators"}`
      + `${on.length ? ` (${names(["active"])})` : ""}, managed by the Removal team.`,
    starting && `Removal starting for ${starting}.`,
    off && `Removal for ${off} starts only after you contact them.`,
  ].filter(Boolean).join(" ");
}

export const hiddenUntil = (day: string) => `Removal offer hidden until ${day}.`;
