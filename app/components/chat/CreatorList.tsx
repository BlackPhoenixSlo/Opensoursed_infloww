"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { Plus, UserRoundCheck, X } from "lucide-react";

import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { MP } from "@/lib/messagesPro";
import type { AccountMeta } from "@/lib/relay";
import { cn } from "@/lib/utils";
import type { LiveMark } from "./dataAge";
import type { AmberCircle } from "./amberCircle";
import type { RedCircle } from "./redCircle";
import { useFanListMenu } from "./useFanListMenu";

const creatorPickerMod = lazyModule(() => import("./CreatorPicker"));
const L = MP.ours.CreatorList;

export type CreatorListRow = { account: AccountMeta; opened: boolean; circle?: RedCircle; amber?: AmberCircle };

const nameOf = (a: AccountMeta) => a.nickname || a.id;

export function creatorListRows(rows: CreatorListRow[], query: string, group?: readonly string[]): CreatorListRow[] {
  const q = query.trim().toLowerCase();
  return rows
    .filter((r) => (!q || nameOf(r.account).toLowerCase().includes(q)) && (!group || group.includes(r.account.id)))
    .sort((a, b) => nameOf(a.account).localeCompare(nameOf(b.account)));
}

function useBelowHeader(open: boolean, ref: RefObject<HTMLElement | null>) {
  const [top, setTop] = useState(0);
  useLayoutEffect(() => {
    if (!open) return;
    const measure = () => {
      const header = ref.current?.closest('[aria-label="Window header"]') ?? ref.current;
      setTop(header?.getBoundingClientRect().bottom ?? 0);
    };
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [open, ref]);
  return top;
}

export function CreatorList({ rows, addRef, onPick }: {
  rows: CreatorListRow[];
  addRef: RefObject<HTMLButtonElement | null>;
  onPick: (accountId: string) => void;
}) {
  const refocus = useRef(false);
  const onEscape = useCallback(() => { refocus.current = true; }, []);
  const { open, setOpen, ref, triggerProps, menuProps } = useFanListMenu<HTMLDivElement>(onEscape);
  const picker = useLazyModule(creatorPickerMod, open);
  const top = useBelowHeader(open, ref);
  const close = () => setOpen(false);
  const preload = () => preloadQuietly(creatorPickerMod);
  useEffect(() => {
    if (open || !refocus.current) return;
    refocus.current = false;
    addRef.current?.focus();
  }, [open, addRef]);
  return (
    <div ref={ref} className="relative self-stretch flex flex-none items-end">
      {open ? (
        <div className={cn(L.tab, "flex items-center bg-[var(--inf-window,var(--color-bg))] text-fg/85")}>
          <button ref={addRef} type="button" {...triggerProps} aria-label="Creator list" className={cn(L.tabPick, "flex items-center")}>
            <UserRoundCheck aria-hidden className={L.tabIcon} />
            <span>Creator list</span>
          </button>
          <button type="button" onClick={close} aria-label="Close Creator list" className={cn(L.tabClose, "grid place-items-center text-fg-dim hover:text-fg")}>
            <X aria-hidden strokeWidth={1.5} className={L.tabCloseIcon} />
          </button>
        </div>
      ) : (
        <button
          ref={addRef}
          type="button"
          {...triggerProps}
          onPointerEnter={preload}
          onFocus={preload}
          aria-label="Add a Creator"
          title="Creator list"
          className={cn(L.add, "self-center flex items-center whitespace-nowrap text-fg hover:bg-bg-elev-1")}
        >
          <Plus aria-hidden strokeWidth={1.5} className={L.addIcon} />
          <span aria-hidden className="hidden xl:inline">Add a Creator</span>
        </button>
      )}
      {open && picker && (
        <picker.CreatorPicker
          rows={rows}
          top={top}
          menuProps={menuProps}
          onPick={(id) => { close(); onPick(id); }}
        />
      )}
    </div>
  );
}

export function MarkDot({ mark }: { mark: LiveMark }) {
  return (
    <span
      data-live-mark={mark.kind}
      className={cn(MP.ours.CreatorTabs.liveMark, "ring-[var(--inf-tab,var(--color-panel))]", mark.kind === "dead" ? "bg-err" : "bg-warn")}
    />
  );
}
