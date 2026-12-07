"use client";


import { SwitchTrack } from "@/components/ui/SwitchTrack";
import { useMsgNotifOn } from "@/hooks/useMsgNotif";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";

const G = MP.windowHeader;

export function MsgNotifSwitch({ className }: { className?: string }) {
  const [on, setOn] = useMsgNotifOn();
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label="Message notifications"
      data-testid="mp-msg-notif-switch"
      onClick={() => setOn(!on)}
      title={on
        ? "Msg notif on: each new fan message pops a red-bordered notice top right while this screen is open. Click to turn off."
        : "Msg notif off: click to pop a notice top right for each new fan message while this screen is open."}
      className={cn(G.sfw, "flex flex-col items-center text-fg-dim hover:text-fg", className)}
    >
      <span className={cn(G.sfwLabel, "whitespace-nowrap", on && "text-red-500")}>Msg notif</span>
      <SwitchTrack on={on} />
    </button>
  );
}
