"use client";

import { useState } from "react";

import { EXECUTOR_MAX_MINUTES } from "@/hooks/useSendMessage";
import type { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { POP, POP_HEAD, POP_PRIMARY, POP_ROW } from "./ComposerToolbar";
import { FIELD } from "./ppvField";
import { reminderKey, startReminder } from "./timedReminders";
import type { TimedMessagePopoverProps } from "./TimedMessagePopover";

const PRESET_MINUTES = [5, 10, 15, 30, 60];

function parseMinutes(value: string): number | null {
  if (!/^\d+$/.test(value.trim())) return null;
  const n = Number(value);
  return n >= 1 && n <= 60 ? n : null;
}

function whyNot(
  { canSend, blocked, sendBlockedReason, gifCount }: TimedMessagePopoverProps,
  minutes: number | null,
): string | null {
  if (blocked) return "Sending is disabled for this chat";
  if (sendBlockedReason) return sendBlockedReason;
  if (!canSend) return "Type a message or attach something first";
  if (minutes == null) return "Enter whole minutes from 1 to 60";
  if (gifCount > 1) return "A Timed message carries one GIF: remove the others";
  if (gifCount === 1 && minutes > EXECUTOR_MAX_MINUTES) {
    return `A GIF can be timed ${EXECUTOR_MAX_MINUTES} minutes out at most`;
  }
  return null;
}

type Tab = "message" | "reminder";

export function TimedMessagePanel({
  id, onClose, ours, ...props
}: TimedMessagePopoverProps & {
  id: string;
  ours: typeof MP.ours.TimedMessagePopover;
  onClose: () => void;
}) {
  const { accountId, fanId, onStart, onPreset } = props;
  const [tab, setTab] = useState<Tab>("message");
  const [value, setValue] = useState("5");
  const minutes = parseMinutes(value);
  const reminderAt = reminderKey(accountId, fanId);
  const isMessage = tab === "message";
  const reason = isMessage
    ? whyNot(props, minutes)
    : !reminderAt
      ? "Open a Fan's chat to set a reminder"
      : minutes == null ? "Enter whole minutes from 1 to 60" : null;

  return (
    <section id={id} aria-label="Timed message" className={POP}>
      <div role="tablist" aria-label="Timed" className={cn(POP_HEAD, ours.tabs, "flex")}>
        {(["message", "reminder"] as const).map((t) => (
          <button
            key={t}
            type="button"
            role="tab"
            aria-selected={tab === t}
            onClick={() => setTab(t)}
            className={cn("uppercase", tab === t ? "text-[var(--inf-accent-text,var(--color-accent))]" : "hover:text-fg")}
          >
            {t === "message" ? "Timed message" : "Timed reminder"}
          </button>
        ))}
      </div>
      <div role="tabpanel" className={POP_ROW}>
        <label className={cn(ours.label, "flex items-center text-fg-dim")}>
          {isMessage ? "Send in" : "Remind in"}
          <input
            type="text"
            inputMode="numeric"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            aria-label="Minutes"
            className={cn(FIELD, ours.minutes)}
          />
          min
        </label>
        <button
          type="button"
          onClick={() => {
            if (minutes == null) return;
            onClose();
            if (isMessage) onStart(minutes);
            else if (reminderAt) startReminder(reminderAt, minutes);
          }}
          disabled={reason != null}
          title={reason ?? (isMessage
            ? `Send this message in ${minutes} min`
            : `Remind me about this Fan in ${minutes} min`)}
          className={cn(POP_PRIMARY, "disabled:bg-[var(--inf-idle-fill,var(--color-bg-elev-2))] ml-auto")}
        >
          Start
        </button>
      </div>
      {isMessage && (
        <div role="group" aria-label="Send at presets">
          <div className={POP_HEAD}>Send at</div>
          <div className={cn(POP_ROW, "flex-wrap")}>
            {PRESET_MINUTES.map((m) => (
              <button
                key={m}
                type="button"
                title={`Send in ${m} min`}
                onClick={() => {
                  onClose();
                  onPreset(m);
                }}
                className="text-xs px-2 py-1 rounded-md border border-border text-fg-dim hover:text-fg hover:bg-bg-elev-1"
              >
                +{m}m
              </button>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
