import { createContext, createElement, useContext, useMemo, type ReactNode } from "react";

import type { FanChatMediaItem, FanChatMediaPage } from "@/hooks/useFanChatMedia";
import type { OfTrackingLink, OfTrackingResult } from "@/hooks/useGrowth";
import type { IngestHealthResp } from "@/hooks/useStats";
import type { RevenueResp } from "@/lib/cellStats";
import type { FanId } from "@/lib/fanId";
import { fixtureFanvueReads } from "@/lib/fanvueFixtures";
import type { OfMe } from "@/lib/ofMe";
import type { CollectionList } from "@/lib/ofMirrorCollections";
import type { MirrorNotification, NotificationCounts } from "@/lib/ofMirrorFeedsNotifications";
import type { QueueItem } from "@/lib/ofMirrorFeedsShared";
import {
  relay, RelayError, type OFChatItem, type OFMessage, type OFMessagesResp, type OFScheduledMessage, type OFUserMini,
  type VaultList, type VaultMediaResp,
} from "@/lib/relay";
import { plainReason } from "@/lib/sendFailure";

export type { IngestHealthResp, NotificationCounts, RevenueResp };
export type MeResp = Omit<OfMe, "canEarn" | "tipsEnabled" | "location" | "website" | "isVerified" | "isVisibleOnline">;
export type ChatLastMessage = Omit<NonNullable<OFChatItem["lastMessage"]>, "isFree" | "price" | "isTip" | "lockedText" | "isOpened">;
export type FanvueChat = Omit<OFChatItem, "lastMessage" | "canSendMessage" | "canNotSendReason" | "hasUnread" | "isOnline" | "withUser"> & {
  withUser: OFChatItem["withUser"] & { isOnline?: boolean };
  hasUnreadMessages?: boolean;
  lastMessage?: ChatLastMessage;
};
export interface ChatsResp { list: FanvueChat[]; hasMore: boolean; scanned?: number }
export type FanvueMessage = Omit<OFMessage, "id" | "fromUser" | "media" | "price" | "isFree" | "isTip" | "lockedText" | "isOpened"> & {
  id: number;
  fromUser: Pick<OFUserMini, "id" | "username">;
  media?: OFMessage["media"];
};
export type MessagesResp = Omit<OFMessagesResp, "list"> & { list: FanvueMessage[] };
export type ChatMediaItem = Omit<FanChatMediaItem, "text" | "isFromQueue" | "mediaCount">;
export type ChatMediaResp = Omit<FanChatMediaPage, "list"> & { list: ChatMediaItem[] };
export type FanvueVaultList = Omit<VaultList, "photosCount" | "videosCount" | "gifsCount" | "audiosCount" | "medias" | "hasMedia">
  & Pick<Partial<VaultList>, "hasMedia">;
export interface VaultListsResp { list: FanvueVaultList[]; hasMore?: boolean }
export type FanvueList = Omit<CollectionList, "id"> & { id: number; type: "custom" | "smart"; usersCount: number };
export interface ListsResp { list: FanvueList[]; hasMore: boolean; gaps?: string[] }
export type FanvueFolder = FanvueList & { isPinnedToChat: boolean; canPinnedToChat: boolean };
export interface FoldersResp { list: FanvueFolder[]; hasMore: boolean }
export type ListUsersResp = Omit<OFUserMini, "avatar">[];
type QueueEntity = Omit<NonNullable<QueueItem["entity"]>, "isMediaReady">;
export type FanvueQueueItem = Omit<QueueItem, "entity" | "isMediaReady"> & { entity?: QueueEntity };
export interface SchedulesResp {
  list: FanvueQueueItem[];
  hasMore?: boolean;
  massQueue?: { list: FanvueMassMessage[]; partial: boolean };
}
export type FanvueMassMessage = Omit<OFScheduledMessage, "userIds" | "lockedText"> & {
  date?: string;
  isCanceled?: boolean;
  canUnsend?: boolean;
  sentCount?: number;
};
export interface MassQueueResp { list: FanvueMassMessage[]; hasMore: boolean }
export type FanvueNotification = Omit<MirrorNotification, "text"> & { id: number };
export interface NotificationsResp { list: FanvueNotification[]; hasMore?: boolean; counts?: NotificationCounts }
type MonthSums = { total_gross?: number | null; total_net?: number | null };
export type PayoutStatsKey = "all" | "subscribes" | "tips" | "chat_messages" | "post";
export interface PayoutStatsResp {
  list: { total?: Partial<Record<PayoutStatsKey, MonthSums>> | null; months?: Record<string, MonthSums | undefined> | null };
}
export interface ChartPoint { date: string; count: number }
export function toCents(dollars: number): number;
export function toCents(dollars: number | null | undefined): number | undefined;
export function toCents(dollars: number | null | undefined): number | undefined {
  return dollars == null ? undefined : Math.round(dollars * 100);
}
export interface EarningsSeries { chartAmount: ChartPoint[]; chartCount: ChartPoint[]; total: number; gross: number; delta: number | null }
export type EarningsSeriesKey = "total" | "subscribes" | "tips" | "chat_messages" | "post";
export type EarningsChartResp = Partial<Record<EarningsSeriesKey, EarningsSeries>>;
export interface TopSpender extends OFUserMini {
  subscribedOnData?: Partial<Record<"totalSumm" | "subscribesSumm" | "tipsSumm" | "messagesSumm" | "postsSumm", number>>;
}
export interface TopSpendersResp { users: TopSpender[]; hasMore: boolean }
export interface SubscribersChartResp {
  subscribes?: ChartPoint[];
  subscribers?: number;
  total?: number | null;
  delta?: number | null;
}
export type FanvueTrackingLink = Omit<OfTrackingLink, "code" | "url_verified" | "end_date" | "is_deleted" | "fans_who_spent" | "tags" | "source"> & { source: "fanvue" };
export type TrackingLinksResp = Omit<OfTrackingResult, "links"> & { links: FanvueTrackingLink[] };
export interface RetentionSnapshot {
  periodStart: string;
  paidActiveFansCount: number;
  paidNewFansCount: number;
  paidChurnedFansCount: number;
  paidFanChurnRate: number;
  revenueCurrent: number | null;
  revenueLost: number | null;
  ltvSimple: number | null;
}
export interface FanRetentionResp { snapshots: RetentionSnapshot[] }
export interface RefundRow {
  date: string;
  gross: number;
  net: number;
  source: string | null;
  postId: number | null;
  user: { id: number; name: string | null; username: string | null } | null;
}
export interface SpendingResp { list: RefundRow[]; nextCursor: string | null; hasMore: boolean }

type Query = Record<string, string | number | undefined>;
export interface PageParams { limit?: number; offset?: number }
export interface ChatsParams extends PageParams {
  order?: "recent" | "old";
  filter?: string;
  list_id?: string;
  query?: string;
}
export interface ChatMediaParams { limit?: number; last_id?: FanId }
export interface MessagesParams { limit?: number; order?: "desc" | "asc"; before_id?: FanId; peek?: 1 }
export interface VaultMediaParams extends PageParams {
  type?: "all" | "photo" | "video" | "gif" | "audio";
  list_id?: FanId;
  sort?: "asc" | "desc";
  field?: string;
  query?: string;
}
export interface SchedulesParams { publish_date?: string; publish_date_end?: string; time_zone?: string; limit?: number; mass_limit?: number }
export interface NotificationsParams extends PageParams { type?: string; include_counts?: 1 }
export interface ChartParams { start?: string; end?: string; filter?: string; by?: string }
export interface PayoutStatsParams { startDate?: string; endDate?: string }
export interface RevenueParams { from: string; to: string; group_by?: "day" | "hour" | "kind"; by_kind?: boolean; include_net?: boolean }
export interface TopSpendersParams { by?: string; start?: string; end?: string; offset?: number }
export interface SpendingParams { start?: string; end?: string; cursor?: string }

export interface FanvueReads {
  me(): Promise<MeResp>;
  chats(p?: ChatsParams): Promise<ChatsResp>;
  chat(fanId: FanId): Promise<FanvueChat>;
  folders(p?: PageParams): Promise<FoldersResp>;
  messages(fanId: FanId, p?: MessagesParams): Promise<MessagesResp>;
  chatMedia(fanId: FanId, p?: ChatMediaParams): Promise<ChatMediaResp>;
  vaultLists(p?: PageParams): Promise<VaultListsResp>;
  vaultMedia(p?: VaultMediaParams): Promise<VaultMediaResp>;
  lists(p?: PageParams): Promise<ListsResp>;
  listUsers(listId: FanId, p?: PageParams): Promise<ListUsersResp>;
  schedules(p?: SchedulesParams): Promise<SchedulesResp>;
  massMessages(p?: PageParams): Promise<MassQueueResp>;
  notifications(p?: NotificationsParams): Promise<NotificationsResp>;
  notificationCount(): Promise<NotificationCounts>;
  revenue(p: RevenueParams): Promise<RevenueResp>;
  payoutStats(p?: PayoutStatsParams): Promise<PayoutStatsResp>;
  earningsChart(p?: ChartParams): Promise<EarningsChartResp>;
  topSpenders(p?: TopSpendersParams): Promise<TopSpendersResp>;
  subscribersChart(p?: ChartParams): Promise<SubscribersChartResp>;
  trackingLinks(): Promise<TrackingLinksResp>;
  fanRetention(): Promise<FanRetentionResp>;
  spending(p?: SpendingParams): Promise<SpendingResp>;
  ingestHealth(): Promise<IngestHealthResp>;
}
export type ReadName = keyof FanvueReads;

const qs = (p: Query) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(p)) if (v !== undefined) q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
};

const pick = <P extends object>(p: P | undefined, keys: readonly (keyof P & string)[]): Query =>
  Object.fromEntries(keys.map((k) => [k, p?.[k] as string | number | undefined]));

const PAGE = ["limit", "offset"] as const;
const CHART = ["start", "end", "filter", "by"] as const;

const seg = (id: FanId) => encodeURIComponent(String(id));

export function relayFanvueReads(accountId: string): FanvueReads {
  const v2 = <T,>(path: string, q: Query = {}, page = false) => relay.get<T>(`/api/of/v2${path}${qs(q)}`,
    page ? { accountId, intent: "explicit", caller: "loadmore" } : { accountId });
  const admin = <T,>(path: string, q: Query = {}) =>
    relay.get<T>(`/admin${path}${qs({ ...q, account_id: accountId })}`);
  return {
    me: () => v2("/users/me"),
    chats: (p) => v2("/chats", pick(p, [...PAGE, "order", "filter", "list_id", "query"]), (p?.offset ?? 0) > 0),
    chat: (fanId) => v2(`/chats/${seg(fanId)}`),
    folders: (p) => v2("/chats/folders", pick(p, PAGE)),
    messages: (fanId, p) => v2(`/chats/${seg(fanId)}/messages`, pick(p, ["limit", "order", "before_id", "peek"])),
    chatMedia: (fanId, p) => v2(`/chats/${seg(fanId)}/media`, pick(p, ["limit", "last_id"])),
    vaultLists: (p) => v2("/vault/lists", { view: "names", ...pick(p, PAGE) }),
    vaultMedia: (p) => v2("/vault/media", pick(p, [...PAGE, "type", "list_id", "sort", "field", "query"])),
    lists: (p) => v2("/lists", pick(p, PAGE)),
    listUsers: (listId, p) => v2(`/lists/${seg(listId)}/users`, pick(p, PAGE)),
    schedules: (p) => v2("/schedules", pick(p, ["publish_date", "publish_date_end", "time_zone", "limit", "mass_limit"])),
    massMessages: (p) => v2("/messages/queue", pick(p, PAGE)),
    notifications: (p) => v2("/users/notifications", pick(p, [...PAGE, "type", "include_counts"])),
    notificationCount: () => v2("/users/notifications/count"),
    revenue: (p) => admin("/stats/revenue", pick(p, ["from", "to", "group_by", "by_kind", "include_net"])),
    payoutStats: (p) => v2("/payouts/stats", pick(p, ["startDate", "endDate"])),
    earningsChart: (p) => v2("/earnings/chart", pick(p, CHART)),
    topSpenders: (p) => v2("/subscriptions/subscribers/top", pick(p, ["by", "start", "end", "offset"])),
    subscribersChart: (p) => v2("/subscriptions/subscribers/chart", pick(p, CHART)),
    trackingLinks: () => admin("/of-tracking-links"),
    fanRetention: () => v2("/insights/fan-retention"),
    spending: (p) => v2("/insights/spending", pick(p, ["start", "end", "cursor"])),
    ingestHealth: () => admin("/ingest/transactions/health"),
  };
}

export type LacksCode = `platform_lacks:${string}`;
export const isLacksCode = (s: string): s is LacksCode => s.startsWith("platform_lacks:");
export type NotBuiltCode = `not_built:${string}`;
const isNotBuiltCode = (s: string): s is NotBuiltCode => s.startsWith("not_built:");

export type ReadFailure =
  | { kind: "lacks"; reason: LacksCode } | { kind: "not_wired"; reason: NotBuiltCode } | { kind: "relink" } | { kind: "error" };

export function readFailure(err: unknown): ReadFailure {
  if (!(err instanceof RelayError)) return { kind: "error" };
  const detail = (err.body as { detail?: unknown } | null)?.detail;
  if (err.status === 501 && typeof detail === "string" && isLacksCode(detail)) {
    return { kind: "lacks", reason: detail };
  }
  if (err.status === 501 && typeof detail === "string" && isNotBuiltCode(detail)) {
    return { kind: "not_wired", reason: detail };
  }
  if (err.status === 502 && (detail as { error?: unknown } | null)?.error === "reauth_required") {
    return { kind: "relink" };
  }
  return { kind: "error" };
}

export function cursorLost(err: unknown): string | null {
  if (!(err instanceof RelayError) || err.status !== 409) return null;
  const detail = (err.body as { detail?: { error?: unknown; message?: unknown } } | null)?.detail;
  if (detail?.error !== "cursor_lost") return null;
  return plainReason(typeof detail.message === "string" ? detail.message : undefined, 409, "Fanvue") ?? null;
}

export const refusalOf = (err: unknown): ReadFailure | undefined => (err ? readFailure(err) : undefined);

export type ReadResp<N extends ReadName> = Awaited<ReturnType<FanvueReads[N]>>;

export function fanvueQuery<N extends ReadName>(
  reads: FanvueReads, accountId: string | null, name: N, ...args: Parameters<FanvueReads[N]>
) {
  return {
    queryKey: ["fanvue-manager", accountId, name, ...args] as const,
    queryFn: () => (reads[name] as (...a: Parameters<FanvueReads[N]>) => Promise<ReadResp<N>>).apply(reads, args),
    enabled: !!accountId,
    staleTime: 60_000,
    retry: false as const,
  };
}

export type FanvueReadsFactory = (accountId: string) => FanvueReads;

export const fanvueFixturesOn = (): boolean => process.env.NEXT_PUBLIC_FANVUE_FIXTURES === "1";

const defaultFactory: FanvueReadsFactory = (accountId) =>
  fanvueFixturesOn() ? fixtureFanvueReads() : relayFanvueReads(accountId);

const FanvueReadsContext = createContext<FanvueReadsFactory>(defaultFactory);

export function FanvueReadsProvider({ factory, children }: { factory: FanvueReadsFactory; children?: ReactNode }) {
  return createElement(FanvueReadsContext.Provider, { value: factory }, children);
}

export function useFanvueReads(accountId: string): FanvueReads {
  const factory = useContext(FanvueReadsContext);
  return useMemo(() => factory(accountId), [factory, accountId]);
}
