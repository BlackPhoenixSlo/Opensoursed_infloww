"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useReducer, useRef, useState, type ChangeEvent } from "react";

import { ifConfirm } from "@/components/ui/ifConfirm";
import { IfButton, IfInput, IfModal, IfTabs } from "@/components/ui/infloww";
import { Skeleton } from "@/components/ui/Skeleton";
import { uploadToVault } from "@/hooks/useComposerUploads";
import { useIsDesktop } from "@/hooks/useIsDesktop";
import { addToOfFolder, createOfFolder, deleteOfFolder, removeFromOfFolder, renameOfFolder } from "@/hooks/useVaultCache";
import { sameUserId, type FanId } from "@/lib/fanId";
import { fanvueQuery, useFanvueReads, type FanvueVaultList } from "@/lib/fanvueReads";
import { fmtDuration } from "@/lib/format";
import { vaultTileThumb } from "@/lib/mediaUrl";
import type { VaultMedia } from "@/lib/relayTypes";
import { useManagerControl } from "@/lib/useManagerControl";
import { cn } from "@/lib/utils";

import { ControlButton } from "./ControlButton";
import { useFanvueCreator } from "./fanvueCreator";
import { TileAi, useVaultAiReadings, VaultAiDetails, VaultAiFolders, VaultAiReadingError, type VaultAiReadings } from "./FanvueVaultAi";
import { writeError } from "./listWritesForm";
import { ReadFrame } from "./ReadFrame";
import { INITIAL_VAULT_AI_VIEW, vaultAiViewReducer } from "./vaultAiView";
import {
  addedNote, buildAddPayload, buildNameWrite, buildRemovePayload, canRemove, canSubmitAdd, canSubmitName, folderError, FOLDER_NAME_MAX,
  uploadedIds, uploading, uploadNote, VAULT_WRITES, vaultWrites, type FolderNameWrite, type MediaWrite, type VaultWrites,
  type VaultWritesAction,
} from "./vaultWritesForm";

const ALL = "all";
const VAULT_ACCEPT = "image/*,video/*,audio/*";

const TYPE_LABEL = new Map([["photo", "Photo"], ["video", "Video"], ["gif", "GIF"], ["audio", "Audio"]]);
export const typeLabel = (type: string) => TYPE_LABEL.get(type) ?? (type ? type[0].toUpperCase() + type.slice(1) : "Media");

const day = (iso?: string) =>
  iso ? new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }) : "";

let uploadSeq = 0;

function useVaultWritten(accountId: string) {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: ["fanvue-manager", accountId, "vaultLists"] });
    void qc.invalidateQueries({ queryKey: ["fanvue-manager", accountId, "vaultMedia"] });
  };
}

export function FanvueVault() {
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const [w, wd] = useReducer(vaultWrites, VAULT_WRITES);
  const { folder } = w;
  const lists = useQuery(fanvueQuery(reads, accountId, "vaultLists"));
  const media = useQuery(fanvueQuery(reads, accountId, "vaultMedia", folder === null ? undefined : { list_id: folder }));
  const grid = useManagerControl("/vault#grid");
  const ai = useVaultAiReadings(accountId, folder, media.data?.list);
  const [view, dispatch] = useReducer(vaultAiViewReducer, INITIAL_VAULT_AI_VIEW);
  const [aiFolders, setAiFolders] = useState(false);
  const folders = lists.data?.list ?? [];
  const current = folder === null ? null : folders.find((l) => sameUserId(l.id, folder)) ?? null;
  const nameOf = (id: FanId | null) => folders.find((l) => sameUserId(l.id, id))?.name ?? "the folder";
  const written = useVaultWritten(accountId);
  const fileInput = useRef<HTMLInputElement>(null);

  const nameM = useMutation({
    mutationFn: (x: FolderNameWrite) => (x.kind === "create" ? createOfFolder(accountId, x.name) : renameOfFolder(accountId, x.id, x.name)),
    onSuccess: (_d, x) => {
      wd({ type: "done", note: x.kind === "create" ? `Created "${x.name}"` : `Renamed to "${x.name}"` });
      written();
    },
    onError: (e) => wd({ type: "failed", error: writeError(e) }),
  });
  const delM = useMutation({
    mutationFn: (l: FanvueVaultList) => deleteOfFolder(accountId, l.id),
    onSuccess: (_d, l) => {
      wd({ type: "deleted", id: l.id, note: `Deleted "${l.name}". Its media are still in the vault.` });
      written();
    },
    onError: (e) => wd({ type: "done", note: folderError(e) }),
  });
  const addM = useMutation({
    mutationFn: (x: MediaWrite) => addToOfFolder(accountId, x.listId, x.mediaIds) as Promise<{ added?: number } | null>,
    onSuccess: (out, x) => {
      wd({ type: "moved", note: addedNote(out?.added, x.mediaIds.length, nameOf(x.listId)) });
      written();
    },
    onError: (e) => wd({ type: "failed", error: folderError(e) }),
  });
  const removeM = useMutation({
    mutationFn: (x: MediaWrite) => removeFromOfFolder(accountId, x.listId, x.mediaIds),
    onSuccess: (_d, x) => {
      wd({ type: "moved", note: `Removed ${x.mediaIds.length} from "${nameOf(x.listId)}"` });
      written();
    },
    onError: (e) => wd({ type: "note", note: folderError(e) }),
  });
  const busy = nameM.isPending || delM.isPending || addM.isPending || removeM.isPending;

  const onDelete = async () => {
    if (!current || busy) return;
    const ok = await ifConfirm(`Delete the folder "${current.name}"? Its media stay in the vault.`, { danger: true, confirmLabel: "Delete" });
    if (ok) delM.mutate(current);
  };

  const onFiles = async (files: File[]) => {
    if (files.length === 0) return;
    const into = folder;
    const intoName = into === null ? null : nameOf(into);
    const rows = files.map((f) => ({ key: `vault-upload-${++uploadSeq}`, name: f.name }));
    wd({ type: "uploadStart", rows });
    const got = await Promise.all(files.map((f, i) => uploadToVault(accountId, f, null).then(
      (m) => {
        wd({ type: "uploadDone", key: rows[i].key });
        return m;
      },
      (e: unknown) => {
        wd({ type: "uploadFailed", key: rows[i].key, error: writeError(e) });
        return null;
      },
    )));
    const ok = got.filter((m): m is VaultMedia[] => m !== null);
    const ids = uploadedIds(ok);
    let add: { added?: number } | { error: string } | null = null;
    if (into !== null && ids.length > 0) {
      try {
        add = ((await addToOfFolder(accountId, into, ids)) as { added?: number } | null) ?? {};
      } catch (e) {
        add = { error: folderError(e) };
      }
    }
    wd({ type: "note", note: uploadNote(ok.length, got.length - ok.length, intoName, add) });
    if (ok.length > 0) written();
  };

  const pickFiles = (e: ChangeEvent<HTMLInputElement>) => {
    const files = [...(e.currentTarget.files ?? [])];
    e.currentTarget.value = "";
    void onFiles(files);
  };

  return (
    <div className="flex flex-col">
      <ReadFrame query={lists} failed="Couldn't load the folders." skeleton={<FoldersSkeleton />}>
        {(d) => <Folders lists={d.list} value={folder} onChange={(id) => wd({ type: "folder", id })} />}
      </ReadFrame>
      <div className="p-4 lg:p-6">
        <div className="mb-3 flex flex-wrap justify-end gap-2">
          <ControlButton id="/vault#folder-create" disabled={busy} onClick={() => wd({ type: "create" })}>New folder</ControlButton>
          <ControlButton id="/vault#folder-rename" disabled={!current || busy}
            onClick={() => current && wd({ type: "rename", id: current.id, was: current.name })}>Rename folder</ControlButton>
          <ControlButton id="/vault#folder-delete" disabled={!current || busy} onClick={() => void onDelete()}>Delete folder</ControlButton>
          <ControlButton id="/vault#ai-folders" aria-expanded={aiFolders} aria-controls={AI_FOLDERS_ID}
            onClick={() => setAiFolders((on) => !on)}>AI folders</ControlButton>
          <ControlButton id="/vault#hide">Remove from vault</ControlButton>
          <ControlButton id="/vault#delete">Delete</ControlButton>
          <ControlButton id="/vault#upload" variant="primary" disabled={uploading(w)} onClick={() => fileInput.current?.click()}>
            {uploading(w) ? "Uploading…" : "Upload"}
          </ControlButton>
          <input ref={fileInput} type="file" hidden multiple accept={VAULT_ACCEPT} aria-label="Files to upload"
            data-oi-control="/vault#upload" onChange={pickFiles} />
        </div>
        <Uploads w={w} />
        {w.note && <p role="status" className="mb-3 text-[14px] text-fg-dim">{w.note}</p>}
        {aiFolders && <VaultAiFolders id={AI_FOLDERS_ID} accountId={accountId} />}
        <VaultAiReadingError ai={ai} />
        {grid && (
          <ReadFrame query={media} isEmpty={(d) => d.list.length === 0} empty="No media in this folder."
            failed="Couldn't load the vault." skeleton={<GridSkeleton />}>
            {(d) => (
              <>
                <Selection w={w} dispatch={wd} busy={busy}
                  onRemove={() => {
                    const x = buildRemovePayload(w);
                    if (x && !busy) removeM.mutate(x);
                  }} />
                <ul aria-label="Vault media" className={GRID} {...grid.props}>
                  {d.list.map((m) => (
                    <Tile key={m.id} m={m} accountId={accountId} ai={ai} onOpen={() => dispatch({ type: "open", id: m.id })}
                      selecting={w.selecting} picked={w.picked.includes(m.id)} onToggle={() => wd({ type: "toggle", id: m.id })} />
                  ))}
                </ul>
                <VaultAiDetails accountId={accountId} media={d.list} ai={ai} view={view} dispatch={dispatch} />
              </>
            )}
          </ReadFrame>
        )}
      </div>
      {(w.dialog?.kind === "create" || w.dialog?.kind === "rename") && (
        <NameModal w={w} folders={folders} dispatch={wd} busy={nameM.isPending} onSubmit={(x) => nameM.mutate(x)} />
      )}
      {w.dialog?.kind === "add" && (
        <AddModal w={w} folders={folders} dispatch={wd} busy={addM.isPending} onSubmit={(x) => addM.mutate(x)} />
      )}
    </div>
  );
}

const SELECTION_ID = "fanvue-vault-selection";

function Uploads({ w }: { w: VaultWrites }) {
  if (w.uploads.length === 0) return null;
  return (
    <ul role="status" aria-label="Uploads" className="mb-3 flex flex-col gap-1 text-[14px]">
      {w.uploads.map((u) => (
        <li key={u.key} className="flex min-w-0 flex-wrap gap-x-2">
          <span className="min-w-0 truncate text-fg">{u.name}</span>
          <span className={u.status === "failed" ? "text-err" : "text-fg-dim"}>
            {u.status === "uploading" ? "Uploading…" : u.status === "done" ? "Uploaded" : `Failed: ${u.error}`}
          </span>
        </li>
      ))}
    </ul>
  );
}

function Selection({ w, dispatch, busy, onRemove }: {
  w: VaultWrites;
  dispatch: (a: VaultWritesAction) => void;
  busy: boolean;
  onRemove: () => void;
}) {
  const n = w.picked.length;
  return (
    <div className="mb-3 flex flex-wrap items-center gap-2">
      <ControlButton id="/vault#select" aria-expanded={w.selecting} aria-controls={SELECTION_ID}
        onClick={() => dispatch({ type: "selecting", on: !w.selecting })}>
        {w.selecting ? "Cancel" : "Select"}
      </ControlButton>
      {w.selecting && (
        <div id={SELECTION_ID} role="group" aria-label="Selection" className="flex flex-wrap items-center gap-2">
          <span className="text-[14px] text-fg-dim">{n} selected</span>
          <ControlButton id="/vault#media-add" disabled={n === 0 || busy} onClick={() => dispatch({ type: "addTo" })}>Add to folder</ControlButton>
          <ControlButton id="/vault#media-remove" disabled={!canRemove(w) || busy} onClick={onRemove}>Remove from folder</ControlButton>
        </div>
      )}
    </div>
  );
}

function NameModal({ w, folders, dispatch, busy, onSubmit }: {
  w: VaultWrites;
  folders: readonly FanvueVaultList[];
  dispatch: (a: VaultWritesAction) => void;
  busy: boolean;
  onSubmit: (x: FolderNameWrite) => void;
}) {
  const create = w.dialog?.kind === "create";
  const submit = () => {
    const x = buildNameWrite(w, folders);
    if (x && !busy) onSubmit(x);
  };
  const close = () => dispatch({ type: "close" });
  return (
    <IfModal title={create ? "New folder" : "Rename folder"} width={420} onClose={close}
      footer={
        <>
          <IfButton onClick={close}>Cancel</IfButton>
          <IfButton variant="primary" disabled={!canSubmitName(w, folders) || busy} onClick={submit}>
            {busy ? "Saving…" : create ? "Create" : "Rename"}
          </IfButton>
        </>
      }>
      <IfInput autoFocus aria-label="Folder name" placeholder="Folder name" value={w.name} maxLength={FOLDER_NAME_MAX} className="w-full"
        onChange={(e) => dispatch({ type: "edit", name: e.target.value })}
        onKeyDown={(e) => { if (e.key === "Enter") submit(); }} />
      {w.error && <p role="alert" className="mt-2 text-[13px] text-err">{w.error}</p>}
    </IfModal>
  );
}

function AddModal({ w, folders, dispatch, busy, onSubmit }: {
  w: VaultWrites;
  folders: readonly FanvueVaultList[];
  dispatch: (a: VaultWritesAction) => void;
  busy: boolean;
  onSubmit: (x: MediaWrite) => void;
}) {
  const close = () => dispatch({ type: "close" });
  const others = folders.filter((f) => !sameUserId(f.id, w.folder));
  const n = w.picked.length;
  return (
    <IfModal title="Add to folder" width={420} onClose={close}
      footer={
        <>
          <IfButton onClick={close}>Cancel</IfButton>
          <IfButton variant="primary" disabled={!canSubmitAdd(w) || busy} onClick={() => {
            const x = buildAddPayload(w);
            if (x && !busy) onSubmit(x);
          }}>
            {busy ? "Adding…" : `Add ${n}`}
          </IfButton>
        </>
      }>
      {others.length === 0 ? (
        <p className="text-[14px] text-fg-dim">No other folders yet. Create one first.</p>
      ) : (
        <ul role="radiogroup" aria-label="Folder" className="flex flex-col gap-1">
          {others.map((f) => (
            <li key={f.id}>
              <label className="flex min-w-0 items-center gap-3 rounded-md px-2 py-2 hover:bg-bg-elev-1">
                <input type="radio" name="vault-add-folder" className="size-4 shrink-0" checked={sameUserId(w.target, f.id)}
                  onChange={() => dispatch({ type: "target", id: f.id })} />
                <span className="min-w-0 flex-1 truncate text-[14px] text-fg">{f.name}</span>
              </label>
            </li>
          ))}
        </ul>
      )}
      {w.error && <p role="alert" className="mt-2 text-[13px] text-err">{w.error}</p>}
    </IfModal>
  );
}

const AI_FOLDERS_ID = "fanvue-vault-ai-folders";
const GRID = "grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-6";

function Folders({ lists, value, onChange }: { lists: FanvueVaultList[]; value: FanId | null; onChange: (f: FanId | null) => void }) {
  const desktop = useIsDesktop();
  const c = useManagerControl("/vault#folders");
  if (!c) return null;
  const options = [{ value: ALL, label: "All media" }, ...lists.map((l) => ({ value: String(l.id), label: l.name }))];
  const current = value === null ? ALL : String(value);
  const pick = (v: string) => {
    if (c.greyed) return;
    onChange(v === ALL ? null : lists.find((l) => String(l.id) === v)?.id ?? null);
  };
  return (
    <div className="relative" {...c.props}>
      {desktop ? (
        <IfTabs aria-label="Folders" tabs={options} value={current} onChange={pick} />
      ) : (
        <ul aria-label="Folders" className="flex flex-wrap gap-2 border-b border-border px-4 py-3">
          {options.map((o) => (
            <li key={o.value}>
              <button type="button" aria-pressed={o.value === current} onClick={() => pick(o.value)} {...c.props}
                className={cn("rounded-full border px-3 py-1 text-[14px]",
                  o.value === current ? "border-accent text-accent" : "border-border text-fg hover:text-accent")}>
                {o.label}
              </button>
            </li>
          ))}
        </ul>
      )}
      {c.note}
    </div>
  );
}

function Tile({ m, accountId, ai, onOpen, selecting, picked, onToggle }: {
  m: VaultMedia; accountId: string; ai: VaultAiReadings; onOpen: () => void; selecting: boolean; picked: boolean; onToggle: () => void;
}) {
  const src = vaultTileThumb(m, accountId);
  const label = typeLabel(m.type);
  const when = day(m.createdAt);
  const length = fmtDuration(m.duration);
  const reading = ai.byId.get(m.id);
  const details = useManagerControl("/vault#ai-details");
  const select = useManagerControl("/vault#select");
  const name = when ? `${label}, ${when}` : label;
  const thumb = (
    <div className="relative aspect-square bg-bg-elev-2">
      {src ? (
        <img src={src} alt={name} loading="lazy" className="size-full object-cover" />
      ) : (
        <span className="grid size-full place-items-center text-[12px] text-fg-dim">{label}</span>
      )}
      <span className="absolute left-1.5 top-1.5 rounded bg-bg-elev-1/90 px-1.5 text-[12px] text-fg">{label}</span>
      {length && <span aria-label={`Length ${length}`} className="absolute bottom-1.5 right-1.5 rounded bg-bg-elev-1/90 px-1.5 text-[12px] tabular-nums text-fg">{length}</span>}
    </div>
  );
  return (
    <li className={cn("relative overflow-hidden rounded-md bg-bg-elev-1", picked && "ring-2 ring-accent")}>
      {reading && details ? (
        <button type="button" aria-haspopup="dialog" aria-label={`AI details: ${name}`} onClick={onOpen}
          className="block w-full text-left" {...details.props}>
          {thumb}
        </button>
      ) : thumb}
      {selecting && select && (
        <input type="checkbox" aria-label={`Select ${name}`} checked={picked} onChange={onToggle}
          className="absolute right-1.5 top-1.5 size-5 accent-accent" {...select.props} />
      )}
      <time dateTime={m.createdAt} className="block truncate px-2 py-1 text-[12px] text-fg-dim">{when}</time>
      {reading && <TileAi ai={reading} />}
    </li>
  );
}

function FoldersSkeleton() {
  return (
    <div className="flex h-12 items-center gap-6 border-b border-border px-4 lg:px-6">
      <Skeleton className="h-3 w-16" />
      <Skeleton className="h-3 w-20" />
      <Skeleton className="h-3 w-14" />
    </div>
  );
}

function GridSkeleton() {
  return (
    <div className={GRID}>
      {Array.from({ length: 12 }, (_, i) => <Skeleton key={i} className="aspect-square rounded-md" />)}
    </div>
  );
}
