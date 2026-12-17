"use client";

import { useMemo, useReducer } from "react";
import { createPortal } from "react-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ListFilter, Plus, Search } from "lucide-react";

import { IfButton, IfModal } from "@/components/ui/infloww";
import { fanListsQuery } from "@/components/audience/fanLists";
import { useAllChatFolders } from "@/hooks/useChatFolders";
import { ofUserFullKey, ofUserNameKey, useOFUser, type OFUser } from "@/hooks/useOFUser";
import { relay } from "@/lib/relay";
import { proxyImage } from "@/lib/mediaUrl";
import { chatToolWrites } from "@/lib/ofMirrorChatTools";
import { message } from "@/lib/ofMirrorWrites";
import type { FanId } from "@/lib/fanId";
import { cn } from "@/lib/utils";
import {
  buildPayload, canCreate, createdListId, INITIAL_SAVE_TO_LISTS, listRows, saveToListsReducer, subline, withMembership, type ListRow,
} from "./saveToLists";

const ICON_BTN = "grid h-8 w-8 place-items-center rounded-md text-fg-dim hover:text-fg aria-pressed:text-fg";

export function SaveToListsModal({ accountId, fanId, onClose }: { accountId: string; fanId: FanId; onClose: () => void }) {
  const qc = useQueryClient();
  const ofUserQ = useOFUser(accountId, fanId);
  const states = ofUserQ.data?.listsStates ?? [];
  const [s, dispatch] = useReducer(saveToListsReducer, INITIAL_SAVE_TO_LISTS);
  const listsQ = useQuery({ ...fanListsQuery(accountId), enabled: !!accountId });
  const lists = listsQ.data;
  const foldersQ = useAllChatFolders(accountId);
  const loading = ofUserQ.isLoading || foldersQ.isLoading || listsQ.isLoading;
  const loadError = ofUserQ.error ?? foldersQ.error;
  const writes = useMemo(() => chatToolWrites(accountId, String(fanId), qc), [accountId, fanId, qc]);
  const rows = listRows(states, s, ofUserQ.isSuccess ? foldersQ.data : undefined);

  const write = (id: string, name: string, on: boolean) => {
    dispatch({ type: "toggle", id, on });
    writes.list(id, on).then(
      () => {
        dispatch({ type: "saved", id });
        qc.setQueryData<OFUser>(ofUserFullKey(accountId, fanId), (prev) => prev && { ...prev, listsStates: withMembership(prev.listsStates ?? [], id, name, on) });
        void qc.invalidateQueries({ queryKey: ofUserNameKey(accountId, fanId) });
        void qc.invalidateQueries({ queryKey: ["chat-folders", accountId] });
        void qc.invalidateQueries({ queryKey: ["fan-lists", accountId] });
      },
      (e) => dispatch({ type: "failed", id, name, message: message(e) }),
    );
  };
  const create = () => {
    if (!canCreate(s) || loading) return;
    const body = buildPayload(s);
    dispatch({ type: "create" });
    const known = new Set([...states, ...(foldersQ.data ?? []), ...(lists ?? [])].map((l) => String(l.id)).concat(s.created.map((c) => c.id)));
    relay.post<{ id?: number | string } | null>("/api/of/v2/lists", body, { accountId })
      .then(async (made) => createdListId(made, undefined, body.name, known)
        ?? createdListId(null, await qc.fetchQuery({ ...fanListsQuery(accountId), staleTime: 0 }), body.name, known))
      .then(
        (id) => {
          if (!id) return dispatch({ type: "createFailed", message: "no list id came back" });
          dispatch({ type: "created", id, name: body.name });
          write(id, body.name, true);
        },
        (e) => dispatch({ type: "createFailed", message: message(e) }),
      );
  };

  const toggle = (r: ListRow) => {
    if (!r.locked && !r.pending) write(r.id, r.name, !r.on);
  };

  return createPortal(
    <IfModal title="Save to lists" closable={false} keyboard onClose={onClose}
      footer={
        <>
          {s.naming ? (
            <form className="mr-auto flex min-w-0 flex-1 items-center gap-2" onSubmit={(e) => { e.preventDefault(); create(); }}>
              <input
                autoFocus
                aria-label="List name"
                placeholder="List name"
                value={s.name}
                onChange={(e) => dispatch({ type: "name", name: e.target.value })}
                className="h-8 min-w-0 flex-1 rounded-md border border-border bg-bg px-3 text-fg focus:border-accent focus:outline-none"
              />
              <IfButton type="submit" variant="primary" disabled={!canCreate(s) || loading}>Create</IfButton>
            </form>
          ) : (
            <IfButton variant="link" icon={Plus} className="mr-auto" onClick={() => dispatch({ type: "naming" })}>New list</IfButton>
          )}
          <IfButton onClick={onClose}>Close</IfButton>
          {s.createError && <p role="alert" className="basis-full text-err">{s.createError}</p>}
        </>
      }
    >
      <div className="absolute right-5 top-4 flex items-center gap-1">
        <button type="button" aria-label="Search" title="Search" aria-pressed={s.searching} className={ICON_BTN} onClick={() => dispatch({ type: "search" })}>
          <Search className="h-5 w-5" aria-hidden />
        </button>
        <button type="button" aria-label="Sort" title="Sort A to Z" aria-pressed={s.sorted} className={ICON_BTN} onClick={() => dispatch({ type: "sort" })}>
          <ListFilter className="h-5 w-5" aria-hidden />
        </button>
      </div>
      {s.searching && (
        <input
          autoFocus
          aria-label="Search"
          placeholder="Search"
          value={s.q}
          onChange={(e) => dispatch({ type: "q", q: e.target.value })}
          className="mb-3 h-8 w-full rounded-md border border-border bg-bg px-3 text-fg focus:border-accent focus:outline-none"
        />
      )}
      {loading && <p className="mb-3 text-fg-dim">Loading lists…</p>}
      {loadError && <p role="alert" className="mb-3 text-err">Could not load lists: {loadError.message}</p>}
      <ul className="flex flex-col gap-2">
        {rows.map((r) => {
          const users = lists?.find((l) => String(l.id) === r.id)?.users?.slice(0, 3) ?? [];
          const sub = subline(r.id, lists);
          return (
            <li key={r.id}>
              <button
                type="button"
                role="checkbox"
                aria-checked={r.on}
                aria-busy={r.pending || undefined}
                disabled={r.locked}
                title={r.locked ? "OnlyFans keeps this list" : undefined}
                onClick={() => toggle(r)}
                className="flex w-full items-center gap-4 rounded-lg bg-bg-elev-2 px-4 py-3 text-left hover:bg-bg-elev-1 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <span aria-hidden className={cn("grid h-5 w-5 shrink-0 place-items-center rounded-full border-2", r.on ? "border-accent" : "border-fg-dim")}>
                  {r.on && <span className="h-2.5 w-2.5 rounded-full bg-accent" />}
                </span>
                <span className="flex min-w-0 flex-1 flex-col">
                  <span className="truncate text-fg">{r.name}</span>
                  {sub && <span className="truncate text-fg-dim">{sub}</span>}
                </span>
                {users.length > 0 && (
                  <span aria-hidden className="flex shrink-0 -space-x-2">
                    {users.map((u) => {
                      const src = proxyImage(u.avatarThumbs?.c50 || u.avatarThumbs?.c144 || u.avatar, accountId);
                      return (
                        <span key={u.id} className="grid h-8 w-8 place-items-center overflow-hidden rounded-full border border-border bg-bg text-accent">
                          {src ? <img src={src} alt="" className="h-full w-full object-cover" /> : (u.name ?? u.username ?? "").slice(0, 2)}
                        </span>
                      );
                    })}
                  </span>
                )}
              </button>
              {r.error && <p role="alert" className="px-4 pt-1 text-err">{r.error}</p>}
            </li>
          );
        })}
      </ul>
    </IfModal>,
    document.body,
  );
}
