"use client";

import type { ReactNode } from "react";
import {
  Cake, Clock, Megaphone, MessageCircleWarning, RefreshCw, ShoppingBag, UserPlus, UserX, Zap, type LucideIcon,
} from "lucide-react";

import { ifConfirm } from "@/components/ui/ifConfirm";
import { IF_FIELD, Listbox } from "@/components/ui/ifSelect";
import { IfEditorHeader, type EditorAction } from "@/components/ui/infloww";

import type { NewMessageType } from "./newMessageView";
import { SM, SM_TRIGGERS } from "./smartMessagesControls";

export interface NewMessageNav {
  types: readonly NewMessageType[];
  onType: (to: NewMessageType, accountId: string | null) => void;
  onBack: () => void;
}

const TYPE: Record<NewMessageType, { label: string; Icon: LucideIcon; separatorBefore?: boolean }> = {
  priority: { label: SM.cardPriority.label, Icon: MessageCircleWarning },
  standard: { label: SM.cardOf.label, Icon: Megaphone, separatorBefore: true },
  [SM_TRIGGERS[0].label]: { label: SM_TRIGGERS[0].card.label, Icon: Zap },
  [SM_TRIGGERS[1].label]: { label: SM_TRIGGERS[1].card.label, Icon: UserPlus },
  [SM_TRIGGERS[2].label]: { label: SM_TRIGGERS[2].card.label, Icon: ShoppingBag },
  [SM_TRIGGERS[3].label]: { label: SM_TRIGGERS[3].card.label, Icon: Clock },
  [SM_TRIGGERS[4].label]: { label: SM_TRIGGERS[4].card.label, Icon: UserX },
  [SM_TRIGGERS[5].label]: { label: SM_TRIGGERS[5].card.label, Icon: RefreshCw },
  [SM_TRIGGERS[6].label]: { label: SM_TRIGGERS[6].card.label, Icon: Cake },
};

const SAVE: EditorAction = { label: "Save", onClick: () => {}, disabled: true, disabledReason: "not wired" };

export function NewMessageTypeSelect({
  type, nav, accountId, touched, sent = false, busy,
}: {
  type: NewMessageType;
  nav?: NewMessageNav;
  accountId: string | null;
  touched: boolean;
  sent?: boolean;
  busy: boolean;
}) {
  const types = nav?.types ?? [type];
  const ask = touched && !sent;
  async function onType(to: NewMessageType) {
    if (!nav || to === type) return;
    if (ask && !await ifConfirm(`Switch to ${TYPE[to].label}? This draft will be cleared.`, { confirmLabel: "Switch" })) return;
    nav.onType(to, accountId);
  }
  return (
    <Listbox<NewMessageType>
      ariaLabel="Message type"
      value={type}
      disabled={busy}
      options={types.map((t) => {
        const { label, Icon, separatorBefore } = TYPE[t];
        return {
          value: t,
          text: label,
          separatorBefore,
          label: <><Icon aria-hidden className="h-4 w-4 shrink-0" />{label}</>,
        };
      })}
      onChange={(to) => void onType(to)}
      renderValue={(o) => <span className="flex items-center gap-2">{o?.label}</span>}
      triggerClassName={`${IF_FIELD} h-8 px-[11px] font-normal`}
      menuClassName="border border-border bg-panel"
    />
  );
}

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
  const ask = touched && !sent;
  async function onBack() {
    if (busy || (ask && !await ifConfirm("Discard this draft?", { confirmLabel: "Discard" }))) return;
    (nav?.onBack ?? onClose)();
  }
  return (
    <IfEditorHeader
      title="New message"
      onBack={() => void onBack()}
      status={(
        <NewMessageTypeSelect
          type={type}
          nav={nav}
          accountId={accountId}
          touched={touched}
          sent={sent}
          busy={busy}
        />
      )}
      save={save}
      publish={publish}
      extra={extra}
      error={error}
    />
  );
}
