"use client";

import { memo, useEffect, useId, useState } from "react";
import { AlarmClock } from "lucide-react";

import type { FanId } from "@/lib/fanId";
import { enqueueIdleChunks } from "@/lib/idlePreload";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { ROW_ICON, usePopover } from "./ComposerToolbar";
import { clearReminder, reminderKey, useReminder } from "./timedReminders";

const panelMod = lazyModule(() => import("./TimedMessagePanel"));

function formatLeft(ms: number): string {
  const s = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function Countdown({ fireAt }: { fireAt: number }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, []);
  return formatLeft(fireAt - now);
}

const NOTICE = cn(MP.ours.Composer.notice, "flex items-center");

export const TimedReminderNotice = memo(function TimedReminderNotice({
  accountId, fanId,
}: { accountId: string | null; fanId: FanId | null }) {
  const key = reminderKey(accountId, fanId);
  const reminder = useReminder(key);

  if (!key || !reminder) return null;
  if (reminder.due) {
    return (
      <div role="alert" className={cn(NOTICE, "bg-warn/10 border-warn/40 text-warn")}>
        <span className="flex-1 font-medium">Timed reminder — time&apos;s up</span>
        <button
          type="button"
          onClick={() => clearReminder(key)}
          aria-label="Dismiss"
          title="Dismiss"
          className="text-fg-dim hover:text-fg"
        >
          ✕
        </button>
      </div>
    );
  }
  return (
    <div className={cn(NOTICE, "bg-accent/10 border-accent/30 text-[var(--inf-accent-text,var(--color-accent))]")}>
      <span className="flex-1">Timed reminder · <Countdown key={reminder.fireAt} fireAt={reminder.fireAt} /></span>
      <button
        type="button"
        onClick={() => clearReminder(key)}
        aria-label="Cancel timed reminder"
        title="Cancel timed reminder"
        className="text-fg-dim hover:text-fg"
      >
        ✕
      </button>
    </div>
  );
});

export interface TimedMessagePopoverProps {
  accountId: string | null;
  fanId: FanId | null;
  canSend: boolean;
  blocked: boolean;
  sendBlockedReason?: string | null;
  gifCount: number;
  disabled?: boolean;
  onStart: (minutes: number) => void;
  onPreset: (minutes: number) => void;
}

export const TimedMessagePopover = memo(function TimedMessagePopover(props: TimedMessagePopoverProps) {
  const { disabled } = props;
  const { open, setOpen, rootRef } = usePopover();
  if (open && disabled) setOpen(false);
  const id = useId();
  const mod = useLazyModule(panelMod, open);
  const preload = () => preloadQuietly(panelMod);
  useEffect(() => enqueueIdleChunks([panelMod], 3), []);

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        onPointerEnter={preload}
        onFocus={preload}
        onClick={() => setOpen((v) => !v)}
        disabled={disabled}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-label="Timed message"
        title="Timed message"
        className={cn(ROW_ICON, open ? "text-[var(--inf-accent-text,var(--color-accent))]" : "text-fg-dim hover:text-fg")}
      >
        <AlarmClock aria-hidden className={MP.composer.buttonRowIcon} />
      </button>
      {open && mod && (
        <mod.TimedMessagePanel {...props} id={id} ours={MP.ours.TimedMessagePopover} onClose={() => setOpen(false)} />
      )}
    </div>
  );
});
