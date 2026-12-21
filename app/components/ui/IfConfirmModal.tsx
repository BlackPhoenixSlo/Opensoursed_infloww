"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { IfButton, IfInput } from "@/components/ui/ifControls";
import { IfModal } from "@/components/ui/ifModal";

export type Ask = {
  id: number;
  alert: boolean;
  message: string;
  body?: ReactNode;
  confirmLabel?: string;
  danger?: boolean;
  focusCancel?: boolean;
  input?: { value: string; placeholder?: string };
  resolve: (ok: boolean, value?: string) => void;
};

export function AskModalPortal({ ask, answer }: { ask: Ask; answer: (ok: boolean, value?: string) => void }) {
  return createPortal(<AskModal key={ask.id} ask={ask} answer={answer} />, document.body);
}

function AskModal({ ask, answer }: { ask: Ask; answer: (ok: boolean, value?: string) => void }) {
  const [text, setText] = useState(ask.input?.value ?? "");
  const msgId = `if-confirm-${ask.id}`;
  const cancelRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (ask.focusCancel) cancelRef.current?.focus();
  }, [ask.focusCancel]);
  return (
    <IfModal
      label={ask.alert ? "Notice" : ask.input ? "Enter a name" : "Confirm"}
      describedBy={msgId}
      width={416}
      closable={false}
      keyboard
      maskClosable={!ask.input}
      maskClassName="z-[80]"
      onClose={() => answer(false)}
      footer={
        <>
          {!ask.alert && <IfButton ref={cancelRef} onClick={() => answer(false)}>Cancel</IfButton>}
          <IfButton
            variant="primary"
            className={ask.danger ? "bg-err hover:bg-err/90" : undefined}
            autoFocus={!ask.input && !ask.focusCancel}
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
      ) : ask.body ? (
        <div id={msgId}>{ask.body}</div>
      ) : (
        <p id={msgId} className="whitespace-pre-line break-words">{ask.message}</p>
      )}
    </IfModal>
  );
}
