"use client";

import Link from "next/link";
import { useInfiniteQuery } from "@tanstack/react-query";

import { circleTitle } from "@/components/chat/redCircle";
import { UnreadMiniBadge } from "@/components/chat/UnreadMiniBadge";
import { rowCircle } from "@/components/fanvue-manager/chatRead";
import { FanvueAvatar } from "@/components/fanvue-manager/FanvueAvatar";
import { useGrantedPages } from "@/components/shell/useGrantedPages";
import { EmptyState, IfBody, IfButton } from "@/components/ui/infloww";
import { blurImageClass, useBlurMode } from "@/hooks/useBlurMode";
import { normalizeChats } from "@/hooks/useChatList";
import { FAN_ROW_AVATAR_CSS_PX, proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { deniedPage } from "@/lib/navData";
import { ofPlainText } from "@/lib/ofRichText";
import { relay } from "@/lib/relay";
import type { OFChatItem, OFChatsResp } from "@/lib/relayTypes";
import { cn } from "@/lib/utils";

const PAGE = 50;
const MESSAGES_PRO = "/messages-pro";

const when = (iso?: string) =>
  iso ? new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "";

export function FanslyMessages({ accountId }: { accountId: string }) {
  const canOpen = deniedPage(MESSAGES_PRO, useGrantedPages()) === null;
  const [blurMode] = useBlurMode();
  const blurCls = blurImageClass(blurMode);
  const chats = useInfiniteQuery({
    queryKey: ["fansly-manager", accountId, "chats"],
    initialPageParam: 0,
    getNextPageParam: (last: OFChatsResp, pages) => (last.hasMore ? pages.length * PAGE : undefined),
    queryFn: ({ pageParam }) => relay.get<OFChatsResp>(`/api/of/v2/chats?limit=${PAGE}&offset=${pageParam}`, { accountId }),
    staleTime: 30_000,
  });
  const rows = chats.data?.pages.flatMap((p) => normalizeChats(p, accountId)) ?? [];

  return (
    <IfBody>
      {chats.isError ? (
        <EmptyState kind="error" text="Could not load chats." onRetry={() => void chats.refetch()} className="mt-16" />
      ) : chats.isPending ? (
        <p className="mt-16 text-center text-[14px] text-muted">Loading…</p>
      ) : rows.length === 0 ? (
        <EmptyState text="No chats yet" className="mt-16" />
      ) : (
        <>
          <ul className="divide-y divide-border" aria-label="Chats">
            {rows.map((c) => (
              <li key={String(c.withUser.id)}>
                <ChatRow chat={c} accountId={accountId} href={canOpen ? `${MESSAGES_PRO}/${encodeURIComponent(accountId)}/${encodeURIComponent(String(c.withUser.id))}` : null} blurCls={blurCls} />
              </li>
            ))}
          </ul>
          {chats.hasNextPage && (
            <div className="mt-4 flex justify-center">
              <IfButton disabled={chats.isFetchingNextPage} onClick={() => void chats.fetchNextPage()}>Load more</IfButton>
            </div>
          )}
        </>
      )}
    </IfBody>
  );
}

function ChatRow({ chat, accountId, href, blurCls }: { chat: OFChatItem; accountId: string; href: string | null; blurCls: string }) {
  const name = chat.withUser.name || chat.withUser.username || "Fan";
  const last = chat.lastMessage;
  const preview = last?.text ? ofPlainText(last.text) : last?.mediaCount ? "Media" : "";
  const circle = rowCircle(chat);
  const avatar = proxyImage(chat.withUser.avatar, accountId, null, thumbWidth(FAN_ROW_AVATAR_CSS_PX), "cover");
  const body = (
    <>
      <FanvueAvatar src={avatar ?? ""} name={name} className={cn("size-10", blurCls)} />
      <span className="min-w-0 flex-1">
        <span className="flex items-baseline gap-2">
          <span className="truncate text-[14px] font-medium text-fg">{name}</span>
          {last?.createdAt && <time dateTime={last.createdAt} className="ml-auto shrink-0 text-[12px] text-fg-dim">{when(last.createdAt)}</time>}
        </span>
        <span className="flex items-center gap-2">
          <span className="truncate text-[13px] text-fg-dim">{preview}</span>
          {circle.kind === "count" && (
            <span aria-label={circleTitle(circle)} className="ml-auto flex shrink-0"><UnreadMiniBadge count={circle.text} /></span>
          )}
        </span>
      </span>
    </>
  );
  const cls = "flex w-full min-w-0 items-center gap-3 px-3 py-2.5 text-left";
  return href ? <Link href={href} className={cn(cls, "hover:bg-bg-elev-1")}>{body}</Link> : <div className={cls}>{body}</div>;
}
