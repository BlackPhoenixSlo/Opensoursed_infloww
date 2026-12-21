"use client";

import { type DragEvent as ReactDragEvent, type ReactNode, useEffect, useReducer, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useIsRestoring, useQueryClient } from "@tanstack/react-query";
import {
  AudioLines, Ellipsis, Image as ImageIcon, ImagePlay, ListFilter, Search, Video, X,
} from "lucide-react";

import { MENU_ITEM, MENU_PANEL, Menu, menuKeys, useOutsideClose } from "@/components/ui/Menu";
import { IfButton, IfModal, IfNativeSelect } from "@/components/ui/infloww";
import { useAnchoredPanel } from "@/hooks/useAnchoredPanel";
import { POPUP_Z, useHydrated, usePortalOwner } from "@/hooks/usePopupDismiss";
import { useVaultAccountId } from "@/components/vault/VaultAccount";
import { downloadLabel, type DlGate } from "@/components/vault/vaultDownloadReducer";
import {
  buildPayload, canSave, folderPriceReducer, formatPrice, initForm,
} from "@/components/vault/folderPriceForm";
import { applyCustomOrder, customizeReducer } from "@/components/vault/vaultFolderOrder";
import {
  FOLDER_ORDERS, FOLDER_SORTS, loadFolderSort, type FolderSortState,
} from "@/components/vault/vaultFolderSort";
import { createOfFolder, deleteOfFolder, renameOfFolder, sortOfFolders } from "@/hooks/useVaultCache";
import { setFolderPrice, useFolderPrices } from "@/hooks/useFolderPrices";
import { vaultListsKey } from "@/hooks/useVaultMedia";
import { useVaultSettings } from "@/hooks/useVaultSettings";
import { invalidateVaultQueries } from "@/lib/vaultInvalidation";
import { type FanId } from "@/lib/fanId";
import { type VaultList, type VaultListsResp, type VaultTypeCounts } from "@/lib/relay";
import { cn } from "@/lib/utils";
import { useAccountPlatform } from "@/hooks/useCan";
import { copyPlatformName } from "@/lib/platform";

export const RAIL_CLASS =
  "w-full md:w-56 shrink-0 max-h-44 md:max-h-none border-b md:border-b-0 md:border-r border-border bg-bg-elev-1/40 overflow-y-auto";
const STANDARD_PICKED = "__standard";

export function railRowClass(selected: boolean): string {
  return cn(
    "shrink-0 block w-full text-left px-3 py-2 border-b border-border/60 transition-colors",
    selected ? "bg-accent/10 text-fg" : "text-fg-dim hover:bg-bg-elev-1",
  );
}
const HEAD_ICON =
  "w-6 h-6 grid place-items-center rounded-md text-fg-dim hover:text-fg hover:bg-bg-elev-1 text-base leading-none";

export const sortTitle = (platform: string) =>
  `Sort — the name shown is saved in this browser, per Creator (${platform}${platform.endsWith("s") ? "'" : "'s"} own sort is not read back)`;

export function FolderCounts({ f }: { f: VaultTypeCounts }) {
  const parts: [string, ReactNode, number][] = [
    ["photo", <ImageIcon key="i" size={20} aria-hidden />, f.photosCount ?? 0],
    ["video", <Video key="i" size={20} aria-hidden />, f.videosCount ?? 0],
    ["audio", <AudioLines key="i" size={16} aria-hidden />, f.audiosCount ?? 0],
    ["gif", <ImagePlay key="i" size={20} aria-hidden />, f.gifsCount ?? 0],
  ];
  const shown = parts.filter(([, , n]) => n > 0);
  return (
    <div className="flex items-center gap-0.5 text-xs text-muted">
      {shown.length === 0
        ? untypedText(f)
        : shown.map(([kind, icon, n], i) => (
            <span key={kind} className="flex items-center gap-0.5">
              {i > 0 && <span aria-hidden>·</span>}
              <span className="flex items-center" title={kind}>
                {icon}
                {n}
              </span>
            </span>
          ))}
    </div>
  );
}

function countsText(f: VaultTypeCounts, empty = "empty"): string {
  const parts = ([
    [f.photosCount, "photo"], [f.videosCount, "video"], [f.audiosCount, "audio"], [f.gifsCount, "GIF"],
  ] as const).filter(([n]) => (n ?? 0) > 0).map(([n, w]) => `${n} ${w}${n === 1 || w === "audio" ? "" : "s"}`);
  return parts.length ? parts.join(" · ") : f.mediaCount ? untypedText(f) : empty;
}

function untypedText(f: VaultTypeCounts): string {
  const n = f.mediaCount ?? 0;
  return n > 0 ? `${n} item${n === 1 ? "" : "s"}` : "empty";
}

function RailModal({ title, children, confirm, onCancel }: {
  title: string;
  children: ReactNode;
  confirm: ReactNode;
  onCancel: () => void;
}) {
  return (
    <IfModal
      title={title}
      width={480}
      onClose={onCancel}
      footer={
        <>
          <IfButton onClick={onCancel}>Cancel</IfButton>
          {confirm}
        </>
      }
    >
      <div className="space-y-3">{children}</div>
    </IfModal>
  );
}

function FolderNameModal({ folder, onSave, onCancel }: {
  folder: VaultList | null;
  onSave: (name: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [name, setName] = useState(folder?.name ?? "");
  const [saving, setSaving] = useState(false);
  const trimmed = name.trim();
  const canSave = !!trimmed && trimmed !== folder?.name && !saving;
  return (
    <RailModal
      title={folder ? "Rename category" : "New category"}
      onCancel={onCancel}
      confirm={
        <IfButton
          variant="primary"
          disabled={!canSave}
          onClick={async () => {
            setSaving(true);
            await onSave(trimmed);
          }}
        >
          Save
        </IfButton>
      }
    >
      <label className="block space-y-2">
        <span className="block text-sm font-medium">Category</span>
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Enter category name"
          maxLength={64}
          autoFocus
          className="w-full h-8 px-[11px] rounded-md text-base md:text-sm bg-bg border border-border hover:border-accent focus:border-accent outline-none"
        />
      </label>
    </RailModal>
  );
}

// Ours: an agency's folder price lives in our DB only, never written to OnlyFans.
export function FolderPriceModal({ name, priceRef: ref, current, onSave, onCancel }: {
  name: string;
  priceRef: string;
  current: number | null;
  onSave: (body: ReturnType<typeof buildPayload>) => Promise<void>;
  onCancel: () => void;
}) {
  const accountId = useVaultAccountId();
  const priceFinal = !!useVaultSettings(accountId).data?.folder_price_final;
  const [form, dispatch] = useReducer(folderPriceReducer, current, initForm);
  async function write(body: ReturnType<typeof buildPayload>) {
    dispatch({ type: "saving" });
    try {
      await onSave(body);
    } catch {
      dispatch({ type: "failed", error: "Couldn't save the price. Try again." });
    }
  }
  return (
    <RailModal
      title="Set price"
      onCancel={onCancel}
      confirm={
        <>
          {current != null && (
            <IfButton disabled={form.busy} onClick={() => write(buildPayload(accountId, ref, null))}>Clear</IfButton>
          )}
          <IfButton
            variant="primary"
            disabled={!canSave(form, current)}
            onClick={() => write(buildPayload(accountId, ref, form))}
          >
            Save
          </IfButton>
        </>
      }
    >
      {priceFinal ? (
        <>
          <p className="text-sm text-fg-dim">
            Paid sends from <span className="font-medium text-fg">{name}</span> use this saved price. AI pricing and haggling cannot change it.
          </p>
          <p className="text-xs text-fg-dim">If an item matches several priced folders, the highest price applies. Video bundles add their clip prices, up to $200.</p>
        </>
      ) : (
        <p className="text-sm text-fg-dim">
          Full AI Chat sells the items in <span className="font-medium text-fg">{name}</span> at this price.
        </p>
      )}
      <label className="block space-y-2">
        <span className="block text-sm font-medium">Price (USD, $10 to $200)</span>
        <input
          value={form.text}
          onChange={(e) => dispatch({ type: "edit", text: e.target.value })}
          placeholder="25"
          inputMode="decimal"
          maxLength={8}
          autoFocus
          className="w-full h-8 px-[11px] rounded-md text-base md:text-sm bg-bg border border-border hover:border-accent focus:border-accent outline-none"
        />
      </label>
      {form.error && <p className="text-sm text-err">{form.error}</p>}
    </RailModal>
  );
}

function PriceChip({ cents }: { cents: number }) {
  return (
    <span
      title="Full AI Chat sells this folder at this price"
      className="shrink-0 rounded-full bg-accent/10 px-1.5 text-[11px] font-medium leading-[18px] text-accent"
    >
      {formatPrice(cents)}
    </span>
  );
}

function FolderDeleteModal({ onDelete, onCancel }: {
  onDelete: () => Promise<void>;
  onCancel: () => void;
}) {
  const [busy, setBusy] = useState(false);
  return (
    <RailModal
      title="Delete category"
      onCancel={onCancel}
      confirm={
        <IfButton
          variant="primary"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            await onDelete();
          }}
          className="bg-err hover:bg-err/90"
        >
          Delete
        </IfButton>
      }
    >
      <p className="text-sm">
        This will permanently remove the category from the vault. Media inside stays in the vault. This action cannot be undone.
      </p>
    </RailModal>
  );
}

export default function VaultFolderRail({
  folders, allCounts = null, loadedCount, loading, error, onRetry, selectedId, onSelect, onChanged, onDownloadFolder,
  downloadFolderGate,
  standardRows, standardSelected = false,
  selectedSent = null,
  cachedCount = 0,
}: {
  folders: VaultList[];
  allCounts?: VaultTypeCounts | null;
  loadedCount?: number;
  loading: boolean;
  error: boolean;
  onRetry: () => void;
  selectedId: FanId | null;
  onSelect: (id: FanId | null) => void;
  onChanged: () => void;
  onDownloadFolder: (f: VaultList) => void;
  downloadFolderGate: DlGate;
  standardRows?: ReactNode;
  standardSelected?: boolean;
  selectedSent?: number | null;
  cachedCount?: number;
}) {
  const accountId = useVaultAccountId();
  const amounts = allCounts ? countsText(allCounts, "0 items") : loadedCount != null ? `${loadedCount} loaded` : "";
  const allLabel = [cachedCount > 0 ? `${cachedCount} cached` : "", amounts].filter(Boolean).join(" · ");
  const platform = copyPlatformName(useAccountPlatform(accountId));
  const qc = useQueryClient();
  const [customize, dispatchCustomize] = useReducer(customizeReducer, null);
  const customizeOrder = customize !== null;
  const [folderSort, setFolderSort] = useState<FolderSortState>(() => loadFolderSort(accountId));
  const restoring = useIsRestoring();
  useEffect(() => {
    if (!restoring) void invalidateVaultQueries(qc, { queryKey: vaultListsKey(accountId) }, { cancelRefetch: false });
  }, [qc, accountId, restoring]);
  const sortPanelRef = useRef<HTMLDivElement>(null);
  const { open: sortOpen, setOpen: setSortOpen, ref: sortRef } = useOutsideClose({ extraRefs: [sortPanelRef] });
  const hydrated = useHydrated();
  usePortalOwner(sortPanelRef, sortRef, sortOpen);
  const sortStyle = useAnchoredPanel(sortOpen, setSortOpen, sortRef, sortPanelRef, "left", { width: 160, height: 240 });
  const [phoneManage, setPhoneManage] = useState(false);
  const folderError = (
    <>
      <p>Couldn&apos;t load the folders.</p>
      <button type="button" onClick={onRetry} className="underline text-fg-dim hover:text-fg">Refresh</button>
    </>
  );
  const [railSearching, setRailSearching] = useState(false);
  const [railSearch, setRailSearch] = useState("");
  const [nameModal, setNameModal] = useState<{ folder: VaultList | null } | null>(null);
  const [deleteModal, setDeleteModal] = useState<VaultList | null>(null);
  const [priceModal, setPriceModal] = useState<VaultList | null>(null);
  // `of:<id>` -> cents; undefined while unread or refused (a folder-limited chatter): no chip, no "Set price".
  const prices = useFolderPrices(accountId).data;
  const priceOf = (f: VaultList): number | null => prices?.[`of:${f.id}`] ?? null;
  async function onSaveFolderName(name: string) {
    const f = nameModal?.folder;
    if (f) await renameOfFolder(accountId, f.id, name).catch(() => {});
    else await createOfFolder(accountId, name, []).catch(() => {});
    setNameModal(null);
    onChanged();
  }
  async function onDeleteFolder(f: VaultList) {
    await deleteOfFolder(accountId, f.id).catch(() => {});
    if (selectedId === f.id) onSelect(null);
    setDeleteModal(null);
    onChanged();
  }
  async function onSortFolders(next: FolderSortState) {
    setSortOpen(false);
    try {
      setFolderSort(await sortOfFolders(accountId, next));
    } catch {
    }
    onChanged();
  }
  function startCustomize() {
    setSortOpen(false);
    dispatchCustomize({ type: "start", ids: folders.map((f) => f.id) });
  }
  async function doneCustomize() {
    const order = customize?.order;
    dispatchCustomize({ type: "cancel" });
    if (!order) return;
    try {
      const saved = await sortOfFolders(accountId, { customOrder: order });
      qc.setQueryData<VaultListsResp>(vaultListsKey(accountId), (d) => d && { ...d, list: applyCustomOrder(d.list ?? [], order) });
      setFolderSort(saved);
    } catch {
    }
    onChanged();
  }
  function onDragOverFolder(e: ReactDragEvent, overId: FanId) {
    e.preventDefault();
    dispatchCustomize({ type: "over", id: overId });
  }

  const rowMenuItems = (f: VaultList) => [
    { label: "Rename", onClick: () => setNameModal({ folder: f }) },
    ...(prices ? [{ label: priceOf(f) == null ? "Set price" : "Edit price", onClick: () => setPriceModal(f) }] : []),
    { label: "Delete", onClick: () => setDeleteModal(f) },
    { label: downloadLabel(downloadFolderGate, "folder"),
      onClick: () => onDownloadFolder(f), disabled: !!downloadFolderGate.reason,
      title: downloadFolderGate.reason || undefined },
  ];

  const railQuery = railSearch.trim().toLowerCase();
  const displayFolders =
    customize
      ? (customize.order.map((id) => folders.find((f) => f.id === id)).filter(Boolean) as VaultList[])
      : railQuery
        ? folders.filter((f) => f.name.toLowerCase().includes(railQuery))
        : folders;

  const sortMenu = sortOpen ? (
    <div
      ref={sortPanelRef}
      role="menu"
      style={sortStyle}
      className={cn(MENU_PANEL, "fixed mt-0 w-40 overflow-y-auto", POPUP_Z)}
    >
      {FOLDER_SORTS.map((o) => (
        <button
          key={o.value}
          type="button"
          role="menuitemradio"
          aria-checked={folderSort.sort === o.value}
          onClick={() => onSortFolders({ sort: o.value, order: folderSort.order })}
          className={cn(MENU_ITEM, "hover:bg-bg-elev-1", folderSort.sort === o.value && "text-accent")}
        >
          {o.label}
        </button>
      ))}
      <div className="my-1 border-t border-border" />
      {FOLDER_ORDERS.map((o) => (
        <button
          key={o.value}
          type="button"
          role="menuitemradio"
          aria-checked={folderSort.order === o.value}
          onClick={() => onSortFolders({ sort: folderSort.sort, order: o.value })}
          className={cn(MENU_ITEM, "hover:bg-bg-elev-1", folderSort.order === o.value && "text-accent")}
        >
          {o.label}
        </button>
      ))}
      <div className="my-1 border-t border-border" />
      <button
        type="button"
        role="menuitem"
        onClick={startCustomize}
        disabled={!!railQuery}
        className={cn(MENU_ITEM, "hidden md:block", railQuery ? "text-fg-dim cursor-not-allowed" : "hover:bg-bg-elev-1")}
      >
        Customize order
      </button>
    </div>
  ) : null;

  return (
    <>
      <div className="md:hidden shrink-0 flex items-center gap-2 p-2 border-b border-border">
        <IfNativeSelect
          aria-label="Folder"
          value={standardSelected ? STANDARD_PICKED : selectedId == null ? "" : String(selectedId)}
          onChange={(e) => onSelect(folders.find((f) => String(f.id) === e.target.value)?.id ?? null)}
          className="min-w-0 flex-1 text-base"
        >
          <option value="">All media</option>
          {standardSelected && <option value={STANDARD_PICKED} disabled>Standard folder</option>}
          {folders.map((f) => (
            <option key={f.id} value={String(f.id)}>{f.name}</option>
          ))}
        </IfNativeSelect>
        <button
          type="button"
          aria-expanded={phoneManage}
          onClick={() => setPhoneManage((o) => !o)}
          className={cn("h-8 shrink-0 px-2.5 rounded-md border text-xs", phoneManage ? "border-accent text-accent" : "border-border text-fg-dim")}
        >
          Manage folders
        </button>
      </div>
      {error && !phoneManage && (
        <div className="md:hidden shrink-0 px-3 py-2 border-b border-border text-xs text-err flex items-center gap-2">{folderError}</div>
      )}
      <aside aria-label="Folders" className={cn(RAIL_CLASS, !phoneManage && "hidden md:block")}>
        <button
          type="button"
          onClick={() => onSelect(null)}
          className={cn(railRowClass(selectedId === null && !standardSelected), "py-2.5 border-border")}
        >
          <div className="text-sm font-medium">All media</div>
          {allLabel && <div className="text-[11px] text-fg-dim mt-0.5">{allLabel}</div>}
        </button>
        {standardRows}
        <div className="shrink-0 px-3 py-1.5 flex items-center justify-between gap-1 border-b border-border">
          {railSearching ? (
            <>
              <input
                value={railSearch}
                onChange={(e) => setRailSearch(e.target.value)}
                placeholder="Search"
                aria-label="Search folders"
                maxLength={100}
                autoFocus
                className="min-w-0 flex-1 px-2 py-0.5 rounded-md text-base md:text-xs bg-bg border border-border focus:border-accent outline-none"
              />
              <button
                type="button"
                aria-label="Close search"
                onClick={() => {
                  setRailSearch("");
                  setRailSearching(false);
                }}
                className={HEAD_ICON}
              >
                <X size={14} aria-hidden />
              </button>
            </>
          ) : (
            <>
              <span className="text-[10px] uppercase tracking-wide text-fg-dim">Folders</span>
              <div className="flex items-center gap-1">
                <div ref={sortRef} className="relative flex items-center"
                  onKeyDown={(e) => sortOpen && menuKeys(e, () => setSortOpen(false), sortPanelRef.current)}>
                  <button
                    type="button"
                    title={sortTitle(platform)}
                    aria-haspopup="menu"
                    aria-expanded={sortOpen}
                    onClick={() => setSortOpen((o) => !o)}
                    className="h-6 px-1.5 flex items-center gap-1 rounded-md text-[11px] text-fg-dim hover:text-fg hover:bg-bg-elev-1"
                  >
                    <span>{FOLDER_SORTS.find((o) => o.value === folderSort.sort)?.label}</span>
                    <ListFilter size={12} aria-hidden />
                  </button>
                  {sortMenu && (hydrated ? createPortal(sortMenu, document.body) : sortMenu)}
                </div>
                <button type="button" aria-label="Search" title="Search folders" onClick={() => setRailSearching(true)} className={HEAD_ICON}>
                  <Search size={13} aria-hidden />
                </button>
                <button
                  type="button"
                  onClick={startCustomize}
                  disabled={!!railQuery}
                  title="Customize folder order (drag)"
                  className={cn("hidden md:grid", HEAD_ICON, customizeOrder && "text-accent")}
                >
                  ⇅
                </button>
                <button
                  type="button"
                  aria-label="New category"
                  title="New folder"
                  onClick={() => setNameModal({ folder: null })}
                  className={HEAD_ICON}
                >
                  +
                </button>
              </div>
            </>
          )}
        </div>
        {customizeOrder && (
          <div className="shrink-0 px-3 py-1.5 flex items-center justify-between gap-2 bg-accent/10 border-b border-border text-xs">
            <span className="text-accent">Drag folders to reorder</span>
            <div className="flex items-center gap-1">
              <button type="button" onClick={() => dispatchCustomize({ type: "cancel" })} className="px-2 py-0.5 rounded text-fg-dim hover:text-fg">
                Cancel
              </button>
              <button type="button" onClick={doneCustomize} className="px-2 py-0.5 rounded bg-accent text-white">
                Done
              </button>
            </div>
          </div>
        )}
        {loading ? (
          <div className="px-3 py-3 text-xs text-fg-dim" aria-busy="true">Loading…</div>
        ) : error ? (
          <div className="px-3 py-3 text-xs text-err space-y-1">{folderError}</div>
        ) : displayFolders.length === 0 ? (
          <div className="px-3 py-2 text-[11px] text-fg-dim">{railQuery ? "No matching folders" : "Select media → New folder"}</div>
        ) : (
          displayFolders.map((f) => (
            <div
              key={f.id}
              role="button"
              tabIndex={0}
              draggable={customizeOrder}
              onDragStart={customizeOrder ? () => dispatchCustomize({ type: "drag", id: f.id }) : undefined}
              onDragOver={customizeOrder ? (e) => onDragOverFolder(e, f.id) : undefined}
              onDrop={customizeOrder ? () => dispatchCustomize({ type: "drop" }) : undefined}
              onClick={() => {
                if (!customizeOrder) onSelect(f.id);
              }}
              className={cn(
                railRowClass(selectedId === f.id && !customizeOrder),
                "group flex items-center justify-between gap-2",
                customizeOrder ? "cursor-grab active:cursor-grabbing" : "cursor-pointer",
                customize?.dragged === f.id ? "opacity-50" : "",
              )}
            >
              <div className="flex items-center gap-2 min-w-0">
                {customizeOrder && <span className="text-fg-dim select-none text-base leading-none">⣿</span>}
                <div className="min-w-0">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <div className="text-sm font-medium truncate" title={f.name}>
                      <span aria-hidden>📁 </span>
                      <span>{f.name}</span>
                    </div>
                    {priceOf(f) != null && <PriceChip cents={priceOf(f)!} />}
                  </div>
                  <div className="text-[11px] text-fg-dim mt-0.5">
                    {countsText(f)}
                    {selectedSent != null && selectedId === f.id && (
                      <span className="tabular-nums" data-testid="folder-sent"> · Sent {selectedSent}</span>
                    )}
                  </div>
                </div>
              </div>
              {!customizeOrder && (
                <span
                  className="shrink-0 flex items-center opacity-100 md:opacity-0 md:group-hover:opacity-100 md:group-focus-within:opacity-100 transition-opacity"
                  onClick={(e) => e.stopPropagation()}
                >
                  <Menu link position="fixed" ariaLabel="More" label={<Ellipsis size={16} aria-hidden />} items={rowMenuItems(f)} />
                </span>
              )}
            </div>
          ))
        )}
      </aside>

      {nameModal && (
        <FolderNameModal
          key={nameModal.folder?.id ?? "new"}
          folder={nameModal.folder}
          onSave={onSaveFolderName}
          onCancel={() => setNameModal(null)}
        />
      )}
      {priceModal && (
        <FolderPriceModal
          key={priceModal.id}
          name={priceModal.name}
          priceRef={`of:${priceModal.id}`}
          current={priceOf(priceModal)}
          onSave={async (body) => {
            await setFolderPrice(qc, body);
            setPriceModal(null);
          }}
          onCancel={() => setPriceModal(null)}
        />
      )}
      {deleteModal && (
        <FolderDeleteModal
          onDelete={() => onDeleteFolder(deleteModal)}
          onCancel={() => setDeleteModal(null)}
        />
      )}
    </>
  );
}
