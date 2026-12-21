"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useReducer } from "react";

import { writable, buildMove } from "@/components/fansly-manager/fanslyVaultForm";
import { useVaultFolderWrites } from "@/components/fanvue-manager/useVaultFolderWrites";
import { VaultNameModal } from "@/components/fanvue-manager/VaultNameModal";
import {
  buildRemovePayload, canRemove, canSubmitAdd, VAULT_WRITES, vaultWrites, type MediaMove, type VaultWrites, type VaultWritesAction,
} from "@/components/fanvue-manager/vaultWritesForm";
import { useGrantedPages } from "@/components/shell/useGrantedPages";
import { ifConfirm } from "@/components/ui/ifConfirm";
import { EmptyState, IfBody, IfButton, IfModal } from "@/components/ui/infloww";
import { Skeleton } from "@/components/ui/Skeleton";
import { blurImageClass, useBlurMode } from "@/hooks/useBlurMode";
import { fetchAllVaultLists } from "@/hooks/useVaultMedia";
import { sameUserId, type FanId } from "@/lib/fanId";
import { vaultTileThumb } from "@/lib/mediaUrl";
import { deniedPage } from "@/lib/navData";
import { relay, type VaultList, type VaultMediaResp } from "@/lib/relay";
import { cn } from "@/lib/utils";

const GRID = "grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-6";
const PAGE = 100;
const VAULT_PRO = "/growth/vault-pro";

export function FanslyVault({ accountId }: { accountId: string }) {
  const [w, wd] = useReducer(vaultWrites, VAULT_WRITES);
  const { folder } = w;
  const canWrite = deniedPage(VAULT_PRO, useGrantedPages()) === null;
  const [blurMode] = useBlurMode();
  const blurCls = blurImageClass(blurMode);
  const lists = useQuery({
    queryKey: ["fansly-manager", accountId, "vaultLists"],
    queryFn: () => fetchAllVaultLists({ accountId }, { revalidate: true }),
  });
  const media = useInfiniteQuery({
    queryKey: ["fansly-manager", accountId, "vaultMedia", folder === null ? null : String(folder)],
    initialPageParam: 0,
    getNextPageParam: (last: VaultMediaResp, pages) =>
      last.hasMore && last.list.length > 0 ? pages.reduce((n, p) => n + p.list.length, 0) : undefined,
    queryFn: ({ pageParam }) => relay.get<VaultMediaResp>(
      `/api/of/v2/vault/media?limit=${PAGE}&offset=${pageParam}&revalidate=1${folder === null ? "" : `&list_id=${encodeURIComponent(String(folder))}`}`,
      { accountId },
    ),
  });
  const albums = lists.data?.list ?? [];
  const current = folder === null ? null : albums.find((l) => sameUserId(l.id, folder)) ?? null;
  const nameOf = (id: FanId | null) => albums.find((l) => sameUserId(l.id, id))?.name ?? "the album";
  const { nameM, delM, moveM, removeM, busy } = useVaultFolderWrites(accountId, "fansly-manager", wd, nameOf);
  const own = writable(current);
  const shown = media.data?.pages.flatMap((p) => p.list) ?? [];

  const onDelete = async () => {
    if (!current || !own || busy) return;
    const ok = await ifConfirm(`Delete the album "${current.name}"? Its media stay in the vault.`, { danger: true, confirmLabel: "Delete" });
    if (ok) delM.mutate(current);
  };

  if (lists.isError) {
    return <IfBody><EmptyState kind="error" text="Could not load the albums." onRetry={() => void lists.refetch()} className="mt-16" /></IfBody>;
  }

  return (
    <IfBody>
      {lists.isPending ? (
        <div className="mb-4 flex gap-2"><Skeleton className="h-8 w-24" /><Skeleton className="h-8 w-24" /></div>
      ) : (
        <div role="group" aria-label="Albums" className="mb-4 flex flex-wrap gap-2">
          {[{ id: null, name: "All media" }, ...albums].map((l) => {
            const on = l.id === null ? folder === null : sameUserId(l.id, folder);
            return (
              <button key={String(l.id)} type="button" aria-pressed={on} onClick={() => wd({ type: "folder", id: l.id })}
                className={cn("rounded-full border px-3 py-1 text-[14px]", on ? "border-accent text-accent" : "border-border text-fg hover:text-accent")}>
                {l.name}
              </button>
            );
          })}
        </div>
      )}
      {canWrite && (
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <IfButton disabled={busy} onClick={() => wd({ type: "create" })}>New album</IfButton>
          <IfButton disabled={!own || busy} onClick={() => current && wd({ type: "rename", id: current.id, was: current.name })}>Rename album</IfButton>
          <IfButton disabled={!own || busy} onClick={() => void onDelete()}>Delete album</IfButton>
          <IfButton onClick={() => wd({ type: "selecting", on: !w.selecting })}>{w.selecting ? "Cancel" : "Select"}</IfButton>
          {w.selecting && (
            <>
              <span className="text-[14px] text-fg-dim">{w.picked.length} selected</span>
              <IfButton disabled={w.picked.length === 0 || busy} onClick={() => wd({ type: "addTo" })}>{own ? "Move to album" : "Add to album"}</IfButton>
              {own && (
                <IfButton disabled={!canRemove(w) || busy} onClick={() => {
                  const x = buildRemovePayload(w);
                  if (x && !busy) removeM.mutate(x);
                }}>Remove from album</IfButton>
              )}
            </>
          )}
        </div>
      )}
      {w.note && <p role="status" className="mb-3 text-[14px] text-fg-dim">{w.note}</p>}
      {media.isError && shown.length === 0 ? (
        <EmptyState kind="error" size="sm" text="Could not load the vault." onRetry={() => void media.refetch()} />
      ) : media.isPending ? (
        <div className={GRID}>{Array.from({ length: 12 }, (_, i) => <Skeleton key={i} className="aspect-square rounded-md" />)}</div>
      ) : shown.length === 0 ? (
        <EmptyState size="sm" text="No media in this album." />
      ) : (
        <>
          <ul aria-label="Vault media" className={GRID}>
            {shown.map((m, i) => {
              const name = `${m.type === "video" ? "Video" : "Photo"} ${i + 1}`;
              const src = vaultTileThumb(m, accountId);
              const picked = w.picked.some((p) => sameUserId(p, m.id));
              return (
                <li key={String(m.id)} className={cn("relative overflow-hidden rounded-md bg-bg-elev-1", picked && "ring-2 ring-accent")}>
                  <div className="aspect-square bg-bg-elev-2">
                    {src ? <img src={src} alt={name} loading="lazy" className={cn("size-full object-cover", blurCls)} /> : <span role="img" aria-label={name} className="block size-full" />}
                  </div>
                  {canWrite && w.selecting && (
                    <input type="checkbox" aria-label={`Select ${name}`} checked={picked} onChange={() => wd({ type: "toggle", id: m.id })}
                      className="absolute right-1.5 top-1.5 size-5 accent-accent" />
                  )}
                </li>
              );
            })}
          </ul>
          {media.isFetchNextPageError && <p role="alert" className="mt-3 text-[13px] text-err">Could not load more media.</p>}
          {media.hasNextPage && (
            <IfButton className="mt-3" disabled={media.isFetchingNextPage} onClick={() => void media.fetchNextPage()}>
              {media.isFetchingNextPage ? "Loading…" : "Load more"}
            </IfButton>
          )}
        </>
      )}
      {canWrite && (w.dialog?.kind === "create" || w.dialog?.kind === "rename") && (
        <VaultNameModal noun="album" w={w} folders={albums} dispatch={wd} busy={nameM.isPending} onSubmit={(x) => nameM.mutate(x)} />
      )}
      {canWrite && w.dialog?.kind === "add" && (
        <MoveModal w={w} albums={albums} from={current} dispatch={wd} busy={moveM.isPending} onSubmit={(x) => moveM.mutate(x)} />
      )}
    </IfBody>
  );
}

function MoveModal({ w, albums, from, dispatch, busy, onSubmit }: {
  w: VaultWrites;
  albums: readonly VaultList[];
  from: VaultList | null;
  dispatch: (a: VaultWritesAction) => void;
  busy: boolean;
  onSubmit: (x: MediaMove) => void;
}) {
  const close = () => dispatch({ type: "close" });
  const targets = albums.filter((a) => writable(a) && !sameUserId(a.id, w.folder));
  const verb = writable(from) ? "Move" : "Add";
  const n = w.picked.length;
  return (
    <IfModal title={`${verb} to album`} width={420} onClose={close}
      footer={
        <>
          <IfButton onClick={close}>Cancel</IfButton>
          <IfButton variant="primary" disabled={!canSubmitAdd(w) || busy} onClick={() => {
            const x = buildMove(w, from);
            if (x && !busy) onSubmit(x);
          }}>
            {busy ? "Saving…" : `${verb} ${n}`}
          </IfButton>
        </>
      }>
      {targets.length === 0 ? (
        <p className="text-[14px] text-fg-dim">No other albums of your own yet. Create one first.</p>
      ) : (
        <ul role="radiogroup" aria-label="Album" className="flex flex-col gap-1">
          {targets.map((a) => (
            <li key={String(a.id)}>
              <label className="flex min-w-0 items-center gap-3 rounded-md px-2 py-2 hover:bg-bg-elev-1">
                <input type="radio" name="fansly-vault-album" className="size-4 shrink-0" checked={sameUserId(w.target, a.id)}
                  onChange={() => dispatch({ type: "target", id: a.id })} />
                <span className="min-w-0 flex-1 truncate text-[14px] text-fg">{a.name}</span>
              </label>
            </li>
          ))}
        </ul>
      )}
      {w.error && <p role="alert" className="mt-2 text-[13px] text-err">{w.error}</p>}
    </IfModal>
  );
}
