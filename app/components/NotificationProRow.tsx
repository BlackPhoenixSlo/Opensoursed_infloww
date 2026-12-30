"use client";

import { Fragment, useState, type ReactNode } from "react";
import { Bell, DollarSign, MessageSquareText, Smile, Star, Tag, UserPlus, type LucideIcon } from "lucide-react";

import { Skeleton } from "@/components/ui/Skeleton";
import type { FanTab } from "@/components/chat/useFanTabs";
import { useAccountCan } from "@/hooks/useAccountRow";
import { useOFUserNameMap } from "@/hooks/useOFUser";
import { fanName } from "@/lib/fanName";
import type { FanId } from "@/lib/fanId";
import { lazyModule, useLazyModule } from "@/lib/lazyModule";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { dispatchNotifCleared, mapOfTypeToKey, type NotifTypeKey } from "@/lib/notifSettings";
import { fmtNotifDate, notifTextParts, stripLeadingFanNameParts } from "@/lib/notifText";
import type { NotificationItem } from "./NotificationFeed";
import { ReplyBar } from "./NotificationReplyBar";

const BADGE: Partial<Record<NotifTypeKey, LucideIcon>> = { subscribed: UserPlus, tip: DollarSign, purchases: Tag };

const INITIAL = "text-[var(--inf-notif-initial,var(--color-accent))]";

function listNames(user: object): string[] {
  const lists = (user as { listsStates?: unknown }).listsStates;
  if (!Array.isArray(lists)) return [];
  return lists.flatMap((l: { hasUser?: unknown; name?: unknown }) =>
    l && l.hasUser === true && typeof l.name === "string" && l.name ? [l.name] : []);
}

export function ProRow({ n, accountId, accountLabel, inboxGroup, onOpenFan, isLast }: {
  n: NotificationItem;
  accountId: string;
  accountLabel: string | null;
  inboxGroup?: number | null;
  onOpenFan?: (tab: FanTab) => void;
  isLast?: boolean;
}) {
  const canSend = useAccountCan(accountId, "send");
  const names = useOFUserNameMap();
  const user = n.user || n.fromUser || {};
  const avatar = proxyImage(user.avatar ?? null, accountId, null, thumbWidth(40), "cover");
  const fanId: FanId | undefined = user.id;
  const name = fanName([fanId != null ? names.get(`${accountId}:${fanId}`) : undefined, user], fanId);
  const lists = listNames(user);
  const parts = stripLeadingFanNameParts(notifTextParts(n.text || n.description || "", n.replacePairs), name);
  const responded = typeof n.respondedBy === "string" ? n.respondedBy : null;
  const Badge = BADGE[mapOfTypeToKey(n.type) ?? "message"] ?? Bell;
  const openChat = onOpenFan && fanId != null && (
    <button
      type="button"
      aria-label={`Open chat with ${name}`}
      title="Open chat"
      onClick={() => {
        dispatchNotifCleared();
        onOpenFan({ accountId, fanId, name });
      }}
      className="size-8 shrink-0 grid place-items-center rounded-md border border-accent text-accent hover:bg-accent/10"
    >
      <MessageSquareText aria-hidden className="size-4" />
    </button>
  );
  return (
    <div className="relative flex gap-2 px-4 py-4">
      <div className="relative size-10 shrink-0">
        <div className="size-10 rounded-full overflow-hidden grid place-items-center bg-bg-elev-2">
          {avatar ? (
            <img src={avatar} alt="" loading="lazy" decoding="async" className="w-full h-full object-cover" />
          ) : (
            <span className={`text-[18px] ${INITIAL}`}>{name.slice(0, 1).toUpperCase()}</span>
          )}
        </div>
        <span aria-hidden className={`absolute -bottom-0.5 -right-0.5 size-4 grid place-items-center rounded-full bg-[var(--color-border-light)] ${INITIAL}`}>
          <Badge className="size-2.5" strokeWidth={2.5} />
        </span>
      </div>
      <div className="min-w-0 flex-1 leading-[22px]">
        <div className="flex items-baseline gap-2 min-w-0">
          <span className="truncate text-[15px] font-semibold text-fg">{name}</span>
          {user.username && <span className="truncate text-[14px] text-fg-dim">@{user.username}</span>}
          {(inboxGroup != null || accountLabel) && (
            <span className="ml-auto flex shrink-0 items-center gap-1">
              {inboxGroup != null && (
                <span
                  data-inbox-group={inboxGroup}
                  title={`Split Inbox: Inbox ${inboxGroup}`}
                  className="shrink-0 rounded-[4px] bg-bg-elev-2 px-1.5 text-[11px] leading-[18px] font-medium text-fg-dim tabular-nums"
                >
                  Inbox {inboxGroup}
                </span>
              )}
              {accountLabel && (
                <span className="shrink-0 rounded-[4px] bg-bg-elev-2 px-1.5 text-[11px] leading-[18px] text-fg-dim">{accountLabel}</span>
              )}
            </span>
          )}
        </div>
        {lists.length > 0 && (
          <div className="flex items-center gap-1.5 min-w-0 text-[14px] text-fg">
            <Star aria-hidden className={`size-3.5 shrink-0 fill-current ${INITIAL}`} />
            <span className="truncate">{lists.join(", ")}</span>
          </div>
        )}
        <p className="text-[15px] text-[var(--inf-composer-glyph,var(--color-fg))] break-words">
          {parts.map((p, i) => p.link
            ? <span key={i} className="text-accent">{p.text}</span>
            : <Fragment key={i}>{p.text}</Fragment>)}
        </p>
        <div className="text-[12px] text-fg-dim">{fmtNotifDate(n.createdAt)}</div>
        <div className="mt-2.5">
          {responded != null ? (
            <div className="flex items-center gap-2">
              <span aria-hidden className="size-3.5 shrink-0 rounded-full bg-[var(--inf-offline,var(--color-muted))]" />
              <span className="min-w-0 flex-1 text-[14px] text-fg">{responded || "A teammate"} responded to the notification</span>
              {openChat}
            </div>
          ) : fanId != null && canSend ? (
            // keyed by Fan: an index-keyed row could hand this one another Fan's props and send a typed line to the wrong Fan
            <ArmedQuickReply key={`${accountId}:${fanId}:${n.id ?? ""}`} accountId={accountId} fanId={fanId} name={name} trailing={openChat} />
          ) : openChat}
        </div>
      </div>
      {!isLast && <div aria-hidden className="absolute bottom-0 left-16 right-6 border-b border-[var(--inf-rule,var(--color-border))]" />}
    </div>
  );
}

const quickReplyField = lazyModule(() => import("./NotificationQuickReply"));

// The real field reads the chat (an OF first-page read marks it read), so it mounts only after the user enters a draft.
function ArmedQuickReply({ accountId, fanId, name, trailing }: {
  accountId: string;
  fanId: FanId;
  name: string;
  trailing: ReactNode;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const field = useLazyModule(quickReplyField);
  if (draft !== null && field) {
    return <field.QuickReplyField accountId={accountId} fanId={fanId} name={name} initialText={draft} autoFocus trailing={trailing} />;
  }
  return (
    <ReplyBar
      name={name}
      value={draft ?? ""}
      onChange={setDraft}
      onSubmit={(e) => e.preventDefault()}
      canSend={false}
      emoji={field
        ? <field.EmojiPickerButton messagesPro align="left" triggerClassName="w-7 h-7"
            onInsert={(e) => setDraft((text) => (text ?? "") + e)} />
        : <span className="w-7 h-7 grid place-items-center text-fg-dim"><Smile aria-hidden size={20} strokeWidth={1.6} /></span>}
      trailing={trailing}
    />
  );
}

export function ProRowsSkeleton() {
  return (
    <div role="status" aria-label="Loading notifications">
      {[0, 1].map((i) => (
        <div key={i} className="flex gap-2 px-4 py-4">
          <Skeleton className="size-10 shrink-0 rounded-full" />
          <div className="min-w-0 flex-1 space-y-4 pt-1">
            <Skeleton className="h-4 w-40 rounded-full" />
            <Skeleton className="h-4 w-full rounded-full" />
            <Skeleton className="h-4 w-full rounded-full" />
            <Skeleton className="h-4 w-full rounded-full" />
          </div>
        </div>
      ))}
    </div>
  );
}
