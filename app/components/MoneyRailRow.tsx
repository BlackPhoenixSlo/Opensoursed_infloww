"use client";


import { memo, useSyncExternalStore } from "react";
import { DollarSign, Tag } from "lucide-react";

import { subscribe } from "@/lib/ageClock";
import { notificationHref, onNotificationClick } from "@/lib/notificationLink";
import { FanOnlineDot, ONLINE_DOT_TOP_RIGHT } from "@/components/chat/OnlineDot";
import { usePricePlatform } from "@/hooks/usePricePlatform";
import { fmtPrice } from "@/lib/format";
import { priceText, signedText } from "@/lib/platformCurrency";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { cn } from "@/lib/utils";
import type { NotifTypeKey } from "@/lib/notifSettings";
import { fmtMoneyAge, moneyArrivalOf, renderText } from "@/lib/notifText";
import type { MergedItem, ReplyState } from "./useMoneyRailFeed";

export function amountFrom(text: string): string | null {
  const m = text.match(/(?<![A-Za-z])\$\s?([\d,]+(?:\.\d{1,2})?)/);
  if (!m) return null;
  const dollars = Number(m[1].replace(/,/g, ""));
  return Number.isFinite(dollars) ? fmtPrice(Math.round(dollars * 100)) : `$${m[1]}`;
}

function kindFrom(typeKey: NotifTypeKey, text: string): string {
  if (typeKey === "tip") return "tip";
  if (/\bpost\b/i.test(text)) return "post";
  if (/\bstream\b/i.test(text)) return "stream";
  return "message";
}

function MoneyAge({ accountId, id, createdAt }: { accountId: string; id?: number | string; createdAt?: string }) {
  const read = () => fmtMoneyAge(createdAt, moneyArrivalOf(accountId, id));
  const text = useSyncExternalStore(subscribe, read, read);
  return <span>{text}</span>;
}

export const Row = memo(function Row({
  m,
  accountLabel,
  inboxGroup,
  reply,
  leaseRef,
}: {
  m: MergedItem;
  accountLabel: string | null;
  inboxGroup?: number | null;
  reply: ReplyState | null;
  leaseRef?: (el: Element | null) => void;
}) {
  const { n, accountId, typeKey } = m;
  const user = n.user || n.fromUser || {};
  const avatar = proxyImage(user.avatar ?? null, accountId, null, thumbWidth(32), "cover");
  const text = renderText(n.text || n.description || "", n.replacePairs);
  const platform = usePricePlatform(accountId);
  const amount = n.cents != null ? priceText(platform, n.cents, n) : signedText(platform, amountFrom(text) ?? "");
  const title = signedText(platform, text);
  const kind = kindFrom(typeKey, text);
  const name = user.name || user.username || "?";
  const href = notificationHref(accountId, user, { refresh: true });
  const body = (
    <>
      <div className="relative shrink-0">
        <div className="size-8 rounded-full bg-[var(--inf-list-avatar,var(--color-bg-elev-2))] overflow-hidden grid place-items-center">
          {avatar ? (
            <img src={avatar} alt="" loading="lazy" decoding="async" className="w-full h-full object-cover" />
          ) : (
            <span className="text-[12px] font-semibold text-fg">{name.slice(0, 1).toUpperCase()}</span>
          )}
        </div>
        <span
          aria-hidden
          className={cn(
            "absolute -bottom-0.5 -right-0.5 size-4 rounded-full grid place-items-center ring-2 ring-[var(--inf-pane,var(--color-panel))] group-hover:ring-[var(--inf-chip,var(--color-bg-elev-1))]",
            typeKey === "tip"
              ? "bg-[var(--inf-online,var(--color-ok))] text-[#151515]"
              : "bg-accent text-white",
          )}
        >
          {typeKey === "tip"
            ? <DollarSign className="size-2.5" strokeWidth={2.75} />
            : <Tag className="size-2.5" strokeWidth={2.4} />}
        </span>
        {user.id != null && <FanOnlineDot accountId={accountId} fanId={user.id} className={ONLINE_DOT_TOP_RIGHT} />}
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2 leading-tight">
          <span className="text-[13px] font-semibold text-fg truncate flex-1">{name}</span>
          {amount && (
            <span className="shrink-0 rounded-[5px] bg-[var(--inf-online,var(--color-ok))]/15 px-1.5 py-0.5 text-[11.5px] font-bold leading-none text-[var(--inf-online,var(--color-ok))] [html[data-theme=light]_&]:bg-[#e8f8f0] [html[data-theme=light]_&]:text-[#157a4c] tabular-nums">
              {amount}
            </span>
          )}
        </div>
        <div className="text-[11px] text-fg-dim mt-1 flex items-center flex-wrap gap-1.5 leading-none">
          <span>{kind}</span>
          <span className="text-muted">·</span>
          <span className="tabular-nums">
            <MoneyAge accountId={accountId} id={n.id} createdAt={n.createdAt} />
          </span>
          {inboxGroup != null && (
            <span
              data-inbox-group={inboxGroup}
              title={`Split Inbox: Inbox ${inboxGroup}`}
              className="rounded-[4px] bg-[var(--inf-chip,var(--color-bg-elev-2))] px-1.5 py-0.5 text-[10px] font-medium text-fg-dim tabular-nums"
            >
              Inbox {inboxGroup}
            </span>
          )}
          {accountLabel && (
            <span className="rounded-[4px] bg-accent/12 px-1.5 py-0.5 text-[10px] font-medium text-[var(--inf-accent-text,var(--color-accent))] truncate max-w-[96px]">
              {accountLabel}
            </span>
          )}
        </div>
        {reply && <ReplyLine reply={reply} />}
      </div>
    </>
  );
  const cls = "group relative px-3 py-2.5 flex items-start gap-2.5 transition-colors hover:bg-[var(--inf-chip,var(--color-bg-elev-1))] after:absolute after:bottom-0 after:left-[54px] after:right-3 after:h-px after:bg-[var(--inf-rule,var(--color-border))]/55 last:after:hidden";
  if (href) {
    return (
      <a
        ref={leaseRef}
        href={href}
        className={cls}
        title={title}
        onClick={(e) => onNotificationClick(e, href)}
      >
        {body}
      </a>
    );
  }
  return <div ref={leaseRef} className={cls} title={title}>{body}</div>;
});

// Orange dot = thread still wants a HUMAN: stays lit when only an automation answered.
function ReplyLine({ reply }: { reply: ReplyState }) {
  const { text, outbound, seen, unread, byBot, sendState } = reply;
  const tick = sendState === "failed" ? (
    <span className="shrink-0 px-1 py-px rounded bg-err/15 text-err text-[9.5px] font-semibold" title="Not sent">failed</span>
  ) : sendState === "uncertain" ? (
    <span className="shrink-0 text-warn font-semibold" title="Not confirmed">?</span>
  ) : sendState === "pending" ? null : (
    <span
      className={cn("shrink-0", seen ? "text-[var(--inf-accent-text,var(--color-info))] font-semibold" : "text-muted")}
      title={seen ? "Seen by the fan" : "Delivered — not opened yet"}
    >
      {seen ? "✓✓" : "✓"}
    </span>
  );
  return (
    <div className="text-[11px] mt-1 flex items-center gap-1.5 leading-snug">
      <span className="truncate flex-1 text-fg-dim" title={text}>
        {outbound ? (byBot ? "ai: " : "you: ") : ""}
        {text || "—"}
      </span>
      {outbound ? (
        <span className="flex items-center gap-1 shrink-0">
          {tick}
          {byBot && (
            <span
              className="size-2 rounded-full bg-warn ring-2 ring-warn/25"
              title="Only the AI has answered — no human reply yet"
            />
          )}
        </span>
      ) : unread ? (
        <span
          className="shrink-0 px-1.5 h-[15px] rounded-full bg-accent text-white text-[9px] font-bold tracking-[0.02em] grid place-items-center"
          title="They messaged you — unread"
        >
          new
        </span>
      ) : (
        <span
          className="shrink-0 size-2 rounded-full bg-warn ring-2 ring-warn/25"
          title="Read · awaiting your reply"
        />
      )}
    </div>
  );
}
