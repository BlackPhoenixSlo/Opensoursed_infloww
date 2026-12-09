"use client";

import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useReducer } from "react";

import { ifConfirm } from "@/components/ui/ifConfirm";
import { EmptyState, IfButton, IfInput, IfModal, IfSegmented } from "@/components/ui/infloww";
import type { IfOption } from "@/components/ui/ifSelect";
import { Badge } from "@/components/ui/primitives";
import { withCreator } from "@/lib/creatorHref";
import { sameUserId, type FanId } from "@/lib/fanId";
import { FANVUE_BASE } from "@/lib/fanvueManagerRoute";
import {
  fanvueQuery, refusalOf, useFanvueReads, type FanvueList, type FanvueReads, type LacksCode, type ListsResp, type ListUsersResp,
} from "@/lib/fanvueReads";
import { useManagerControl, type ManagerControl } from "@/lib/useManagerControl";

import { ControlButton } from "./ControlButton";
import { FanvueAvatar } from "./FanvueAvatar";
import { useFanvueCreator } from "./fanvueCreator";
import { InventoryLink, useCreator } from "./FanvueGenericPages";
import { fanvueListView, mergeFrames } from "./fanvueListView";
import { fanvueListWrites } from "./listWrites";
import {
  addedNote, buildNameWrite, canSubmitAdd, canSubmitName, LISTS_WRITES, listsWrites, MEMBERS_WRITES, membersWrites, writeError,
  type ListsAction, type ListsWrites, type MembersAction, type MembersWrites, type NameWrite,
} from "./listWritesForm";
import {
  buildListsQuery, buildMembersQuery, findList, listGaps, listHref, listOn, LISTS_FIND_CAP, LISTS_STATE, listsMore, listsState, MEMBERS_INITIAL,
  membersHasMore, membersMore, missingList, selectLists, type ListKind, type ListSort, type ListTypeFilter, type ListsView, type MembersView,
} from "./listsView";
import { ReadFrame, type FrameQuery } from "./ReadFrame";

const TYPES: IfOption<ListTypeFilter>[] = [
  { value: "all", label: "All" },
  { value: "smart", label: "Smart" },
  { value: "custom", label: "Custom" },
];
const SORTS: IfOption<ListSort>[] = [
  { value: "name", label: "Name" },
  { value: "members", label: "Most members" },
];
const KIND: Record<ListKind, string> = { smart: "Smart", custom: "Custom" };

const membersLabel = (n: number) => `${n} ${n === 1 ? "member" : "members"}`;
const listName = (l: Pick<FanvueList, "name">) => l.name || "Untitled list";

function useListWritten(accountId: string) {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: ["fanvue-manager", accountId, "lists"] });
    void qc.invalidateQueries({ queryKey: ["fanvue-manager", accountId, "listUsers"] });
  };
}

function WriteNote({ note }: { note: string | null }) {
  return note ? <p role="status" className="text-[14px] text-fg-dim">{note}</p> : null;
}

export function FanvueLists() {
  const [state, dispatch] = useReducer(listsState, LISTS_STATE);
  const { view } = state;
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const pages = useQueries({ queries: buildListsQuery(state).map((p) => fanvueQuery(reads, accountId, "lists", p)) });
  const frame = mergeFrames<ListsResp>(pages);
  const refusal = refusalOf(frame.error);
  const filter = useManagerControl("/lists#filter", { refusal });
  const search = useManagerControl("/lists#search", { refusal, field: true });
  const sort = useManagerControl("/lists#sort", { refusal });
  const list = useManagerControl("/lists#list", { refusal });
  const hasMore = !!pages.at(-1)?.data?.hasMore;
  const more = hasMore && !frame.isFetching;
  const [w, wd] = useReducer(listsWrites, LISTS_WRITES);
  const written = useListWritten(accountId);
  const writes = fanvueListWrites(accountId);
  const nameM = useMutation({
    mutationFn: (x: NameWrite) => writes.name(x),
    onSuccess: (_d, x) => {
      wd({ type: "done", note: x.kind === "create" ? `Created "${x.name}"` : `Renamed to "${x.name}"` });
      written();
    },
    onError: (e) => wd({ type: "failed", error: writeError(e) }),
  });
  const delM = useMutation({
    mutationFn: (l: FanvueList) => writes.remove(l.id),
    onSuccess: (_d, l) => {
      wd({ type: "done", note: `Deleted "${listName(l)}"` });
      written();
    },
    onError: (e) => wd({ type: "done", note: writeError(e) }),
  });
  const onDelete = async (l: FanvueList) => {
    if (!(await ifConfirm(`Delete the list "${listName(l)}"? This can't be undone.`, { danger: true, confirmLabel: "Delete" }))) return;
    delM.mutate(l);
  };
  return (
    <div className="flex flex-col gap-4 p-4 lg:p-6">
      <div className="flex flex-wrap items-center gap-3">
        {search && (
          <span className="relative inline-flex max-lg:w-full">
            <IfInput search aria-label="Search lists" placeholder="Search lists" value={view.search} className="w-56 max-lg:w-full"
              onChange={(e) => dispatch({ type: "setSearch", search: e.target.value })} {...search.props} />
            {search.note}
          </span>
        )}
        {filter && (
          <div className="relative">
            <IfSegmented aria-label="Type" options={TYPES} value={view.filter} optionProps={filter.props}
              onChange={(f) => !filter.greyed && dispatch({ type: "setFilter", filter: f })} />
            {filter.note}
          </div>
        )}
        {sort && (
          <div className="relative">
            <IfSegmented aria-label="Sort" options={SORTS} value={view.sort} optionProps={sort.props}
              onChange={(v) => !sort.greyed && dispatch({ type: "setSort", sort: v })} />
            {sort.note}
          </div>
        )}
        <div className="flex flex-wrap gap-2 lg:ml-auto">
          <ControlButton id="/lists#new-smart">New smart list</ControlButton>
          <ControlButton id="/lists#create" variant="primary" onClick={() => wd({ type: "create" })}>Create list</ControlButton>
        </div>
      </div>
      <WriteNote note={w.note} />
      {w.dialog && <NameModal w={w} dispatch={wd} busy={nameM.isPending} onSubmit={(x) => nameM.mutate(x)} />}
      {list && (
        <section aria-label="Lists" className="relative flex flex-col gap-3" {...list.props}>
          <ReadFrame query={frame} isEmpty={(d) => d.every((p) => p.list.length === 0)} empty="No lists yet." failed="Couldn't load lists.">
            {(d) => (
              <ListRows rows={d.flatMap((p) => p.list)} view={view} partial={hasMore} busy={delM.isPending}
                onRename={(l) => wd({ type: "rename", id: l.id, was: l.name ?? "" })} onDelete={(l) => void onDelete(l)} />
            )}
          </ReadFrame>
          {more && (
            <IfButton className="self-center" onClick={() => dispatch(listsMore(state))} {...list.props}>
              Load more
            </IfButton>
          )}
          {listGaps(pages.map((p) => p.data)).map((reason) => <GapNote key={reason} reason={reason} />)}
          {list.note}
        </section>
      )}
    </div>
  );
}

const GAP_LABEL: Record<string, string> = { "platform_lacks:dynamic_lists": "Some smart lists aren't available: Fanvue's official API doesn't offer them" };

function GapNote({ reason }: { reason: LacksCode }) {
  const text = GAP_LABEL[reason] ?? "Part of this page isn't available: Fanvue's official API doesn't offer it";
  return (
    <p aria-disabled="true" title={text} data-oi-reason={reason}
      className="rounded-md border border-dashed border-border px-4 py-3 text-center text-[14px] text-fg-dim opacity-60">
      {text}
    </p>
  );
}

type RowWrites = { busy: boolean; onRename: (l: FanvueList) => void; onDelete: (l: FanvueList) => void };

function NameModal({ w, dispatch, busy, onSubmit }: {
  w: ListsWrites;
  dispatch: (a: ListsAction) => void;
  busy: boolean;
  onSubmit: (x: NameWrite) => void;
}) {
  const create = w.dialog?.kind === "create";
  const submit = () => {
    const x = buildNameWrite(w);
    if (x && !busy) onSubmit(x);
  };
  const close = () => dispatch({ type: "close" });
  return (
    <IfModal title={create ? "Create list" : "Rename list"} width={420} onClose={close}
      footer={
        <>
          <IfButton onClick={close}>Cancel</IfButton>
          <IfButton variant="primary" disabled={!canSubmitName(w) || busy} onClick={submit}>
            {busy ? "Saving…" : create ? "Create" : "Rename"}
          </IfButton>
        </>
      }>
      <IfInput autoFocus aria-label="List name" placeholder="List name" value={w.name} className="w-full"
        onChange={(e) => dispatch({ type: "edit", name: e.target.value })}
        onKeyDown={(e) => { if (e.key === "Enter") submit(); }} />
      {w.error && <p role="alert" className="mt-2 text-[13px] text-err">{w.error}</p>}
    </IfModal>
  );
}

function ListRows({ rows, view, partial, ...writes }: { rows: FanvueList[]; view: ListsView; partial: boolean } & RowWrites) {
  const shown = selectLists(rows, view);
  const smart = rows.filter((l) => l.type === "smart").length;
  return (
    <>
      <p className="text-[14px] text-fg-dim">
        {shown.length} shown · {smart} smart · {rows.length - smart} custom
        {partial && ` · Filters apply to the ${rows.length} loaded. Load more for the rest.`}
      </p>
      {shown.length === 0 ? (
        <p className="text-[14px] text-fg-dim">No lists match these filters.</p>
      ) : (
        <ul className="flex flex-col gap-3">
          {shown.map((l) => <ListRow key={l.id} l={l} {...writes} />)}
        </ul>
      )}
    </>
  );
}

function ListRow({ l, busy, onRename, onDelete }: { l: FanvueList } & RowWrites) {
  const open = useManagerControl("/lists#open");
  const creator = useCreator();
  const name = listName(l);
  return (
    <li className="flex flex-col gap-2 rounded-[12px] bg-bg-elev-1 p-4 lg:flex-row lg:items-center lg:justify-between">
      <div className="flex min-w-0 flex-col gap-1">
        <div className="flex flex-wrap items-center gap-2 text-[14px]">
          <Badge color={l.type === "smart" ? "info" : "muted"}>{KIND[l.type]}</Badge>
          {open && !open.greyed ? (
            <Link href={withCreator(`${FANVUE_BASE}${listHref(l)}`, creator)} className="break-words font-medium text-fg hover:text-accent" {...open.props}>
              {name}
            </Link>
          ) : (
            <span className="break-words font-medium text-fg">{name}</span>
          )}
        </div>
        <p className="text-[12px] text-fg-dim">{membersLabel(l.usersCount)}</p>
      </div>
      {(l.canUpdate || l.canDelete) && (
        <div className="flex shrink-0 flex-wrap gap-2">
          {l.canUpdate && <ControlButton id="/lists#rename" aria-label={`Rename ${name}`} onClick={() => onRename(l)}>Rename</ControlButton>}
          {l.canDelete && (
            <ControlButton id="/lists#delete" aria-label={`Delete ${name}`} disabled={busy} onClick={() => onDelete(l)}>Delete</ControlButton>
          )}
        </div>
      )}
    </li>
  );
}

type MembersPage = "/lists/{smartList}" | "/lists/custom/{uuid}";

export const FanvueSmartListMembers = () => <ListMembers kind="smart" page="/lists/{smartList}" />;
export const FanvueCustomListMembers = () => <ListMembers kind="custom" page="/lists/custom/{uuid}" />;

function ListMembers({ kind, page }: { kind: ListKind; page: MembersPage }) {
  const id = decodeURIComponent((usePathname() ?? "").split("/").pop() ?? "");
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const qc = useQueryClient();
  const lookup = useQuery({
    ...fanvueQuery(reads, accountId, "lists"),
    queryKey: ["fanvue-manager", accountId, "lists", "find", id] as const,
    queryFn: () => findList((p) => qc.fetchQuery(fanvueQuery(reads, accountId, "lists", p)), id),
  });
  const row = lookup.data ? listOn(lookup.data, kind) : null;
  const [view, dispatch] = useReducer(fanvueListView<MembersView>, MEMBERS_INITIAL);
  const pages = useQueries({
    queries: buildMembersQuery(view).map((p) => ({ ...fanvueQuery(reads, accountId, "listUsers", id, p), enabled: !!accountId && !!row })),
  });
  const frame = mergeFrames<ListUsersResp>(pages);
  const members = useManagerControl(`${page}#members`, { refusal: refusalOf(lookup.error ?? frame.error) });
  const [w, wd] = useReducer(membersWrites, MEMBERS_WRITES);
  const written = useListWritten(accountId);
  const writes = fanvueListWrites(accountId);
  const addM = useMutation({
    mutationFn: (picked: FanId[]) => writes.addUsers(id, picked),
    onSuccess: (out, picked) => {
      wd({ type: "done", note: addedNote(out, id, picked) });
      written();
    },
    onError: (e) => wd({ type: "failed", error: writeError(e) }),
  });
  const removeM = useMutation({
    mutationFn: (u: ListUsersResp[number]) => writes.removeUser(id, u.id),
    onSuccess: (_d, u) => {
      wd({ type: "done", note: `Removed ${fanName(u)}` });
      written();
    },
    onError: (e) => wd({ type: "done", note: writeError(e) }),
  });
  const memberWrites: MemberWrites = {
    note: w.note, busy: removeM.isPending, onAdd: () => wd({ type: "add" }), onRemove: (u) => removeM.mutate(u),
  };
  return (
    <div className="flex flex-col gap-4 p-4 lg:p-6">
      <InventoryLink pattern="/lists" className="self-start text-[13px] text-accent hover:text-accent-hover">← Lists</InventoryLink>
      {members && (
        <section aria-label="List members" className="relative flex flex-col gap-3" {...members.props}>
          <ReadFrame query={lookup} failed="Couldn't load this list.">
            {(found) => {
              if (!row && found.partial) return <ListBeyondCap />;
              if (!row || missingList(frame.error)) return <ListNotFound />;
              return (
                <Members row={row} frame={frame} more={membersHasMore(frame.data ?? []) && !frame.isFetching}
                  onMore={() => dispatch(membersMore(pages.length))} moreProps={members.props} writes={memberWrites} />
              );
            }}
          </ReadFrame>
          {members.note}
        </section>
      )}
      {w.adding && (
        <AddMembersModal w={w} dispatch={wd} reads={reads} accountId={accountId} busy={addM.isPending}
          inList={(frame.data ?? []).flat().map((u) => u.id)} onSubmit={(picked) => addM.mutate(picked)} />
      )}
    </div>
  );
}

const fanName = (u: { name?: string; username?: string }) => u.name || u.username || "Fan";

type MemberWrites = { note: string | null; busy: boolean; onAdd: () => void; onRemove: (u: ListUsersResp[number]) => void };

const CHATS_FIRST_PAGE = { limit: 50 };

function AddMembersModal({ w, dispatch, reads, accountId, busy, inList, onSubmit }: {
  w: MembersWrites;
  dispatch: (a: MembersAction) => void;
  reads: FanvueReads;
  accountId: string;
  busy: boolean;
  inList: readonly FanId[];
  onSubmit: (picked: FanId[]) => void;
}) {
  const chats = useQuery(fanvueQuery(reads, accountId, "chats", CHATS_FIRST_PAGE));
  const close = () => dispatch({ type: "close" });
  const n = w.picked.length;
  return (
    <IfModal title="Add members" width={420} onClose={close}
      footer={
        <>
          <IfButton onClick={close}>Cancel</IfButton>
          <IfButton variant="primary" disabled={!canSubmitAdd(w) || busy} onClick={() => !busy && onSubmit(w.picked)}>
            {busy ? "Adding…" : n > 0 ? `Add ${n}` : "Add"}
          </IfButton>
        </>
      }>
      <ReadFrame query={chats} isEmpty={(d) => d.list.length === 0} empty="No fans in your chats yet." failed="Couldn't load fans.">
        {(d) => (
          <ul aria-label="Fans" className="flex flex-col gap-1">
            {d.list.map((c) => {
              const u = c.withUser;
              const already = inList.some((m) => sameUserId(m, u.id));
              const name = fanName(u);
              return (
                <li key={u.id}>
                  <label className="flex min-w-0 items-center gap-3 rounded-md px-2 py-2 hover:bg-bg-elev-1">
                    <input type="checkbox" className="size-4 shrink-0" disabled={already}
                      checked={already || w.picked.some((p) => sameUserId(p, u.id))} onChange={() => dispatch({ type: "toggle", id: u.id })} />
                    <span className="min-w-0 flex-1 truncate text-[14px] text-fg">{name}</span>
                    {already && <span className="shrink-0 text-[12px] text-fg-dim">In list</span>}
                  </label>
                </li>
              );
            })}
          </ul>
        )}
      </ReadFrame>
      {w.error && <p role="alert" className="mt-2 text-[13px] text-err">{w.error}</p>}
    </IfModal>
  );
}

function ListNotFound() {
  return (
    <EmptyState size="sm" text="List not found."
      help={<p className="mt-1 max-w-md text-[13px] text-fg-dim">It may have been deleted, or the link is out of date.</p>} />
  );
}

function ListBeyondCap() {
  return <EmptyState size="sm" text={`This list isn't in the first ${LISTS_FIND_CAP} lists, so it can't be shown.`} />;
}

function Members({ row, frame, more, onMore, moreProps, writes }: {
  row: FanvueList;
  frame: FrameQuery<ListUsersResp[]>;
  more: boolean;
  onMore: () => void;
  moreProps: ManagerControl["props"];
  writes: MemberWrites;
}) {
  const custom = row.type === "custom";
  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 flex-wrap items-baseline gap-2">
          <h2 className="break-words text-[16px] font-medium text-fg">{row.name || "Untitled list"}</h2>
          <Badge color={custom ? "muted" : "info"}>{KIND[row.type]}</Badge>
          <span className="text-[14px] text-fg-dim">{membersLabel(row.usersCount)}</span>
        </div>
        {custom && row.canAddUsers && (
          <ControlButton id="/lists/custom/{uuid}#members-add" variant="primary" onClick={writes.onAdd}>Add members</ControlButton>
        )}
      </div>
      <WriteNote note={writes.note} />
      <ReadFrame query={frame} isEmpty={(d) => d.every((p) => p.length === 0)} empty="No one is in this list yet." failed="Couldn't load this list's members.">
        {(d) => (
          <ul className="flex flex-col gap-2">
            {d.flat().map((u) => {
              const name = fanName(u);
              return (
                <li key={u.id} className="flex items-center justify-between gap-3 rounded-[12px] bg-bg-elev-1 px-4 py-3">
                  <div className="flex min-w-0 items-center gap-3">
                    <FanvueAvatar src="" name={name} className="size-9" />
                    <div className="min-w-0">
                      <p className="truncate text-[14px] text-fg">{name}</p>
                      {u.username && <p className="truncate text-[12px] text-fg-dim">@{u.username}</p>}
                    </div>
                  </div>
                  {custom && row.canManageUsers && (
                    <ControlButton id="/lists/custom/{uuid}#remove" className="shrink-0" aria-label={`Remove ${name}`} disabled={writes.busy}
                      onClick={() => writes.onRemove(u)}>
                      Remove
                    </ControlButton>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </ReadFrame>
      {more && <IfButton className="self-center" onClick={onMore} {...moreProps}>Load more</IfButton>}
    </>
  );
}
