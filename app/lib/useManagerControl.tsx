"use client";

import { useId, useLayoutEffect, useRef, type ChangeEvent, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";

import { NotWiredNote, useNotWiredNote } from "@/components/chat/NotWired";
import { fanvueControl, greyOf, refusalGrey, type ControlId } from "@/lib/fanvueControls";
import type { ReadFailure } from "@/lib/fanvueReads";

type WiredProps = { "data-oi-control": ControlId };
type GreyedProps = WiredProps & {
  "aria-disabled": "true";
  title: string;
  "data-oi-reason": string;
  "aria-describedby": string;
  readOnly?: true;
  onClick: ReturnType<typeof useNotWiredNote>["onClick"];
  onKeyDown: (e: KeyboardEvent<HTMLElement>) => void;
  onMouseDown: (e: MouseEvent<HTMLElement>) => void;
  onChange: (e: ChangeEvent<HTMLElement>) => void;
};

const PASS_KEYS = new Set(["Tab", "Shift", "Escape", "Alt", "Control", "Meta"]);
const ACTIVATE_KEYS = new Set(["Enter", " "]);
const passes = (e: KeyboardEvent) =>
  PASS_KEYS.has(e.key) || ((e.metaKey || e.ctrlKey || e.altKey) && !ACTIVATE_KEYS.has(e.key));
const block = (e: { preventDefault(): void; stopPropagation(): void }) => {
  e.preventDefault();
  e.stopPropagation();
};

function restore(el: HTMLElement) {
  if (el instanceof HTMLSelectElement) for (const o of el.options) o.selected = o.defaultSelected;
  else if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) el.value = el.defaultValue;
}

export type ManagerControl =
  | { greyed: true; reason: string; text: string; props: GreyedProps; note: ReactNode }
  | { greyed: false; reason: null; text: null; props: WiredProps; note: null };

const EDGE = 8;

function keepOnScreen(note: HTMLElement) {
  const r = note.getBoundingClientRect();
  const vw = document.documentElement.clientWidth;
  if (!r.width || !vw) return;
  const dx = Math.max(EDGE - r.left, Math.min(0, vw - EDGE - r.right));
  if (dx) note.style.translate = `${dx}px 0`;
}

export function useManagerControl(
  id: ControlId,
  opts: { refusal?: ReadFailure; field?: boolean; denied?: string } = {},
): ManagerControl | null {
  const note = useNotWiredNote();
  const descId = useId();
  const descRef = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const el = descRef.current?.nextElementSibling;
    if (note.open && el instanceof HTMLElement) keepOnScreen(el);
  }, [note.open]);
  const st = fanvueControl(id);
  if (st.status === "hidden") return null;
  const grey = greyOf(st) ?? (opts.denied ? { reason: "role_denied", text: opts.denied } : refusalGrey(opts.refusal));
  if (grey === null) return { greyed: false, reason: null, text: null, props: { "data-oi-control": id }, note: null };
  const { reason: shown, text } = grey;
  return {
    greyed: true,
    reason: shown,
    text,
    props: {
      "data-oi-control": id,
      "aria-disabled": "true",
      title: text,
      "data-oi-reason": shown,
      "aria-describedby": descId,
      ...(opts.field ? { readOnly: true as const } : {}),
      onClick: note.onClick,
      onKeyDown: (e) => {
        if (passes(e)) return;
        block(e);
        note.show();
      },
      onMouseDown: (e) => {
        e.preventDefault();
        e.currentTarget.focus();
      },
      onChange: (e) => {
        if (e.currentTarget instanceof HTMLInputElement && (e.currentTarget.type === "checkbox" || e.currentTarget.type === "radio")) return;
        restore(e.currentTarget);
        note.show();
      },
    },
    note: (
      <>
        <span id={descId} ref={descRef} className="sr-only">{text}</span>
        <NotWiredNote open={note.open} className="top-full left-0 mt-1 max-w-[calc(100vw-1rem)]">{text}</NotWiredNote>
      </>
    ),
  };
}
