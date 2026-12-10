"use client";

import { useInfiniteQuery, useMutation, useQuery, useQueryClient, type InfiniteData, type UseInfiniteQueryResult } from "@tanstack/react-query";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useReducer, useRef, useState } from "react";

import { CopilotPicker } from "@/components/chat/CopilotPicker";
import { MessageList, type ThreadControlMarks } from "@/components/chat/MessageList";
import { circleTitle } from "@/components/chat/redCircle";
import { UnreadMiniBadge } from "@/components/chat/UnreadMiniBadge";
import FanAvatar from "@/components/messages/FanAvatar";
import { useQuickReply } from "@/components/NotificationQuickReply";
import { useGrantedPages } from "@/components/shell/useGrantedPages";
import { EmptyState, IfButton, IfInput, IfTextArea, InflowwPageHeader } from "@/components/ui/infloww";
import { Skeleton } from "@/components/ui/Skeleton";
import { useIsDesktop } from "@/hooks/useIsDesktop";
import { SCRIPT_SOURCE } from "@/lib/chatSlots";
import type { FanId } from "@/lib/fanId";
import type { ControlId } from "@/lib/fanvueControls";
import {
  cursorLost, fanvueQuery, readFailure, useFanvueReads, type ChatsParams, type ChatsResp, type FanvueChat, type FanvueReads,
  type MeResp, type MessagesResp, type ReadFailure,
} from "@/lib/fanvueReads";
import { proxyImage } from "@/lib/mediaUrl";
import { ofPlainText } from "@/lib/ofRichText";
import { RelayError, type OFMessage } from "@/lib/relay";
import { useManagerControl } from "@/lib/useManagerControl";
import { cn } from "@/lib/utils";

import {
  isChatAlias, markAllFanvueChats, markDenied, markFanvueChat, rowCircle, sendDenied, sendRefusal, UNKNOWN_CHAT,
} from "./chatRead";
import { ControlButton } from "./ControlButton";
import { FanvueAiPanel } from "./FanvueAiPanel";
import { useFanvueCreator } from "./fanvueCreator";
import { buildChatsParams, emptyLine, INBOX_FILTERS, inboxFilters, isPlain, listGone } from "./inboxFilters";
import { writeError } from "./listWritesForm";
import { ReadFrame } from "./ReadFrame";
import { useFanvueLive } from "./useFanvueLive";

export const PAGE_SIZE = 20;
export const SEARCH_DEBOUNCE_MS = 300;
export const FOLDERS_PAGE = { limit: 50 } as const;
const START_PARAMS = buildChatsParams(INBOX_FILTERS, PAGE_SIZE);
export const THREAD_EMPTY = "No messages in this chat yet.";
export { UNKNOWN_CHAT };

const INBOX: ControlId = "/messages#inbox";
const SEARCH: ControlId = "/messages#search";
const LIST_FILTER: ControlId = "/messages#filter-list";
const COPILOT: ControlId = "/messages?chat={chatUuid}#copilot";
const FAN_AI_TOGGLE: ControlId = "/messages?chat={chatUuid}#fan-ai-toggle";
const SCRIPT_SUGGEST: ControlId = "/messages?chat={chatUuid}#script-suggest";
const COMPOSER: ControlId = "/messages?chat={chatUuid}#composer";
const SEND: ControlId = "/messages?chat={chatUuid}#send";
const StepAction = SCRIPT_SOURCE?.StepAction ?? null;
const MARKS = {
  thread: "/messages?chat={chatUuid}#thread",
  translate: "/messages?chat={chatUuid}#translate",
} as const satisfies ThreadControlMarks & Record<string, ControlId>;

const CHIP = cn(
  "h-7 rounded-md border border-border px-2.5 text-[12px] text-fg-dim transition-colors hover:border-border hover:text-fg",
  "aria-pressed:border-accent aria-pressed:text-accent",
);

const when = (iso?: string) =>
  iso ? new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "";

const fanName = (c: FanvueChat) => c.withUser.name || c.withUser.username || "Fan";

function chatPages(reads: FanvueReads, accountId: string, params: ChatsParams) {
  return {
    queryKey: ["fanvue-manager", accountId, "chats", "pages", params] as const,
    queryFn: ({ pageParam }: { pageParam: number }) => reads.chats({ ...params, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last: ChatsResp, _all: ChatsResp[], offset: number) => {
      const scanned = last.scanned ?? last.list.length;
      return last.hasMore && scanned > 0 ? offset + scanned : undefined;
    },
    staleTime: 60_000,
    retry: false as const,
  };
}

function threadPages(reads: FanvueReads, accountId: string, fanId: string) {
  return {
    queryKey: ["fanvue-manager", accountId, "messages", fanId, "pages"] as const,
    queryFn: ({ pageParam }: { pageParam: FanId | null }) =>
      reads.messages(fanId, { limit: PAGE_SIZE, order: "desc", peek: 1, ...(pageParam != null ? { before_id: pageParam } : {}) }),
    initialPageParam: null as FanId | null,
    getNextPageParam: (last: MessagesResp) => (last.hasMore ? last.nextBeforeId ?? last.list.at(-1)?.id : undefined),
    staleTime: 60_000,
    retry: false as const,
  };
}

function frame<D>(q: UseInfiniteQueryResult<D>) {
  const older = q.isFetchNextPageError;
  return { data: q.data, error: older ? null : q.error, isPending: q.isPending, isError: q.isError && !older, isFetching: q.isFetching, refetch: q.refetch };
}

const listed = (d: InfiniteData<ChatsResp>) => d.pages.flatMap((p) => p.list);

export function FanvueMessages() {
  const router = useRouter();
  const pathname = usePathname() ?? "";
  const search = useSearchParams();
  const { accountId, allowLegacyChat } = useFanvueCreator();
  const chat = search?.get("creator") || allowLegacyChat ? search?.get("chat") || null : null;
  const desktop = useIsDesktop();
  useFanvueLive(accountId);
  const go = (alias: string | null) => {
    const q = new URLSearchParams(search?.toString() ?? "");
    if (alias) {
      q.set("creator", accountId);
      q.set("chat", alias);
    } else q.delete("chat");
    const s = q.toString();
    router.push(s ? `${pathname}?${s}` : pathname, { scroll: false });
  };
  return (
    <div className="flex h-[calc(100dvh-var(--shell-top,56px)-3rem)] min-h-0">
      {(desktop || !chat) && (
        <Inbox open={chat} onOpen={go} className={desktop ? "w-[360px] shrink-0 border-r border-border" : "w-full"} />
      )}
      {(desktop || chat) && <Thread alias={chat} onBack={desktop ? undefined : () => go(null)} />}
    </div>
  );
}

function ControlField({ id, label, type = "text", className }: { id: ControlId; label: string; type?: string; className?: string }) {
  const c = useManagerControl(id, { field: true });
  if (!c) return null;
  return (
    <span className={cn("relative inline-flex", className)}>
      <IfInput aria-label={label} placeholder={label} type={type} defaultValue="" className="w-full" {...c.props} />
      {c.note}
    </span>
  );
}

const ROWS_SKELETON = (
  <div className="space-y-3 p-3">
    {[0, 1, 2, 3, 4].map((i) => (
      <div key={i} className="flex items-center gap-3">
        <Skeleton className="size-10 rounded-full" />
        <div className="flex-1 space-y-1.5">
          <Skeleton className="h-3 w-1/2" />
          <Skeleton className="h-3 w-3/4" />
        </div>
      </div>
    ))}
  </div>
);

function SearchField({ value, onChange, refusal }: { value: string; onChange: (v: string) => void; refusal?: ReadFailure }) {
  const c = useManagerControl(SEARCH, { field: true, refusal });
  if (!c) return null;
  return (
    <span className="relative inline-flex w-full">
      <IfInput aria-label="Search fans" placeholder="Search fans" value={value} onChange={(e) => onChange(e.target.value)}
        className="w-full" {...c.props} />
      {c.note}
    </span>
  );
}

function CursorLost({ message, onReload, control = INBOX }: { message: string; onReload: () => void; control?: ControlId }) {
  return (
    <div role="status" className="flex flex-col items-center gap-2 p-3 text-center text-[13px] text-fg-dim">
      <p>{message}</p>
      <button type="button" className={CHIP} data-oi-control={control} onClick={onReload}>Reload from the top</button>
    </div>
  );
}

function Inbox({ open, onOpen, className }: { open: string | null; onOpen: (alias: string) => void; className?: string }) {
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const qc = useQueryClient();
  const [filters, dispatch] = useReducer(inboxFilters, INBOX_FILTERS);
  useEffect(() => {
    if (filters.typed.trim() === filters.query) return;
    const t = setTimeout(() => dispatch({ type: "settle" }), SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [filters.typed, filters.query]);
  const pages = chatPages(reads, accountId, buildChatsParams(filters, PAGE_SIZE));
  const q = useInfiniteQuery(pages);
  const markAll = useMutation({ mutationFn: () => markAllFanvueChats(accountId) });
  const markAllDenied = markDenied(useGrantedPages());
  const foldersQuery = fanvueQuery(reads, accountId, "folders", FOLDERS_PAGE);
  const folders = useQuery(foldersQuery);
  const gone = listGone(filters, q.error);
  useEffect(() => {
    if (!gone) return;
    dispatch({ type: "listGone" });
    void qc.invalidateQueries({ queryKey: foldersQuery.queryKey });
  }, [gone, qc, foldersQuery.queryKey]);
  const refusal = isPlain(filters) && q.error ? readFailure(q.error) : undefined;
  const lost = cursorLost(q.error);
  const reload = () => void qc.resetQueries({ queryKey: pages.queryKey, exact: true });
  const inbox = useManagerControl(INBOX, { refusal });
  return (
    <section aria-label="Chats" className={cn("flex min-h-0 flex-col", className)}>
      <div className="space-y-2 border-b border-border p-3">
        <SearchField value={filters.typed} onChange={(text) => dispatch({ type: "type", text })} refusal={refusal} />
        <div className="flex flex-wrap items-center gap-1.5">
          <ControlButton id="/messages#filter-unread" className={CHIP} aria-pressed={filters.unread} onClick={() => dispatch({ type: "unread" })}
            refusal={refusal}>
            Unread
          </ControlButton>
          {(folders.data?.list ?? []).map((l) => (
            <ControlButton key={String(l.id)} id={LIST_FILTER} className={CHIP} aria-pressed={filters.listId === String(l.id)}
              onClick={() => dispatch({ type: "list", id: String(l.id) })} refusal={refusal}>
              {l.name || "List"}
            </ControlButton>
          ))}
          <ControlButton id="/messages#filter-online" className={CHIP}>Online</ControlButton>
          <ControlButton id="/messages#filter-tips" className={CHIP}>Tipped</ControlButton>
          <ControlButton id="/messages#filter-priority" className={CHIP}>Priority</ControlButton>
          <ControlButton id="/messages#row-price" className={CHIP}>Prices</ControlButton>
          <span className="flex-1" />
          <ControlButton id="/messages#mark-all-read" className={CHIP} onClick={() => markAll.mutate()}
            disabled={markAll.isPending} denied={markAllDenied}>Mark all read</ControlButton>
        </div>
      </div>
      {inbox && (
        <div className="relative min-h-0 flex-1 overflow-y-auto" {...inbox.props}>
          {lost && !q.data ? <CursorLost message={lost} onReload={reload} /> : (
            <ReadFrame query={frame(q)} isEmpty={(d) => listed(d).length === 0} empty={emptyLine(filters)}
              failed="Couldn't load chats." skeleton={ROWS_SKELETON}>
              {(d) => (
                <ul className="divide-y divide-border">
                  {listed(d).map((c) => (
                    <li key={String(c.withUser.id)}>
                      <ChatRow chat={c} accountId={accountId} active={open === String(c.withUser.id)} onOpen={onOpen} />
                    </li>
                  ))}
                </ul>
              )}
            </ReadFrame>
          )}
          {lost && q.data ? <CursorLost message={lost} onReload={reload} /> : !lost && q.hasNextPage && (
            <div className="flex justify-center p-3">
              <button type="button" className={CHIP} data-oi-control={INBOX} disabled={q.isFetchingNextPage}
                onClick={() => void q.fetchNextPage()}>
                {q.isFetchingNextPage ? "Loading…" : q.isFetchNextPageError ? "Couldn't load more chats · Retry" : "Load more chats"}
              </button>
            </div>
          )}
          {inbox.note}
        </div>
      )}
    </section>
  );
}

function ChatRow({ chat, accountId, active, onOpen }: {
  chat: FanvueChat;
  accountId: string;
  active: boolean;
  onOpen: (alias: string) => void;
}) {
  const name = fanName(chat);
  const circle = rowCircle(chat);
  const last = chat.lastMessage;
  const preview = last?.text ? ofPlainText(last.text) : last?.mediaCount ? "Media" : "";
  return (
    <button type="button" data-oi-control={INBOX} aria-current={active || undefined} onClick={() => onOpen(String(chat.withUser.id))}
      className={cn("flex w-full min-w-0 items-center gap-3 px-3 py-2.5 text-left hover:bg-bg-elev-1", active && "bg-bg-elev-1")}>
      <span className="relative shrink-0">
        <FanAvatar url={chat.withUser.avatar ?? null} accountId={accountId} alt={name} />
        {chat.withUser.isOnline && (
          <span aria-label="Online" className="absolute right-0 bottom-0 size-2.5 rounded-full border-2 border-bg bg-ok" />
        )}
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-baseline gap-2">
          <span className="truncate text-[14px] font-medium text-fg">{name}</span>
          <time dateTime={last?.createdAt} className="ml-auto shrink-0 text-[12px] text-fg-dim">{when(last?.createdAt)}</time>
        </span>
        <span className="flex items-center gap-2">
          <span className="truncate text-[13px] text-fg-dim">{preview}</span>
          {circle.kind === "count" && (
            <span aria-label={circleTitle(circle)} className="ml-auto flex shrink-0"><UnreadMiniBadge count={circle.text} /></span>
          )}
        </span>
      </span>
    </button>
  );
}

function Thread({ alias, onBack }: { alias: string | null; onBack?: () => void }) {
  const thread = useManagerControl(MARKS.thread);
  if (!thread) return null;
  return (
    <section aria-label="Chat" className="relative flex min-h-0 min-w-0 flex-1 flex-col" {...thread.props}>
      {alias === null
        ? <EmptyState size="sm" className="m-auto" text="Pick a chat to read it." />
        : isChatAlias(alias) ? <OpenChat key={alias} alias={alias} onBack={onBack} />
          : <NotInInbox onBack={onBack} />}
      {thread.note}
    </section>
  );
}

function NotInInbox({ onBack }: { onBack?: () => void }) {
  return (
    <>
      <InflowwPageHeader title="Chat" onBack={onBack} backControl={MARKS.thread} weight="medium" className="px-4" />
      <EmptyState size="sm" className="m-auto" text={UNKNOWN_CHAT} />
    </>
  );
}

function useLoadedChat(reads: FanvueReads, accountId: string, alias: string, inboxShown: boolean) {
  const qc = useQueryClient();
  const start = useInfiniteQuery({ ...chatPages(reads, accountId, START_PARAMS), enabled: false });
  const row = qc.getQueriesData<InfiniteData<ChatsResp>>({ queryKey: ["fanvue-manager", accountId, "chats", "pages"] })
    .flatMap(([, d]) => (d ? listed(d) : []))
    .find((c) => String(c.withUser.id) === alias);
  return { row, waiting: inboxShown && start.isPending };
}

const asBubbles = (d: InfiniteData<MessagesResp> | undefined): OFMessage[] =>
  (d?.pages ?? []).slice().reverse().flatMap((p) => p.list.slice().reverse().map((m) => ({ ...m, media: m.media ?? [] })));

const THREAD_SKELETON = (
  <div role="status" aria-label="Loading messages" className="flex min-h-0 flex-1 flex-col justify-end gap-3 p-4">
    {(["w-40", "w-56", "w-32", "w-48"] as const).map((w, i) => (
      <Skeleton key={w} className={cn("h-9 rounded-2xl", w, i % 2 ? "self-end" : "self-start")} />
    ))}
  </div>
);

function OpenChat({ alias, onBack }: { alias: string; onBack?: () => void }) {
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const desktop = useIsDesktop();
  const me = useQuery(fanvueQuery(reads, accountId, "me"));
  const qc = useQueryClient();
  const pages = threadPages(reads, accountId, alias);
  const q = useInfiniteQuery(pages);
  const lost = cursorLost(q.error);
  const reload = () => void qc.resetQueries({ queryKey: pages.queryKey, exact: true });
  const loaded = useLoadedChat(reads, accountId, alias, desktop);
  const one = useQuery({ ...fanvueQuery(reads, accountId, "chat", alias), enabled: !!accountId && !loaded.row && !loaded.waiting });
  const row = loaded.row ?? one.data;
  const messages = useMemo(() => asBubbles(q.data), [q.data]);
  const gone = !q.data && q.error instanceof RelayError && q.error.status === 404;
  const fanLast = q.data?.pages.flatMap((p) => p.list).find((m) => String(m.fromUser.id) === alias);
  const fan = fanLast?.fromUser;
  const avatar = row?.withUser.avatar ?? null;
  useMarkOpenRead(accountId, alias);
  return (
    <>
      <InflowwPageHeader title={row ? fanName(row) : fan?.username || "Chat"} onBack={onBack}
        extra={row?.withUser.isOnline ? <span role="img" aria-label="Online" className="-ml-4 size-2.5 shrink-0 rounded-full bg-ok" /> : undefined}
        backControl={MARKS.thread} weight="medium" className="px-4" />
      {gone ? <EmptyState size="sm" className="m-auto" text={UNKNOWN_CHAT} /> : (
        <>
          <ThreadActions accountId={accountId} fanId={alias} />
          <div className="flex min-h-0 flex-1">
            <div className="flex min-h-0 min-w-0 flex-1 flex-col">
              {!desktop && <PhoneAi accountId={accountId} fanId={alias} />}
              {lost && <CursorLost message={lost} onReload={reload} control={MARKS.thread} />}
              <ReadFrame query={frame(q)} isEmpty={(d) => d.pages.every((p) => p.list.length === 0)} empty={THREAD_EMPTY}
                failed="Couldn't load this chat." skeleton={THREAD_SKELETON}>
                {() => (
                  <MessageList
                    messages={messages}
                    ownerUserId={me.data?.id ?? null}
                    accountId={accountId}
                    fanId={alias}
                    isLoading={false}
                    isError={false}
                    hasOlder={!lost && !!q.hasNextPage}
                    loadingOlder={q.isFetchingNextPage}
                    olderFailed={!lost && q.isFetchNextPageError}
                    headSettled
                    onLoadOlder={() => void q.fetchNextPage()}
                    fanAvatar={proxyImage(avatar, accountId, null, 120) || null}
                    creatorAvatar={proxyImage(me.data?.avatar ?? null, accountId, null, 120) || null}
                    controlMarks={MARKS}
                  />
                )}
              </ReadFrame>
              <Composer accountId={accountId} fanId={alias} replyAt={fanLast?.createdAt ?? null} me={me.data} />
            </div>
            {desktop && <FanvueAiPanel accountId={accountId} fanId={alias} />}
          </div>
        </>
      )}
    </>
  );
}

function useMarkOpenRead(accountId: string, fanId: string) {
  const qc = useQueryClient();
  const denied = !!markDenied(useGrantedPages());
  const opened = useRef<string | null>(null);
  useEffect(() => {
    const key = `${accountId}:${fanId}`;
    if (!accountId || denied || opened.current === key) return;
    opened.current = key;
    markFanvueChat(qc, accountId, fanId, true).catch((e) => console.warn("[mark-as-read] failed", e));
  }, [qc, accountId, fanId, denied]);
}

function PhoneAi({ accountId, fanId }: { accountId: string; fanId: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="border-b border-border">
      <div className="px-4 py-2">
        <ControlButton id={FAN_AI_TOGGLE} className={CHIP} aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          Fan AI
        </ControlButton>
      </div>
      {open && <FanvueAiPanel accountId={accountId} fanId={fanId} className="max-h-[40vh] w-full border-l-0 border-t" />}
    </div>
  );
}

const READ_WRITES: Partial<Record<ControlId, boolean>> = {
  "/messages?chat={chatUuid}#mark-read": true,
  "/messages?chat={chatUuid}#mark-unread": false,
};
const THREAD_ACTIONS: [ControlId, string][] = [
  ["/messages?chat={chatUuid}#mark-read", "Mark read"],
  ["/messages?chat={chatUuid}#mark-unread", "Mark unread"],
  ["/messages?chat={chatUuid}#react", "React"],
  ["/messages?chat={chatUuid}#like", "Like"],
  ["/messages?chat={chatUuid}#pin", "Pin"],
  ["/messages?chat={chatUuid}#message-price", "Prices"],
  ["/messages?chat={chatUuid}#notes", "Notes"],
  ["/messages?chat={chatUuid}#nickname", "Nickname"],
  ["/messages?chat={chatUuid}#follow", "Follow"],
  ["/messages?chat={chatUuid}#unfollow", "Unfollow"],
  ["/messages?chat={chatUuid}#block", "Block"],
  ["/messages?chat={chatUuid}#restrict", "Restrict"],
];

function ThreadActions({ accountId, fanId }: { accountId: string; fanId: string }) {
  const qc = useQueryClient();
  const mark = useMutation({ mutationFn: (read: boolean) => markFanvueChat(qc, accountId, fanId, read) });
  const denied = markDenied(useGrantedPages());
  return (
    <div role="toolbar" aria-label="Chat actions" className="flex flex-wrap gap-1.5 border-b border-border px-4 py-2">
      {THREAD_ACTIONS.map(([id, label]) => {
        const read = READ_WRITES[id];
        return (
          <ControlButton key={id} id={id} className={CHIP}
            {...(read === undefined ? {} : { onClick: () => mark.mutate(read), disabled: mark.isPending, denied })}>
            {label}
          </ControlButton>
        );
      })}
      {mark.isError && <p role="status" className="w-full text-[13px] text-fg-dim">{writeError(mark.error)}</p>}
    </div>
  );
}

function Composer({ accountId, fanId, replyAt, me }: { accountId: string; fanId: string; replyAt: string | null; me?: MeResp }) {
  const qc = useQueryClient();
  const denied = sendDenied(useGrantedPages());
  const box = useManagerControl(COMPOSER, { field: true, denied });
  const send = useManagerControl(SEND, { denied });
  const copilot = useManagerControl(COPILOT);
  const suggest = useManagerControl(SCRIPT_SUGGEST);
  const reply = useQuickReply({
    accountId, fanId, fromUserId: me?.id, fromUserName: me?.name ?? me?.username ?? "you", thread: false,
  });
  const { text, sending, outcome } = reply.state;
  const setDraft = (t: string) => reply.dispatch({ type: "type", text: t });
  const submit = async () => {
    if (!(await reply.submit())?.ok) return;
    void qc.invalidateQueries({ queryKey: ["fanvue-manager", accountId, "messages", fanId] });
    void qc.invalidateQueries({ queryKey: ["fanvue-manager", accountId, "chats"] });
  };
  return (
    <div className="space-y-2 border-t border-border p-3">
      <ControlButton id="/messages#cannot-send" className={CHIP}>{"Can't-message notice"}</ControlButton>
      {box && (
        <div className="relative">
          <IfTextArea aria-label="Message" placeholder="Write a message…" rows={2} value={text}
            onChange={(e) => setDraft(e.target.value)} {...box.props} />
          {box.note}
        </div>
      )}
      {outcome?.ok && <p role="status" className="text-[12px] text-ok">Sent</p>}
      {outcome && !outcome.ok && <p role="alert" className="text-[12px] text-err">{sendRefusal(outcome.reason)}</p>}
      <div className="flex flex-wrap items-center gap-1.5">
        {copilot && <CopilotPicker accountId={accountId} fanId={fanId} onPick={setDraft} control={COPILOT} />}
        {suggest && StepAction && (
          <StepAction accountId={accountId} fanId={fanId} replyAt={replyAt} onDraft={setDraft} control={SCRIPT_SUGGEST} />
        )}
        <ControlField id="/messages?chat={chatUuid}#ppv-price" label="PPV price" type="number" className="w-28" />
        <ControlButton id="/messages?chat={chatUuid}#locked-text" className={CHIP}>Locked text</ControlButton>
        <ControlButton id="/messages?chat={chatUuid}#tag-users" className={CHIP}>Tag creators</ControlButton>
        <ControlButton id="/messages?chat={chatUuid}#gif-search" className={CHIP}>GIF</ControlButton>
        <span className="flex-1" />
        {send && (
          <span className="relative inline-flex">
            <IfButton variant="primary" aria-busy={sending || undefined} onClick={send.greyed ? undefined : () => void submit()}
              className="aria-disabled:cursor-not-allowed aria-disabled:opacity-50" {...send.props}>
              {sending ? "Sending…" : "Send"}
            </IfButton>
            {send.note}
          </span>
        )}
      </div>
    </div>
  );
}
