"use client";

import { Plus, Trash2 } from "lucide-react";
import { useRef, type ReactNode } from "react";

import { EmojiQuickRow } from "@/components/chat/EmojiBar";
import { insertAtCursor } from "@/components/chat/EmojiPickerButton";
import { VariantsField } from "@/components/compose/VariantsField";
import { IfLearn } from "@/components/ui/infloww";
import { cn } from "@/lib/utils";

import { COLLECTION_INFO, canAddCollection, canDeleteCollection, collectionName } from "./messageCollections";

export function MessageCollections({ count, selected, onSelect, onAdd, onDelete, children, shared }: {
  count: number;
  selected: number;
  onSelect: (i: number) => void;
  onAdd: () => void;
  onDelete: (i: number) => void;
  children: ReactNode;
  shared?: ReactNode;
}) {
  const name = collectionName(selected);
  return (
    <div className="space-y-4">
      <div data-collections className="flex rounded-md border border-border max-md:flex-col">
        <div className="w-40 shrink-0 border-border p-3 md:border-r max-md:w-full max-md:border-b">
          <div className="flex items-center justify-between px-2 pb-1">
            <span className="text-[14px] text-fg">Collection</span>
            <button type="button" aria-label="Add collection" title="Add collection" onClick={onAdd}
              disabled={!canAddCollection(count)}
              className="grid h-6 w-6 place-items-center rounded-md text-fg-dim hover:text-accent disabled:opacity-40">
              <Plus className="h-4 w-4" aria-hidden />
            </button>
          </div>
          <ul aria-label="Collection" className="flex flex-col gap-0.5 max-md:flex-row max-md:overflow-x-auto">
            {Array.from({ length: count }, (_, i) => (
              <li key={i} className="shrink-0">
                <button type="button" aria-current={i === selected ? "true" : undefined} onClick={() => onSelect(i)}
                  className={cn("w-full rounded-md px-2 py-1.5 text-left text-[14px] hover:text-accent",
                    i === selected ? "bg-accent/10 text-[var(--inf-accent-text,var(--color-accent))]" : "text-fg")}>
                  {collectionName(i)}
                </button>
              </li>
            ))}
          </ul>
          <IfLearn className="mt-2 px-2 text-[12px]" tip={<>
            <strong className="block">{COLLECTION_INFO.lead}</strong>
            <span className="mt-2 block">{COLLECTION_INFO.body}</span>
          </>}>{COLLECTION_INFO.title}</IfLearn>
        </div>
        <section aria-label={name} className="min-w-0 flex-1 space-y-4 p-4">
          <div className="flex items-center justify-between gap-3">
            <h4 className="text-[14px] font-medium text-fg">{name}</h4>
            <button type="button" onClick={() => onDelete(selected)} disabled={!canDeleteCollection(count)}
              className="inline-flex items-center gap-1.5 text-[14px] text-fg-dim hover:text-err disabled:opacity-40 disabled:hover:text-fg-dim">
              <Trash2 className="h-4 w-4" aria-hidden />Delete Collection
            </button>
          </div>
          {children}
        </section>
      </div>
      {shared}
    </div>
  );
}

export function FirstMessageField({ id, variants, onChange, placeholder, max, maxLength }: {
  id: string;
  variants: string[];
  onChange: (v: string[]) => void;
  placeholder?: string;
  max?: number;
  maxLength?: number;
}) {
  const focused = useRef(0);
  const insert = (s: string) => {
    const i = Math.min(focused.current, variants.length - 1);
    const set = (v: string) => onChange(variants.map((x, j) => (j === i ? v : x)));
    const ta = document.getElementById(`${id}-${i}`);
    if (ta instanceof HTMLTextAreaElement) insertAtCursor(ta, variants[i], s, set);
    else set(variants[i] + s);
  };
  return (
    <div className="space-y-2 rounded-md border border-border p-3" onFocusCapture={(e) => {
      const n = e.target.id.startsWith(`${id}-`) ? Number(e.target.id.slice(id.length + 1)) : NaN;
      if (Number.isInteger(n)) focused.current = n;
    }}>
      <VariantsField id={id} label="First message" variants={variants} placeholder={placeholder} max={max}
        maxLength={maxLength} onChange={onChange} />
      <div className="flex flex-wrap items-center gap-2 text-[14px]">
        <span className="text-fg-dim">Tags:</span>
        <button type="button" onClick={() => insert("{name}")}
          className="rounded-md bg-accent/10 px-1.5 py-0.5 text-[var(--inf-accent-text,var(--color-accent))]">
          {"{name}"}
        </button>
      </div>
      <EmojiQuickRow onInsert={insert} />
    </div>
  );
}
