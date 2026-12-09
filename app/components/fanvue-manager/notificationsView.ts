import type { ControlId } from "@/lib/fanvueControls";
import type { NotificationType } from "@/lib/fanvueManagerRoute";
import type { NotificationCounts, NotificationsParams } from "@/lib/fanvueReads";

import { pageOffsets, type ListAction, type ListView } from "./fanvueListView";

export const PAYOUTS_LACK = "/notifications/{type}#payouts" satisfies ControlId;

type TabSpec = { label: string } & ({ read: { type?: string } } | { lacks: typeof PAYOUTS_LACK });

export const NOTIFICATION_TABS: Record<NotificationType, TabSpec> = {
  all: { label: "All", read: {} },
  comments: { label: "Comments", read: { type: "commented" } },
  follows: { label: "Follows", read: { type: "followed" } },
  likes: { label: "Likes", read: { type: "favorited" } },
  purchases: { label: "Purchases", read: { type: "purchases" } },
  subscriptions: { label: "Subscriptions", read: { type: "subscribed" } },
  tips: { label: "Tips", read: { type: "tip" } },
  polls: { label: "Polls", read: { type: "poll" } },
  promotions: { label: "Promotions", read: { type: "promotion" } },
  "account-health": { label: "Account health", read: { type: "account_health" } },
  payouts: { label: "Payouts", lacks: PAYOUTS_LACK },
  "at-risk": { label: "At risk", read: { type: "at_risk" } },
};

const readOf = (tab: NotificationType) => {
  const spec = NOTIFICATION_TABS[tab];
  return "read" in spec ? spec.read : null;
};

export const isReadable = (tab: NotificationType): boolean => readOf(tab) !== null;

export type NotificationsView = ListView<NotificationType, "all", "newest">;

export const NOTIFICATIONS_PAGE = 20;

export const notificationsInitial = (tab: NotificationType): NotificationsView =>
  ({ tab, filter: "all", search: "", sort: "newest", range: null, cursor: null });

export function buildNotificationsQuery(v: NotificationsView): NotificationsParams[] | null {
  const read = readOf(v.tab);
  if (!read) return null;
  return pageOffsets(v.cursor, NOTIFICATIONS_PAGE).map((offset) => ({ limit: NOTIFICATIONS_PAGE, offset, ...read }));
}

export const notificationsMore = (loadedPages: number): ListAction<NotificationsView> =>
  ({ type: "more", cursor: loadedPages * NOTIFICATIONS_PAGE });

export function unreadOf(counts: NotificationCounts | undefined, tab: NotificationType): number {
  const read = readOf(tab);
  if (!read) return 0;
  const n = Number(counts?.[read.type ?? "all"]);
  return Number.isFinite(n) && n > 0 ? n : 0;
}
