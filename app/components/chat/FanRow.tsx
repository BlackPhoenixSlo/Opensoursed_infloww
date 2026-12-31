"use client";


import { memo, useRef, type ReactNode } from "react";
import { BadgeCheck, Ban, BellOff, Check, Hand, X } from "lucide-react";
import type { OFChatItem, OFUserMini } from "@/lib/relay";
import type { FanSpend } from "@/hooks/useFanSpend";
import { cn, fmtRelTime, interpretSubStatus } from "@/lib/utils";
import { fanName, fanSources } from "@/lib/fanName";
import { clockTime, fmtSpend } from "@/lib/format";
import { FAN_ROW_AVATAR_CSS_PX, proxyImage, thumbWidth } from "@/lib/mediaUrl";
import type { FanId } from "@/lib/fanId";
import { isUnreadChat } from "@/lib/chatUnread";
import { MP } from "@/lib/messagesPro";
import { fanDeepLinkHref } from "@/lib/popoutRoute";
import { useChatDraftText } from "@/lib/chatDrafts";
import { useFanTyping } from "@/lib/fanTyping";
import type { FanListSelection } from "./FanList";
import { ROW_BADGE_LABEL, type RowBadge, type RowBadgeFacts, rowBadges } from "./fanRowBadges";
import { fanRowPreview } from "./fanRowPreview";
import { type PpvLevel, ppvChip } from "./ppvLevel";
import { IDLE_PRESS, pressStep, type Press, type PressAction } from "./fanRowPress";
import { isFanOnline, type Seen } from "./isFanOnline";
import { FanOnlineDot } from "./OnlineDot";
import { OpenInNewWindowMenu } from "./OpenInNewWindowMenu";

const G = MP.fanList;
const O = MP.ours.FanRow;

// Profile cache first: a chats refetch can drop back to slim withUser and revert the name.
export function fanNameOf(c: OFChatItem, profile: OFUserMini | undefined): string {
  return fanName(fanSources(c.withUser, profile), c.withUser.id);
}

type FanRowProps = {
  chat: OFChatItem;
  accountId: string;
  profile: (OFUserMini & Seen) | undefined;
  totalSpendCents: number | null;
  spendCurrency: string | null;
  subscriptionStatus: FanSpend["subscription_status"];
  expiredAt: FanSpend["expired_at"];
  lastPurchase: string | null;
  lastPpvPurchase: string | null;
  subscribedAt?: string | null;
  ppvSent?: number;
  ppvBought?: number;
  ppvHighestCents?: number;
  ppvLowestCents?: number;
  inboxGroup?: number | null;
  selected: boolean;
  oweDot: boolean;
  account: { color: string; name: string } | null;
  now: number;
  onSelect: (sel: FanListSelection) => void;
  onPressSelect?: (sel: FanListSelection) => void;
  onPressEnd?: (commit: boolean) => void;
  schedulePrefetch: (accountId: string, fanId: FanId, trigger: "hover" | "focus") => void;
  cancelPrefetch: () => void;
  prefetchNow: (accountId: string, fanId: FanId) => void;
  selectedRowRef: (el: HTMLButtonElement | null) => void;
  picked?: boolean;
  onTogglePick?: (chat: OFChatItem) => void;
  stale?: boolean;
  avatarRing?: ReactNode;
};

export const FanRow = memo(function FanRow({
  chat: c, accountId, profile, totalSpendCents, spendCurrency, subscriptionStatus, expiredAt, lastPurchase,
  lastPpvPurchase, subscribedAt, ppvSent = 0, ppvBought = 0, ppvHighestCents = 0, ppvLowestCents = 0, inboxGroup,
  selected: isSelected, oweDot, account, now,
  onSelect, onPressSelect, onPressEnd, schedulePrefetch, cancelPrefetch, prefetchNow, selectedRowRef, picked, onTogglePick,
  stale, avatarRing,
}: FanRowProps) {
  const fanName = fanNameOf(c, profile);
  const avatarUrl = proxyImage(c.withUser.avatar || profile?.avatar || null, accountId, null, thumbWidth(FAN_ROW_AVATAR_CSS_PX), "cover");
  const handle = profile?.username || c.withUser.username;
  const unread = isUnreadChat(c);
  const badges = rowBadges(badgeFacts({ chat: c, subscribedAt, lastPpvPurchase, subscriptionStatus, expiredAt }), now);
  const expired = badges.includes("❌");
  const pill = totalSpendCents === null || spendCurrency === null ? null : fmtSpend(totalSpendCents, spendCurrency);
  const ppvMark = ppvChip({ sent: ppvSent, bought: ppvBought, highestCents: ppvHighestCents, lowestCents: ppvLowestCents }, spendCurrency);
  const verified = !!(c.withUser.isVerified || profile?.isVerified);
  const draft = useChatDraftText(isSelected ? null : accountId, isSelected ? null : c.withUser.id);
  const typing = useFanTyping(accountId, c.withUser.id);
  const preview = fanRowPreview(c, { typing, draft, selected: isSelected });
  const pressRef = useRef<Press>(IDLE_PRESS);
  const step = (action: PressAction) => {
    const [next, effect] = pressStep(pressRef.current, action);
    pressRef.current = next;
    return effect;
  };
  const pressDown = (e: React.PointerEvent<HTMLButtonElement>) => {
    if (onTogglePick || !onPressSelect) return;
    const mods = e.ctrlKey || e.metaKey || e.shiftKey || e.altKey;
    if (step({ type: "down", pointerType: e.pointerType, button: e.button, mods }) !== "select") return;
    const el = e.currentTarget;
    const up = (ev: PointerEvent) => {
      const commit = step({ type: "up", inside: ev.target instanceof Node && el.contains(ev.target) }) !== "revert";
      onPressEnd?.(commit);
      if (commit) setTimeout(() => step({ type: "settle" }));
      done();
    };
    const cancel = () => {
      if (step({ type: "cancel" }) === "revert") onPressEnd?.(false);
      done();
    };
    const done = () => {
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", cancel);
    };
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", cancel);
    onPressSelect({ accountId, fanId: c.withUser.id, chat: c });
  };
  return (
    <OpenInNewWindowMenu href={fanDeepLinkHref(accountId, c.withUser.id)}>
      <button
        type="button"
        data-chat-row
        data-track="fan-row"
        data-fan-row={`${accountId}:${c.withUser.id}`}
        data-last-msg-id={c.lastMessage?.id}
        data-stale={stale || undefined}
        aria-current={isSelected ? "true" : undefined}
        aria-pressed={onTogglePick ? !!picked : undefined}
        ref={isSelected ? selectedRowRef : undefined}
        title={rowTooltip(totalSpendCents ? pill : null, lastPurchase, subscriptionStatus, expiredAt, now)}
        onClick={(e) => {
          if (onTogglePick) {
            onTogglePick(c);
            return;
          }
          if (step({ type: "click", pointer: e.detail > 0 }) === "swallow") return;
          // No optimistic mark-as-read here: ChatSurface owns the 1.2s grace window; firing on click cleared the blue dot instantly.
          onSelect({ accountId, fanId: c.withUser.id, chat: c });
        }}
        onMouseEnter={() => schedulePrefetch(accountId, c.withUser.id, "hover")}
        onMouseLeave={cancelPrefetch}
        onFocus={() => schedulePrefetch(accountId, c.withUser.id, "focus")}
        onBlur={cancelPrefetch}
        // Touch fires no mouseenter/focus before the tap, so hover prefetch never runs on phone; the tap is the intent.
        onPointerDown={(e) => {
          prefetchNow(accountId, c.withUser.id);
          pressDown(e);
        }}
        // The press already mounted the chat, whose composer focuses itself; mousedown's default would move focus back to this button.
        onMouseDown={(e) => { if (pressRef.current.kind === "pressed") e.preventDefault(); }}
        className={cn(
          G.row,
          "group relative flex w-full text-left items-start hover:bg-bg-elev-1",
          stale && "opacity-50 grayscale",
          // 96px is G.row's fixed height, so the scrollbar never jumps as off-screen rows skip layout.
          "[content-visibility:auto] [contain-intrinsic-size:auto_96px]",
          "after:bg-[color:var(--inf-rule,color-mix(in_oklab,var(--color-border)_40%,transparent))]",
          isSelected && "bg-[var(--inf-row-selected,var(--color-bg-elev-1))]",
        )}
      >
        <EdgeMarker unread={unread} muted={!!c.isMutedNotifications} unreadCount={c.unreadMessagesCount ?? 0} oweDot={oweDot} />
        {account && (
          <span
            className={cn(G.accountDot, "absolute hidden lg:block border-black/20")}
            style={{ background: account.color }}
            title={account.name}
          />
        )}
        <div className="relative shrink-0">
          {expired ? (
            <div
              role="img"
              aria-label={ROW_BADGE_LABEL["❌"]}
              title={ROW_BADGE_LABEL["❌"]}
              className={cn(G.avatar, "grid place-items-center overflow-hidden bg-err text-white")}
            >
              <X aria-hidden className={G.avatarIcon} />
            </div>
          ) : (
            <div className={cn(G.avatar, "grid place-items-center overflow-hidden bg-[var(--inf-list-avatar,var(--color-bg-elev-2))]")}>
              {avatarUrl ? (
                <img
                  src={avatarUrl}
                  alt=""
                  loading="lazy"
                  decoding="async"
                  fetchPriority="low"
                  className="w-full h-full object-cover"
                />
              ) : (
                <span className="text-fg">{fanName.trim().slice(0, 2).toUpperCase()}</span>
              )}
            </div>
          )}
          {avatarRing}
          {onTogglePick && (
            <span
              aria-hidden
              className={cn(
                O.pickMark, "absolute grid place-items-center",
                picked ? "bg-accent border-accent text-white" : "bg-[var(--inf-pane,var(--color-panel))] border-border",
              )}
            >
              {picked && <Check className="size-3" />}
            </span>
          )}
          <FanOnlineDot
            accountId={accountId}
            fanId={c.withUser.id}
            row={c}
            profile={profile}
            className={cn(G.onlineDot, "absolute group-hover:border-bg-elev-1", isSelected ? "border-[var(--inf-row-selected,var(--color-bg-elev-1))]" : "border-[var(--inf-pane,var(--color-panel))]")}
          />
          {pill && (
            <span
              className={cn(
                G.spend, "absolute whitespace-nowrap",
                "text-warn bg-[var(--inf-chip,var(--color-bg-elev-1))]",
              )}
            >
              {pill}
            </span>
          )}
        </div>
        <div className="min-w-0 flex-1">
          <div className={cn(G.top, "flex items-center")}>
            <span className={cn(G.name, "shrink-0 truncate")}>{fanName}</span>
            {verified && (
              <BadgeCheck role="img" aria-label="Verified" className={cn(G.verified, "shrink-0 text-info")}>
                <title>Verified</title>
              </BadgeCheck>
            )}
            <span className={cn(G.handle, "min-w-0 truncate text-fg-dim")}>{handle ? `@${handle}` : ""}</span>
            {badges.map((b) => (b === "❌" ? null : <RowBadgeMark key={b} badge={b} />))}
            {c.withUser.isRestricted && (
              <Ban role="img" aria-label="User is restricted" className={cn(G.verified, "shrink-0 text-err")}>
                <title>User is restricted</title>
              </Ban>
            )}
            {c.withUser.needsHuman && (
              <Hand role="img" aria-label="Needs human" className={cn(G.verified, "shrink-0 text-warn")}>
                <title>Needs human: a custom is owed</title>
              </Hand>
            )}
            {account && (
              <span
                className={cn(O.accountChip, "lg:hidden ml-auto shrink-0 text-white truncate")}
                style={{ background: account.color }}
              >
                {account.name}
              </span>
            )}
          </div>
          <div className={cn(G.bottom, "flex items-center")}>
            <span
              title={preview.title}
              className={cn(G.preview, "flex-1 min-w-0 truncate", unread ? cn(G.previewUnread, "text-fg") : "text-fg-dim")}
            >
              {preview.typing ? <span className="italic">{preview.text}</span> : preview.text}
            </span>
            {inboxGroup != null && (
              <span
                data-inbox-group={inboxGroup}
                title={`Split Inbox: Inbox ${inboxGroup}`}
                className={cn(O.inboxTag, "shrink-0 whitespace-nowrap bg-bg-elev-2 text-fg-dim")}
              >
                Inbox {inboxGroup}
              </span>
            )}
            {ppvMark && (
              <span
                role="img"
                aria-label={ppvMark.title}
                title={ppvMark.title}
                data-ppv-level={ppvMark.level}
                className={cn(O.ppvChip, "shrink-0 whitespace-nowrap", PPV_TONE[ppvMark.level])}
              >
                {ppvMark.text}
              </span>
            )}
            <span className={cn(G.time, "shrink-0 whitespace-nowrap", unread && !c.isMutedNotifications ? "text-err" : "text-fg-dim")}>
              {fmtTime(c.lastMessage?.createdAt, now)}
            </span>
            {c.isMutedNotifications && (
              <BellOff
                role="img"
                aria-label="Muted notifications"
                className={cn(G.muteIcon, "shrink-0 text-fg-dim")}
              >
                <title>Muted notifications</title>
              </BellOff>
            )}
          </div>
        </div>
      </button>
    </OpenInNewWindowMenu>
  );
}, sameRowProps);

function sameRowProps(prev: FanRowProps, next: FanRowProps): boolean {
  const keys = Object.keys(next) as (keyof FanRowProps)[];
  return keys.length === Object.keys(prev).length
    && keys.every((k) => k === "now" || Object.is(prev[k], next[k]))
    && (prev.now === next.now || sameClock(prev, next));
}

const lastCheckOfSkippedRow = new WeakMap<FanRowProps, { now: number; shown: string }>();

function sameClock(prev: FanRowProps, next: FanRowProps): boolean {
  const checked = lastCheckOfSkippedRow.get(prev);
  if (checked?.now === next.now) return true;
  const shown = checked?.shown ?? clockShown(prev, prev.now);
  if (clockShown(next, next.now) !== shown) return false;
  lastCheckOfSkippedRow.set(prev, { now: next.now, shown });
  return true;
}

function clockShown(row: FanRowProps, now: number): string {
  return [
    dayFormat(row.chat.lastMessage?.createdAt, now),
    isFanOnline(row.chat, row.profile, false, now),
    ...rowBadges(badgeFacts(row), now),
    rowTooltip(null, row.lastPurchase, row.subscriptionStatus, row.expiredAt, now, now),
  ].join();
}

function badgeFacts({ chat, subscribedAt, lastPpvPurchase, subscriptionStatus, expiredAt }: Pick<
  FanRowProps, "chat" | "subscribedAt" | "lastPpvPurchase" | "subscriptionStatus" | "expiredAt"
>): RowBadgeFacts {
  return {
    subscribedAt, lastPpvPurchase, lastMessageAt: chat.lastMessage?.createdAt, subscriptionStatus, expiredAt,
    autoRenewOff: chat.withUser.autoRenewOff,
  };
}

// oweDot is string-normalized upstream: fromUser.id is a string snowflake on Fansly, so a Number compare marked every row owed.
function EdgeMarker({ unread, muted, unreadCount, oweDot }: {
  unread: boolean; muted: boolean; unreadCount: number; oweDot: boolean;
}) {
  if (unread) {
    if (muted) return null;
    const label = `Unread${unreadCount ? ` (${unreadCount})` : ""}`;
    return <span role="img" aria-label={label} title={label} className={cn(G.edgeMarker, G.unreadDot, "absolute bg-err")} />;
  }
  if (oweDot) {
    return (
      <span
        role="img"
        aria-label="Read · awaiting your reply"
        title="Read · awaiting your reply"
        className={cn(G.edgeMarker, G.oweDot, "absolute bg-warn ring-warn/20")}
      />
    );
  }
  return null;
}

function RowBadgeMark({ badge }: { badge: Exclude<RowBadge, "❌"> }) {
  switch (badge) {
    case "New":
      return (
        <span title={ROW_BADGE_LABEL.New} className={cn(G.newBadge, "shrink-0 bg-info text-white")}>
          New
        </span>
      );
    case "🔥":
      return <GlyphBadge glyph="🔥" />;
    case "❄️":
      return <GlyphBadge glyph="❄️" />;
    case "Off":
      return (
        <span title={ROW_BADGE_LABEL.Off} className={cn(G.offLabel, "shrink-0 text-[var(--inf-accent-text,var(--color-accent))]")}>
          Off
        </span>
      );
  }
}

const PPV_TONE: Record<PpvLevel, string> = {
  0: "bg-err/10 text-err",
  1: "bg-warn/10 text-warn",
  2: "bg-info/10 text-info",
  3: "bg-ok/10 text-ok",
};

function GlyphBadge({ glyph }: { glyph: Extract<RowBadge, "🔥" | "❄️"> }) {
  const label = ROW_BADGE_LABEL[glyph];
  return (
    <span role="img" aria-label={label} title={label} className={cn(O.glyphBadge, "shrink-0")}>
      {glyph}
    </span>
  );
}

function rowTooltip(
  pill: string | null,
  lastPurchase: string | null,
  subscriptionStatus: FanSpend["subscription_status"],
  expiredAt: FanSpend["expired_at"],
  now: number,
  relNow = Date.now(),
): string | undefined {
  const status = interpretSubStatus(subscriptionStatus, expiredAt, now);
  const parts: string[] = [];
  if (pill) parts.push(pill);
  if (lastPurchase) parts.push(`last buy ${fmtRelTime(lastPurchase, relNow)}`);
  if (status.short !== "—") {
    parts.push(
      status.short === "Active" && expiredAt
        ? `renews ${fmtRelTime(expiredAt, relNow)}`
        : status.short === "Won't renew" && expiredAt
          ? `ends ${fmtRelTime(expiredAt, relNow)}`
          : status.short,
    );
  }
  return parts.length ? parts.join(" · ") : undefined;
}

type DayFormat = "clock" | "weekday" | "date";

function dayFormat(iso: string | undefined | null, nowMs: number): DayFormat | null {
  const at = iso ? new Date(iso) : null;
  if (!at || Number.isNaN(at.getTime())) return null;
  if (at.toDateString() === new Date(nowMs).toDateString()) return "clock";
  return (nowMs - at.getTime()) / 86_400_000 < 7 ? "weekday" : "date";
}

function fmtTime(iso: string | undefined | null, nowMs: number): string {
  const format = dayFormat(iso, nowMs);
  if (!iso || !format) return "";
  const at = new Date(iso);
  return format === "clock" ? clockTime(at) : (format === "weekday" ? WEEKDAY : MONTH_DAY).format(at);
}
const WEEKDAY = new Intl.DateTimeFormat([], { weekday: "short" });
const MONTH_DAY = new Intl.DateTimeFormat([], { month: "short", day: "numeric" });
