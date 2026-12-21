"use client";

import { useMutation, useQueryClient, type QueryKey } from "@tanstack/react-query";

import { invalidateVaultGrid } from "@/hooks/useVaultCacheRead";
import { addToOfFolder, createOfFolder, deleteOfFolder, removeFromOfFolder, renameOfFolder } from "@/hooks/useVaultCache";
import { sameUserId, type FanId } from "@/lib/fanId";
import { relay } from "@/lib/relay";
import type { VaultMediaResp } from "@/lib/relayTypes";

import { writeError } from "./listWritesForm";
import {
  folderError, moveOutcome, type FolderNameWrite, type MediaMove, type MediaWrite, type MoveDone, type VaultWritesAction,
} from "./vaultWritesForm";

const CHECK_PAGES = 50;

export async function albumHas(accountId: string, listId: FanId, ids: readonly FanId[]): Promise<FanId[]> {
  const found = new Set<FanId>();
  let offset = 0;
  for (let page = 0; page < CHECK_PAGES && found.size < ids.length; page++) {
    const r = await relay.get<VaultMediaResp>(
      `/api/of/v2/vault/media?limit=100&offset=${offset}&list_id=${encodeURIComponent(String(listId))}`, { accountId },
    );
    const rows = r.list ?? [];
    for (const m of rows) for (const id of ids) if (sameUserId(id, m.id)) found.add(id);
    if (!r.hasMore || rows.length === 0) break;
    offset += rows.length;
  }
  return ids.filter((id) => found.has(id));
}

export function useVaultFolderWrites(
  accountId: string, dispatch: (a: VaultWritesAction) => void, nameOf: (id: FanId | null) => string,
  extraKeys: readonly QueryKey[] = [],
) {
  const qc = useQueryClient();
  const written = () => {
    void invalidateVaultGrid(qc, accountId);
    for (const queryKey of extraKeys) void qc.invalidateQueries({ queryKey });
  };
  const nameM = useMutation({
    mutationFn: (x: FolderNameWrite) => (x.kind === "create" ? createOfFolder(accountId, x.name) : renameOfFolder(accountId, x.id, x.name)),
    onSuccess: (_d, x) => {
      dispatch({ type: "done", note: x.kind === "create" ? `Created "${x.name}"` : `Renamed to "${x.name}"` });
      written();
    },
    onError: (e) => dispatch({ type: "failed", error: writeError(e) }),
  });
  const delM = useMutation({
    mutationFn: (l: { id: FanId; name: string }) => deleteOfFolder(accountId, l.id),
    onSuccess: (_d, l) => {
      dispatch({ type: "deleted", id: l.id, note: `Deleted "${l.name}". Its media are still in the vault.` });
      written();
    },
    onError: (e) => dispatch({ type: "done", note: folderError(e) }),
  });
  const moveM = useMutation({
    mutationFn: async (x: MediaMove): Promise<MoveDone> => {
      const out = (await addToOfFolder(accountId, x.add.listId, x.add.mediaIds)) as { added?: number } | null;
      if (!x.remove) return { kind: "added", added: out?.added };
      let landed: FanId[];
      try {
        landed = await albumHas(accountId, x.add.listId, x.remove.mediaIds);
      } catch (e) {
        return { kind: "checkFailed", error: folderError(e) };
      }
      if (landed.length === 0) return { kind: "checked", landed };
      try {
        await removeFromOfFolder(accountId, x.remove.listId, landed);
      } catch (e) {
        return { kind: "checked", landed, removeError: folderError(e) };
      }
      return { kind: "checked", landed };
    },
    onSuccess: (done, x) => dispatch(moveOutcome(x, done, nameOf(x.add.listId), x.remove ? nameOf(x.remove.listId) : "")),
    onError: (e) => dispatch({ type: "failed", error: folderError(e) }),
    onSettled: written,
  });
  const removeM = useMutation({
    mutationFn: (x: MediaWrite) => removeFromOfFolder(accountId, x.listId, x.mediaIds),
    onSuccess: (_d, x) => {
      dispatch({ type: "moved", note: `Removed ${x.mediaIds.length} from "${nameOf(x.listId)}"` });
      written();
    },
    onError: (e) => dispatch({ type: "note", note: folderError(e) }),
  });
  const busy = nameM.isPending || delM.isPending || moveM.isPending || removeM.isPending;
  return { written, nameM, delM, moveM, removeM, busy };
}
