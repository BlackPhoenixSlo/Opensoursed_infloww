"use client";

import { useRef, useState, type PointerEvent } from "react";
import { ChevronDown, ChevronUp, GripVertical } from "lucide-react";

import ModelSelect from "@/components/messages/ModelSelect";
import { useModalFocus } from "@/components/ui/ifModal";
import { useBodyScrollLock } from "@/hooks/useBodyScrollLock";
import { useAccountPlatform, useCan } from "@/hooks/useCan";
import { pinnable, selectPinned, useAllChatFolders, usePinChatFolder, type ChatFolder } from "@/hooks/useChatFolders";
import { MP } from "@/lib/messagesPro";
import { describeLoadError, type AccountMeta } from "@/lib/relay";
import { cn } from "@/lib/utils";

import {
  arrangeChips, CHIP_LABELS, defaultChipIds, isBuiltinChip, listChipId, moveChip, useChipPrefs, withHidden, withOrder,
  type ChipId,
} from "./chipPrefs";
import type { FanListChipSet } from "./fanListChipSet";

const ROW = "flex items-center gap-2 px-3 text-sm md:text-xs hover:bg-bg-elev-1";
const HEAD = "px-3 pt-2 pb-1 text-xs text-fg-dim";
const ICON = "grid size-9 md:size-7 shrink-0 place-items-center rounded text-fg-dim hover:text-fg disabled:opacity-30";

const listName = (f: ChatFolder) => f.name || `List #${f.id}`;
const listCount = (f: ChatFolder) => f.usersCount ?? f.subscribersCount ?? 0;

export function FolderPicker({
  accountId: initialId, creators = [], chips, ai = false, onClose,
}: {
  accountId: string | null;
  creators?: AccountMeta[];
  chips: FanListChipSet;
  ai?: boolean;
  onClose: () => void;
}) {
  const [accountId, setAccountId] = useState(initialId);
  if (accountId === null && initialId !== null) setAccountId(initialId);
  const all = useAllChatFolders(accountId);
  const pin = usePinChatFolder(accountId);
  const platform = useAccountPlatform(accountId);
  const hasFolders = useCan(accountId, "filter_folders");
  const [prefs, setPrefs] = useChipPrefs();
  const [drag, setDrag] = useState<{ from: number; over: number } | null>(null);

  const lists = all.data ?? [];
  const byChip = new Map(selectPinned(lists).map((f) => [listChipId(f.id) as string, f]));
  const ids = arrangeChips(defaultChipIds(chips, [...byChip.values()].map((f) => f.id), ai), prefs.order);
  const unpinned = lists.filter((f) => pinnable(f) && !f.isPinnedToChat)
    .sort((a, b) => Number(listCount(b) > 0) - Number(listCount(a) > 0));

  const panelRef = useRef<HTMLDivElement>(null);
  useModalFocus(panelRef, onClose);
  useBodyScrollLock();

  const move = (from: number, to: number) => {
    if (from !== to && to >= 0 && to < ids.length) setPrefs(withOrder(prefs, moveChip(ids, from, to)));
  };
  const setShown = (id: ChipId, shown: boolean) => {
    const list = byChip.get(id);
    if (list && pinnable(list)) pin.mutate({ listId: list.id, pinned: shown });
    else setPrefs(withHidden(prefs, id, !shown));
  };
  const dragOver = (e: PointerEvent) => {
    if (!drag) return;
    const row = document.elementFromPoint(e.clientX, e.clientY)?.closest<HTMLElement>("[data-chip-index]");
    const over = row ? Number(row.dataset.chipIndex) : drag.over;
    if (over !== drag.over) setDrag({ ...drag, over });
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/40" onClick={onClose}>
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label="Edit filter chips"
        tabIndex={-1}
        onClick={(e) => e.stopPropagation()}
        className={cn(MP.ours.FolderPicker.panel, "absolute flex flex-col bg-panel border-border shadow-xl outline-none")}
      >
        <div className="px-3 py-2 border-b border-border text-sm font-semibold">
          Edit filter chips
        </div>
        <div className="flex-1 overflow-y-auto">
          <div className={HEAD}>Tick to show. Drag or use the arrows to move.</div>
          <ul aria-label="Chips">
            {ids.map((id, i) => {
              const list = byChip.get(id);
              const name = isBuiltinChip(id) ? CHIP_LABELS[id] : list ? listName(list) : id;
              const pinned = !!list && pinnable(list);
              return (
                <li
                  key={id}
                  data-chip-index={i}
                  className={cn(ROW, "pr-1", drag?.from === i && "opacity-40",
                    drag && drag.over === i && drag.from !== i && "ring-1 ring-inset ring-accent")}
                >
                  <span
                    aria-hidden
                    data-testid={`drag-${id}`}
                    className="grid size-9 md:size-7 -ml-2 shrink-0 cursor-grab touch-none select-none place-items-center text-fg-dim"
                    onPointerDown={(e) => {
                      e.preventDefault();
                      e.currentTarget.setPointerCapture(e.pointerId);
                      setDrag({ from: i, over: i });
                    }}
                    onPointerMove={dragOver}
                    onPointerUp={() => { if (drag) move(drag.from, drag.over); setDrag(null); }}
                    onPointerCancel={() => setDrag(null)}
                  >
                    <GripVertical className="size-4" />
                  </span>
                  <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 py-2.5 md:py-1.5">
                    <input
                      type="checkbox"
                      checked={pinned || !prefs.hidden.includes(id)}
                      disabled={pinned && pin.isPending}
                      onChange={(e) => setShown(id, e.target.checked)}
                    />
                    <span className="flex-1 truncate">{name}</span>
                    {list && <span className="shrink-0 text-fg-dim">{listCount(list)}</span>}
                  </label>
                  <button type="button" className={ICON} aria-label={`Move ${name} up`} disabled={i === 0} onClick={() => move(i, i - 1)}>
                    <ChevronUp className="size-4" />
                  </button>
                  <button type="button" className={ICON} aria-label={`Move ${name} down`} disabled={i === ids.length - 1} onClick={() => move(i, i + 1)}>
                    <ChevronDown className="size-4" />
                  </button>
                </li>
              );
            })}
          </ul>
          {hasFolders && (
            <section aria-label="Lists" className="mt-1 border-t border-border">
              <div className={HEAD}>Add a list as a chip</div>
              {creators.length > 0 && (
                <div className="flex flex-col gap-1.5 px-3 py-2">
                  <ModelSelect accounts={creators} value={accountId} onChange={(id) => { if (id) setAccountId(id); }} />
                  <p className="text-xs text-fg-dim">List chips show when you open this model.</p>
                </div>
              )}
              {all.isFetching && lists.length === 0 && (
                <div className="p-4 text-xs text-fg-dim">Loading…</div>
              )}
              {all.isError && (
                <div className="p-4 text-xs text-err">
                  {describeLoadError(all.error as Error, { platform })}
                </div>
              )}
              {!all.isFetching && !all.isError && !lists.some(pinnable) && (
                <div className="p-4 text-xs text-fg-dim">
                  No pinnable lists yet — create one in OF first.
                </div>
              )}
              {unpinned.map((f) => (
                <label key={String(f.id)} className={cn(ROW, "cursor-pointer py-3 md:py-2")}>
                  <input
                    type="checkbox"
                    checked={false}
                    disabled={pin.isPending}
                    onChange={() => pin.mutate({ listId: f.id, pinned: true })}
                  />
                  <span className="flex-1 truncate">{listName(f)}</span>
                  <span className="shrink-0 text-fg-dim">{listCount(f)}</span>
                </label>
              ))}
            </section>
          )}
        </div>
        <div className="px-3 py-2 border-t border-border flex justify-end">
          <button
            type="button"
            onClick={onClose}
            className="text-xs px-3 py-1 rounded border border-border hover:border-border-light"
          >
            Done
          </button>
        </div>
      </div>
    </div>
  );
}
