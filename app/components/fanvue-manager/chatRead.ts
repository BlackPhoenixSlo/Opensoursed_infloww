import type { QueryClient } from "@tanstack/react-query";

import { redCircle, type RedCircle } from "@/components/chat/redCircle";
import type { FanId } from "@/lib/fanId";
import type { FanvueChat } from "@/lib/fanvueReads";
import { relay } from "@/lib/relay";
import { GENERIC_REFUSAL } from "@/lib/refusalText";

export const rowCircle = (c: Pick<FanvueChat, "unreadMessagesCount" | "isMutedNotifications">): RedCircle =>
  redCircle(null, true, c.isMutedNotifications ? 0 : c.unreadMessagesCount, true);

export function invalidateFanvueChat(qc: QueryClient, accountId: string, fanId: FanId | null | undefined,
                                     type?: "active" | "inactive"): void {
  void qc.invalidateQueries({ queryKey: ["fanvue-manager", accountId, "chats"], type });
  if (fanId == null) return;
  void qc.invalidateQueries({ queryKey: ["fanvue-manager", accountId, "chat", String(fanId)], type });
  void qc.invalidateQueries({ queryKey: ["fanvue-manager", accountId, "messages", String(fanId)], type });
}

export function markFanvueChat(qc: QueryClient, accountId: string, fanId: FanId, read: boolean): Promise<unknown> {
  const path = `/api/of/v2/chats/${encodeURIComponent(String(fanId))}/mark-as-read`;
  const ctx = { accountId };
  return (read ? relay.post(path, undefined, ctx) : relay.delete(path, ctx)).then((r) => {
    invalidateFanvueChat(qc, accountId, fanId);
    return r;
  });
}

export function markAllFanvueChats(accountId: string): Promise<unknown> {
  return relay.post("/api/of/v2/chats/mark-as-read", undefined, { accountId });
}

const SEND_ROUTE_PAGES = ["/of-manager/messages", "/messages-pro"];
export const SEND_DENIED = "Your role can't send messages.";
export const MARK_DENIED = "Your role can't mark chats read or unread.";
const readOnly = (granted: ReadonlySet<string> | null) => !!granted && !SEND_ROUTE_PAGES.some((p) => granted.has(p));
export const sendDenied = (granted: ReadonlySet<string> | null): string | undefined =>
  readOnly(granted) ? SEND_DENIED : undefined;
export const markDenied = (granted: ReadonlySet<string> | null): string | undefined =>
  readOnly(granted) ? MARK_DENIED : undefined;

const ADMIN_FANS_PAGE_MAP_GRANTS = ["/messages-pro", "/analytics/message-dashboard", "/growth/smart-messages", "/growth/auto-post"];
export const fanReadDenied = (granted: ReadonlySet<string> | null): boolean =>
  !!granted && !ADMIN_FANS_PAGE_MAP_GRANTS.some((p) => granted.has(p));

export const UNKNOWN_CHAT = "This chat isn't in this creator's inbox.";
export const isChatAlias = (id: string): boolean => /^[1-9]\d*$/.test(id);

const BARE_STATUS = /^HTTP (\d{3})$/;
export function sendRefusal({ reason, code }: { reason: string; code?: string }): string {
  const status = BARE_STATUS.exec(reason)?.[1];
  if (status === "404" || code === "unknown_alias") return UNKNOWN_CHAT;
  if (status || /^Input should be /.test(reason)) return GENERIC_REFUSAL;
  return reason;
}
