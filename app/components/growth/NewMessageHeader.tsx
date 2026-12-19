"use client";

import type { ReactNode } from "react";
import {
  Cake, Clock, Megaphone, MessageCircleWarning, RefreshCw, ShoppingBag, UserPlus, UserX, Zap, type LucideIcon,
} from "lucide-react";

import { ifConfirm } from "@/components/ui/ifConfirm";
import { IF_FIELD, Listbox } from "@/components/ui/ifSelect";
import { IfEditorHeader, type EditorAction } from "@/components/ui/infloww";

import {
  AUTOMATED_MESSAGE_TYPES, type AutomatedMessageType, type NewMessageType,
} from "./newMessageView";
import { SM, SM_TRIGGERS } from "./smartMessagesControls";

export interface NewMessageNav {
  types: readonly NewMessageType[];
  onType: (to: NewMessageType, accountId: string | null) => void;
  onAccount?: (accountId: string | null) => void;
  onBack: () => void;
}

const AUTOMATED_ICON = {
  Nudge: Zap,
  "Delayed welcome": UserPlus,
  Purchased: ShoppingBag,
  "Nearing expiry": Clock,
  Expired: UserX,
  Resubscribe: RefreshCw,
  Birthday: Cake,
} as const satisfies Record<AutomatedMessageType, LucideIcon>;

const TRIGGER_CARD_LABEL = new Map<AutomatedMessageType, string>(
  SM_TRIGGERS
    .filter((t): t is Extract<(typeof SM_TRIGGERS)[number], { card: object }> => t.card !== null)
    .map((t) => [t.label, t.card.label]),
);

const TYPE: Record<NewMessageType, { label: string; Icon: LucideIcon; separatorBefore?: boolean }> = {
  priority: { label: SM.cardPriority.label, Icon: MessageCircleWarning },
  standard: { label: SM.cardOf.label, Icon: Megaphone, separatorBefore: true },
  ...(Object.fromEntries(
    AUTOMATED_MESSAGE_TYPES.map((t) => [t, { label: TRIGGER_CARD_LABEL.get(t) ?? t, Icon: AUTOMATED_ICON[t] }]),
  ) as Record<AutomatedMessageType, { label: string; Icon: LucideIcon }>),
};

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
      renderValue={(o) => {
        const { label, Icon } = TYPE[type];
        return <span className="flex items-center gap-2">{o?.label ?? <><Icon aria-hidden className="h-4 w-4 shrink-0" />{label}</>}</span>;
      }}
      triggerClassName={`${IF_FIELD} h-8 px-[11px] font-normal`}
      menuClassName="border border-border bg-panel"
    />
  );
}

export function NewMessageHeader({
  type, nav, onClose, accountId, touched, sent = false, busy, save, publish, extra, error,
}: {
  type: NewMessageType;
  nav?: NewMessageNav;
  onClose: () => void;
  accountId: string | null;
  touched: boolean;
  sent?: boolean;
  busy: boolean;
  save: EditorAction;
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
