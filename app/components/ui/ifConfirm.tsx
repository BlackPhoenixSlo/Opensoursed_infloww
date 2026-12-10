"use client";


import { useEffect, useState } from "react";
import { createPortal } from "react-dom";

import { IfButton, IfInput } from "@/components/ui/infloww";
import { IfModal } from "@/components/ui/ifModal";

type Ask = {
  id: number;
  alert: boolean;
  message: string;
  confirmLabel?: string;
  danger?: boolean;
  input?: { value: string; placeholder?: string };
  resolve: (ok: boolean, value?: string) => void;
};

let enqueue: ((ask: Ask) => void) | null = null;
let nextId = 0;

export function ifConfirm(message: string, opts: { confirmLabel?: string; danger?: boolean } = {}): Promise<boolean> {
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
    return () => {
      if (enqueue === mine) enqueue = null;
    };
  }, []);
  const ask = queue[0];
  if (!ask) return null;
  const answer = (ok: boolean, value?: string) => {
    // A double click answers once: only this question leaves.
    ask.resolve(ok, value);
    setQueue((q) => (q[0] === ask ? q.slice(1) : q));
  };
  return createPortal(
    <AskModal key={ask.id} ask={ask} answer={answer} />,
    // On <body>, after every layer already open (a Radix portal, a nested modal): it stacks and takes keys on top.
    document.body,
  );
}

function AskModal({ ask, answer }: { ask: Ask; answer: (ok: boolean, value?: string) => void }) {
  const [text, setText] = useState(ask.input?.value ?? "");
  const msgId = `if-confirm-${ask.id}`;
  return (
    <IfModal
      label={ask.alert ? "Notice" : ask.input ? "Enter a name" : "Confirm"}
      describedBy={msgId}
      width={416}
      closable={false}
      keyboard
      maskClosable={!ask.input}
      onClose={() => answer(false)}
      footer={
        <>
          {!ask.alert && <IfButton onClick={() => answer(false)}>Cancel</IfButton>}
          <IfButton
            variant="primary"
            className={ask.danger ? "bg-err hover:bg-err/90" : undefined}
            autoFocus={!ask.input}
            onClick={() => answer(true, text)}
          >
            {ask.alert ? "OK" : (ask.confirmLabel ?? "OK")}
          </IfButton>
        </>
      }
    >
      {ask.input ? (
        <form onSubmit={(e) => { e.preventDefault(); answer(true, text); }}>
          <label id={msgId} htmlFor={`${msgId}-input`} className="mb-2 block whitespace-pre-line break-words">{ask.message}</label>
          <IfInput
            id={`${msgId}-input`}
            autoFocus
            className="w-full"
            value={text}
            placeholder={ask.input.placeholder}
            onChange={(e) => setText(e.target.value)}
            onFocus={(e) => e.currentTarget.select()}
          />
        </form>
      ) : (
        <p id={msgId} className="whitespace-pre-line break-words">{ask.message}</p>
      )}
    </IfModal>
  );
}
