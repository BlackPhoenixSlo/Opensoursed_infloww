"use client";


import {
  ArrowLeft, BadgeCheck, Bell, BellOff, EllipsisVertical, FileText, Image as ImageIcon, Info, Pencil, Pin, RotateCw, Search, Star,
  type LucideIcon,
} from "lucide-react";
import { memo, useCallback, useEffect, useId, useRef, useState, useSyncExternalStore } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { cn } from "@/lib/utils";
import { useAccountLabel } from "@/hooks/useAccounts";
import { useAccountPlatform, useCan, useCapability } from "@/hooks/useCan";
import { useCachedOFUser } from "@/hooks/useOFUser";
import { useOnlineFanMembership } from "@/hooks/useOnlineSubscribers";
import { useSplitInboxConfig } from "@/hooks/useSplitInbox";
import * as ageClock from "@/lib/ageClock";
import { relay, type OFChatItem, type OFUserMini } from "@/lib/relay";
import type { FanId } from "@/lib/fanId";
import { useFanTyping } from "@/lib/fanTyping";
import { preloadFanList } from "./LazyFanList";
import { fmtAgo } from "@/lib/format";
import { MP } from "@/lib/messagesPro";
import { type AccountPlatform, useFallbackPlatform } from "@/lib/platform";
import { fanInboxGroup } from "@/lib/splitInbox";

import { HeaderTranslate } from "./HeaderTranslate";
import { preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { chatGalleryMod, chatSearchMod, fanDrawerMod } from "./chatChunks";
import { chatActionsMenuMod, fanAvatarMenuMod } from "./chatSurfaceChunks";
import { patchCachedChat } from "./useMarkChatRead";
import { ICON_BUTTON } from "./MenuParts";
import { OpenInNewTabButton } from "./FanTabs";
import { isFanOnline, newestSeen, type Seen } from "./isFanOnline";
import { NotWiredButton, NotWiredNote, useGreyTap, type NotWiredKey } from "./NotWired";
import { useMenuDismiss } from "./useMenuDismiss";

const RIGHT_ICON_COLOUR = "text-fg-dim hover:text-fg hover:bg-bg-elev-1";

const LABEL_BUTTON = cn(MP.chatHeader.label, MP.chatHeader.lineTarget, "flex items-center whitespace-nowrap");

const LINE_ICON = cn(MP.chatHeader.lineTarget, "grid place-items-center");

function Divider() {
  return <span aria-hidden className={cn(MP.chatHeader.divider, "flex-none bg-border")} />;
}

export interface ChatHeaderProps {
  accountId: string;
  fanId: FanId;
  chat: OFChatItem;
  name: string;
  username?: string | null;
  onBack?: () => void;
  findOpen: boolean;
  onToggleFind: () => void;
  refreshing: boolean;
  onRefresh: () => void;
  onOpenNotes: () => void;
  onEditName: () => void;
  insightsOpen: boolean;
  onToggleInsights: () => void;
}

export const ChatHeader = memo(function ChatHeader({
  accountId, fanId, chat, name, username, onBack,
  findOpen, onToggleFind, refreshing, onRefresh, onOpenNotes, onEditName,
  insightsOpen, onToggleInsights,
}: ChatHeaderProps) {
  const accountLabel = useAccountLabel(accountId);
  const [actionsOpen, setActionsOpen] = useState(false);
  const [avatarOpen, setAvatarOpen] = useState(false);
  const avatarRef = useRef<HTMLDivElement | null>(null);
  const avatarMenuId = useId();
  useMenuDismiss(avatarRef, avatarOpen, useCallback(() => setAvatarOpen(false), []));
  const [galleryOpen, setGalleryOpen] = useState(false);
  const canGallery = useCan(accountId, "chat_media");
  const avatarMenu = useLazyModule(fanAvatarMenuMod, avatarOpen);
  const actionsMenu = useLazyModule(chatActionsMenuMod, actionsOpen);
  const chatGallery = useLazyModule(chatGalleryMod, galleryOpen && canGallery);
  const findP = useCapability(accountId, "chat_search");
  const findOff = findP.mode === "grey" ? findP.reason : undefined;
  const findTap = useGreyTap(findOff);
  const platform = useAccountPlatform(accountId);
  const fallbackPlatform = useFallbackPlatform();
  const headerPlatform = platform ?? fallbackPlatform;
  // The Fan's OF user from the cache only, as the Thread reads it: no request
  // of the header's own. It gives the presence line and the verified badge
  // (OF's `isVerified`, on the cached user or the chat row, as the Clone reads
  // it, messages.js:1458-1462).
  const profile = useCachedOFUser<Seen & Pick<OFUserMini, "isVerified">>(accountId, fanId);
  const typing = useFanTyping(accountId, fanId);
  const verified = !!(chat.withUser.isVerified || profile?.isVerified);
  const editNameSlot = cn(MP.chatHeader.editName, verified ? MP.chatHeader.editNameAfterBadge : MP.chatHeader.editNameSlot, "flex-none");
  const mute = useChatMute(accountId, fanId, chat);
  const muteLabel = mute.muted ? "Unmute notifications" : "Mute notifications";
  const inboxGroup = fanInboxGroup(fanId, useSplitInboxConfig(accountId));

  return (
    <header className="bg-[var(--inf-pane,var(--color-panel))]">
      <div className={cn(MP.chatHeader.bar, "relative grid content-center items-center border-[var(--inf-rule,var(--color-border))]")}>
        <div data-chat-header-line="1" className="contents">
          {onBack && (
            <button
              type="button"
              onPointerEnter={preloadFanList}
              onFocus={preloadFanList}
              onPointerDown={preloadFanList}
              onClick={onBack}
              className={cn(MP.chatHeader.backButton, "col-start-1 row-start-1 row-end-3 grid place-items-center text-fg-dim hover:text-fg hover:bg-bg-elev-1")}
              title="Back to chat list"
              aria-label="Back"
            >
              <ArrowLeft aria-hidden className={MP.chatHeader.back} />
            </button>
          )}
          <div ref={avatarRef} className="contents">
            <button
              type="button"
              onPointerEnter={() => preloadQuietly(fanAvatarMenuMod)}
              onFocus={() => preloadQuietly(fanAvatarMenuMod)}
              onClick={() => setAvatarOpen((v) => !v)}
              aria-expanded={avatarOpen}
              aria-controls={avatarOpen ? avatarMenuId : undefined}
              className="col-start-2 col-end-4 row-start-1 row-end-3 grid grid-cols-subgrid grid-rows-subgrid min-w-0 text-left"
              title="Avatar menu"
            >
              <span className={cn(MP.chatHeader.nameRow, "col-start-1 col-end-3 row-start-1 flex items-center min-w-0")}>
                <span className={cn(MP.chatHeader.name, "min-w-0 truncate")} title={`@${username || chat.withUser.id} · ${accountLabel}`}>
                  {name}
                </span>
                {verified && (
                  <BadgeCheck role="img" aria-label="Verified" className={cn(MP.chatHeader.verified, "flex-none text-fg-dim")}>
                    <title>Verified</title>
                  </BadgeCheck>
                )}
                <span aria-hidden className={editNameSlot} />
              </span>
              <PresenceStatus accountId={accountId} fanId={fanId} chat={chat} profile={profile} typing={typing} />
            </button>
            {avatarOpen && avatarMenu && <avatarMenu.FanAvatarMenu id={avatarMenuId} accountId={accountId} fanId={fanId} />}
          </div>
          <div className={cn(MP.chatHeader.nameRow, "col-start-2 col-end-4 row-start-1 flex items-center min-w-0 pointer-events-none")}>
            <span aria-hidden data-name={name} className={cn(MP.chatHeader.name, "invisible min-w-0 truncate before:content-[attr(data-name)]")} />
            {verified && <span aria-hidden className={cn(MP.chatHeader.verified, "flex-none")} />}
            <span className={cn(editNameSlot, "relative")}>
              <button
                type="button"
                onPointerEnter={() => preloadQuietly(fanDrawerMod)}
                onFocus={() => preloadQuietly(fanDrawerMod)}
                onClick={onEditName}
                className={cn(MP.chatHeader.editNameTarget, "absolute grid place-items-center pointer-events-auto text-fg-dim hover:text-fg")}
                title="Edit name"
                aria-label="Edit name"
              >
                <Pencil aria-hidden className={MP.chatHeader.editName} />
              </button>
            </span>
          </div>
          <div className={cn(MP.chatHeader.right, "col-start-4 row-start-1 md:row-end-3 justify-self-end flex flex-none items-center")}>
            {inboxGroup != null && (
              <span
                data-inbox-group={inboxGroup}
                title={`Split Inbox: Inbox ${inboxGroup}`}
                className={cn(MP.ours.ChatHeader.inboxTag, "shrink-0 whitespace-nowrap bg-bg-elev-1 border-border text-fg-dim")}
              >
                Inbox {inboxGroup}
              </span>
            )}
            <OpenInNewTabButton accountId={accountId} fanId={fanId} name={name} />
            <div className="lg:hidden">
              <HeaderTranslate accountId={accountId} paneAligned />
            </div>
            <button
              type="button"
              data-track="chat-refresh"
              onClick={() => onRefresh()}
              className={cn(ICON_BUTTON, "hidden md:grid", RIGHT_ICON_COLOUR)}
              title="Refresh chat, fan info & re-cache"
              aria-label="Refresh"
            >
              <RotateCw aria-hidden className={cn(MP.chatHeader.iconButtonIcon, refreshing && "animate-spin")} />
            </button>
            <button
              type="button"
              data-track="drawer-toggle"
              onPointerEnter={() => preloadQuietly(fanDrawerMod)}
              onFocus={() => preloadQuietly(fanDrawerMod)}
              onClick={onToggleInsights}
              className={cn(MP.ours.ChatHeader.rightIcon, "grid place-items-center", RIGHT_ICON_COLOUR)}
              title="Fan insights"
              aria-label="Fan insights"
              aria-expanded={insightsOpen}
            >
              <Info aria-hidden className={MP.chatHeader.iconButtonIcon} />
            </button>
            <button
              type="button"
              onPointerEnter={() => preloadQuietly(chatActionsMenuMod)}
              onFocus={() => preloadQuietly(chatActionsMenuMod)}
              onClick={() => setActionsOpen((v) => !v)}
              className={cn(MP.ours.ChatHeader.rightIcon, MP.chatHeader.kebab, "grid place-items-center", RIGHT_ICON_COLOUR)}
              title="More actions"
              aria-label="More actions"
            >
              <EllipsisVertical aria-hidden className={MP.chatHeader.kebabIcon} />
            </button>
          </div>
        </div>
        <div
          data-chat-header-line="2"
          className={cn(
            MP.chatHeader.tools,
            "col-start-3 col-end-5 md:col-end-4 row-start-2 relative flex items-center whitespace-nowrap",
          )}
        >
          <Divider />
          <NotWiredIcon label="Priority" icon={Star} why="priority" platform={headerPlatform} notePlace="top-full left-0 mt-1" />
          <Divider />
          <button
            type="button"
            onClick={() => { void mute.toggle().catch(() => {}); }}
            disabled={mute.pending}
            className={cn(
              LINE_ICON,
              "flex-none disabled:opacity-50",
              mute.muted ? "text-[var(--inf-accent-text,var(--color-accent))]" : "text-fg-dim hover:text-fg",
            )}
            title={muteLabel}
            aria-label={muteLabel}
          >
            {mute.muted
              ? <BellOff aria-hidden className={MP.chatHeader.lineIcon} />
              : <Bell aria-hidden className={MP.chatHeader.lineIcon} />}
          </button>
          <Divider />
          <button
            type="button"
            onPointerEnter={() => preloadQuietly(fanDrawerMod)}
            onFocus={() => preloadQuietly(fanDrawerMod)}
            onClick={onOpenNotes}
            className={cn(LINE_ICON, "flex-none text-fg-dim hover:text-fg")}
            title="Notes"
            aria-label="Notes"
          >
            <FileText aria-hidden className={MP.chatHeader.lineIcon} />
          </button>
          <Divider />
          <NotWiredIcon label="Pinned chat" icon={Pin} why="pin" platform={headerPlatform} />
          {canGallery && (
            <>
              <Divider />
              <button
                type="button"
                onPointerEnter={() => preloadQuietly(chatGalleryMod)}
                onFocus={() => preloadQuietly(chatGalleryMod)}
                onClick={() => setGalleryOpen(true)}
                aria-haspopup="dialog"
                className={cn(LABEL_BUTTON, "flex-none text-fg-dim hover:text-fg")}
                title="Chat gallery"
              >
                <ImageIcon aria-hidden className={MP.chatHeader.labelIcon} />
                <span className={MP.chatHeader.labelText}>Gallery</span>
              </button>
            </>
          )}
          {findP.mode !== "hide" && (
            <>
              <Divider />
              <span className="relative flex flex-none">
                <button
                  type="button"
                  onPointerEnter={() => !findOff && preloadQuietly(chatSearchMod)}
                  onFocus={() => !findOff && preloadQuietly(chatSearchMod)}
                  {...(findTap.props ?? { onClick: onToggleFind, "aria-expanded": findOpen, title: "Search this conversation" })}
                  className={cn(
                    LABEL_BUTTON,
                    "flex-none",
                    findOff ? "text-fg-dim opacity-40 cursor-not-allowed"
                      : findOpen ? "text-[var(--inf-accent-text,var(--color-accent))]" : "text-fg-dim hover:text-fg",
                  )}
                >
                  <Search aria-hidden className={MP.chatHeader.labelIcon} />
                  <span className={MP.chatHeader.labelText}>Find</span>
                </button>
                <NotWiredNote open={findTap.open} className="top-full right-0 mt-1">{findOff}</NotWiredNote>
              </span>
            </>
          )}
        </div>
        {actionsOpen && actionsMenu && (
          <actionsMenu.ChatActionsMenu
            accountId={accountId}
            fanId={fanId}
            chat={chat}
            onClosed={() => setActionsOpen(false)}
            muted={mute.muted}
            mutePending={mute.pending}
            onToggleMute={mute.toggle}
          />
        )}
        {galleryOpen && canGallery && chatGallery && (
          <chatGallery.ChatGallery accountId={accountId} fanId={fanId} onClose={() => setGalleryOpen(false)} />
        )}
      </div>
    </header>
  );
});

const noopSubscribe = () => () => {};

function presenceKey(online: boolean, seenAt: string | null): string {
  if (online) return "1:Available now";
  const ago = fmtAgo(seenAt);
  return ago ? `0:Last seen ${ago}` : "0:Offline";
}

function PresenceStatus({ accountId, fanId, chat, profile, typing }: {
  accountId: string;
  fanId: FanId;
  chat: OFChatItem;
  profile: Seen | undefined;
  typing: boolean;
}) {
  const onRoster = useOnlineFanMembership(accountId, String(fanId));
  const seenAt = newestSeen(chat, profile);
  const pinnedOnline = !!(chat.isOnline || onRoster);
  const snap = () => presenceKey(pinnedOnline || isFanOnline(chat, profile, onRoster), seenAt);
  const key = useSyncExternalStore(pinnedOnline || !seenAt ? noopSubscribe : ageClock.subscribe, snap, snap);
  const online = key[0] === "1";
  const text = key.slice(2);
  return (
    <span className={cn(MP.chatHeader.status, "col-start-1 row-start-2 flex items-center min-w-0 whitespace-nowrap text-[var(--inf-presence-text,var(--color-fg-dim))]")}>
      <span aria-hidden className={cn(MP.chatHeader.statusDot, "flex-none", online ? "bg-[var(--inf-presence-online,var(--color-ok))]" : "bg-[var(--inf-offline,var(--color-fg-dim))]")} />
      <span className="min-w-0 truncate">{typing ? "is typing…" : text}</span>
    </span>
  );
}

export const CHAT_MUTE = "chat-mute";

function useChatMute(accountId: string, fanId: FanId, chat: OFChatItem) {
  const qc = useQueryClient();
  const [muted, setMuted] = useState(!!chat.isMutedNotifications);
  useEffect(() => { setMuted(!!chat.isMutedNotifications); }, [chat.isMutedNotifications]);
  const call = useMutation({
    mutationKey: [CHAT_MUTE, accountId, String(fanId)],
    mutationFn: (next: boolean) =>
      next
        ? relay.post(`/api/of/v2/chats/${fanId}/mute`, undefined, { accountId })
        : relay.delete(`/api/of/v2/chats/${fanId}/mute`, { accountId }),
    onSuccess: (_data, next) => {
      setMuted(next);
      patchCachedChat(qc, accountId, fanId, { isMutedNotifications: next });
    },
  });
  const toggle = async () => { await call.mutateAsync(!muted); };
  return { muted, pending: call.isPending, toggle };
}

// No relay route sets Priority or pins a chat.
function NotWiredIcon({ label, icon: Icon, why, platform, notePlace = "top-full left-1/2 -translate-x-1/2 mt-1" }: {
  label: string; icon: LucideIcon; why: NotWiredKey; platform?: AccountPlatform; notePlace?: string;
}) {
  return (
    <NotWiredButton why={why} platform={platform} label={label} className={cn(LINE_ICON, "text-fg-dim")} notePlace={notePlace}>
      <Icon aria-hidden className={MP.chatHeader.lineIcon} />
    </NotWiredButton>
  );
}
