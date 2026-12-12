"use client";


import { SwitchTrack } from "@/components/ui/SwitchTrack";
import { useMsgNotifOn } from "@/hooks/useMsgNotif";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";

const G = MP.windowHeader;
const O = MP.ours.WindowHeader;

export function MsgNotifSwitch({ className, inline = false }: { className?: string; inline?: boolean }) {
  const [on, setOn] = useMsgNotifOn();
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label="Pop notifications"
      data-testid="mp-msg-notif-switch"
      onClick={() => setOn(!on)}
      title={on
        ? "PopNotif on: each new fan message, sale, tip and new subscriber pops a red-bordered notice top right while this screen is open. Click to turn off."
        : "PopNotif off: click to pop a notice top right for each new fan message, sale, tip and new subscriber while this screen is open."}
      className={cn(G.sfw, "flex items-center text-fg-dim hover:text-fg", inline ? cn(O.switchInline, "justify-between") : "flex-col", className)}
    >
      <span className={cn(G.sfwLabel, "whitespace-nowrap", on && "text-red-500")}>{inline ? "Pop" : "PopNotif"}</span>
      <SwitchTrack on={on} />
    </button>
  );
}
