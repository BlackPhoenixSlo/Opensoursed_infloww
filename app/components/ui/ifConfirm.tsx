"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

import { enqueueIdleChunks } from "@/lib/idlePreload";
import { useLazyModuleState } from "@/lib/lazyModule";
import { confirmModalMod } from "@/components/shell/shellChunks";
import type { Ask } from "./IfConfirmModal";

let enqueue: ((ask: Ask) => void) | null = null;
let nextId = 0;

export function ifConfirm(
  message: string,
  opts: { confirmLabel?: string; danger?: boolean; focusCancel?: boolean; body?: ReactNode } = {},
): Promise<boolean> {
  const push = enqueue;
  if (!push) return Promise.resolve(opts.focusCancel ? false : window.confirm(message));
  return new Promise((resolve) => push({ id: ++nextId, alert: false, message, ...opts, resolve }));
}

export function ifAlert(message: string): Promise<void> {
  const push = enqueue;
  if (!push) {
    window.alert(message);
    return Promise.resolve();
  }
  return new Promise((resolve) => push({ id: ++nextId, alert: true, message, resolve: () => resolve() }));
}

export function ifPrompt(
  message: string,
  opts: { defaultValue?: string; placeholder?: string; confirmLabel?: string } = {},
): Promise<string | null> {
  const push = enqueue;
  if (!push) return Promise.resolve(window.prompt(message, opts.defaultValue ?? ""));
  return new Promise((resolve) => push({
    id: ++nextId,
    alert: false,
    message,
    confirmLabel: opts.confirmLabel,
    input: { value: opts.defaultValue ?? "", placeholder: opts.placeholder },
    resolve: (ok, value) => resolve(ok ? (value ?? "") : null),
  }));
}

export function IfConfirmHost() {
  const [queue, setQueue] = useState<Ask[]>([]);
  const pendingRef = useRef<Ask[]>([]);
  useEffect(() => {
    const mine = (ask: Ask) => {
      pendingRef.current = [...pendingRef.current, ask];
      setQueue(pendingRef.current);
    };
    enqueue = mine;
    const cancel = enqueueIdleChunks([confirmModalMod], 3);
    return () => {
      cancel();
      if (enqueue === mine) enqueue = null;
      const leftover = pendingRef.current;
      pendingRef.current = [];
      for (const a of leftover) a.resolve(false);
    };
  }, []);
  const ask = queue[0];
  const { mod, failed } = useLazyModuleState(confirmModalMod, !!ask, false);
  const answer = (ok: boolean, value?: string) => {
    if (!ask) return;
    pendingRef.current = pendingRef.current.filter((a) => a !== ask);
    setQueue(pendingRef.current);
    ask.resolve(ok, value);
  };
  useEffect(() => {
    if (!ask || !failed || ask.focusCancel) return;
    if (ask.alert) {
      window.alert(ask.message);
      answer(true);
    } else if (ask.input) {
      const v = window.prompt(ask.message, ask.input.value);
      answer(v !== null, v ?? undefined);
    } else {
      answer(window.confirm(ask.message));
    }
  }, [ask, failed]);
  if (!ask) return null;
  if (failed && ask.focusCancel) {
    return (
      <div
        className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
        onClick={(e) => { if (e.target === e.currentTarget) answer(false); }}
        onKeyDown={(e) => { if (e.key === "Escape" && !e.defaultPrevented) { e.preventDefault(); e.stopPropagation(); answer(false); } }}
      >
        <div role="dialog" aria-modal="true" aria-label="Confirm" className="w-full max-w-[416px] rounded-xl bg-panel border border-border p-4 shadow-xl">
          {ask.body ? <div>{ask.body}</div> : <p className="whitespace-pre-line break-words">{ask.message}</p>}
          <div className="mt-4 flex justify-end gap-2">
            <button type="button" autoFocus onClick={() => answer(false)}>Cancel</button>
            <button type="button" onClick={() => answer(true)}>{ask.confirmLabel ?? "OK"}</button>
          </div>
        </div>
      </div>
    );
  }
  if (!mod) return null;
  return <mod.AskModalPortal ask={ask} answer={answer} />;
}
