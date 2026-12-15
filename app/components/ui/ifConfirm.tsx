"use client";

import { useEffect, useState, type ReactNode } from "react";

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
  if (!push) return Promise.resolve(window.confirm(message));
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
  useEffect(() => {
    const mine = (ask: Ask) => setQueue((q) => [...q, ask]);
    enqueue = mine;
    const cancel = enqueueIdleChunks([confirmModalMod], 3);
    return () => {
      cancel();
      if (enqueue === mine) enqueue = null;
    };
  }, []);
  const ask = queue[0];
  const { mod, failed } = useLazyModuleState(confirmModalMod, !!ask, false);
  useEffect(() => {
    if (!ask || !failed) return;
    if (ask.alert) {
      window.alert(ask.message);
      ask.resolve(true);
    } else if (ask.input) {
      const v = window.prompt(ask.message, ask.input.value);
      ask.resolve(v !== null, v ?? undefined);
    } else {
      ask.resolve(window.confirm(ask.message));
    }
    setQueue((q) => (q[0] === ask ? q.slice(1) : q));
  }, [ask, failed]);
  if (!ask || !mod) return null;
  const answer = (ok: boolean, value?: string) => {
    ask.resolve(ok, value);
    setQueue((q) => (q[0] === ask ? q.slice(1) : q));
  };
  return <mod.AskModalPortal ask={ask} answer={answer} />;
}
