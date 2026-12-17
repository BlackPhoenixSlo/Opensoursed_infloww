"use client";

import type { ReactNode } from "react";
import { Megaphone, MessageCircleWarning } from "lucide-react";

import { ifConfirm } from "@/components/ui/ifConfirm";
import { IF_FIELD, Listbox } from "@/components/ui/ifSelect";
import { IfEditorHeader, type EditorAction } from "@/components/ui/infloww";

import type { NewMessageType } from "./newMessageView";
import { SM } from "./smartMessagesControls";

export interface NewMessageNav {
  types: readonly NewMessageType[];
  onType: (to: NewMessageType, accountId: string | null) => void;
  onBack: () => void;
}

const TYPE = {
  priority: { label: SM.cardPriority.label, Icon: MessageCircleWarning },
  standard: { label: SM.cardOf.label, Icon: Megaphone },
} as const;

const SAVE: EditorAction = { label: "Save", onClick: () => {}, disabled: true, disabledReason: "not wired" };

export function NewMessageHeader({
  type, nav, onClose, accountId, touched, sent = false, busy, save = SAVE, publish, extra, error,
}: {
  type: NewMessageType;
  nav?: NewMessageNav;
  onClose: () => void;
  accountId: string | null;
  touched: boolean;
  sent?: boolean;
  busy: boolean;
  save?: EditorAction;
  publish: EditorAction;
  extra?: ReactNode;
  error?: string | null;
}) {
  const types = nav?.types ?? [type];
  const ask = touched && !sent;
  async function onType(to: NewMessageType) {
    if (!nav || to === type) return;
    if (ask && !await ifConfirm(`Switch to ${TYPE[to].label}? This draft will be cleared.`, { confirmLabel: "Switch" })) return;
    nav.onType(to, accountId);
  }
  async function onBack() {
    if (busy || (ask && !await ifConfirm("Discard this draft?", { confirmLabel: "Discard" }))) return;
    (nav?.onBack ?? onClose)();
  }
  return (
    <IfEditorHeader
      title="New message"
      onBack={() => void onBack()}
      status={(
        <Listbox<NewMessageType>
          ariaLabel="Message type"
          value={type}
          disabled={busy}
          options={types.map((t) => {
            const { label, Icon } = TYPE[t];
            return { value: t, text: label, label: <><Icon aria-hidden className="h-4 w-4 shrink-0" />{label}</> };
          })}
          onChange={(to) => void onType(to)}
          renderValue={(o) => <span className="flex items-center gap-2">{o?.label}</span>}
          triggerClassName={`${IF_FIELD} h-8 px-[11px] font-normal`}
          menuClassName="border border-border bg-panel"
        />
      )}
      save={save}
      publish={publish}
      extra={extra}
      error={error}
    />
  );
}
