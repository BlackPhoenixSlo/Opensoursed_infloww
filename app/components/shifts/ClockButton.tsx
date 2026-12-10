"use client";


import * as Dialog from "@radix-ui/react-dialog";
import { useEffect, useState } from "react";

import ClockDialog from "@/components/shifts/ClockDialog";
import { serverSkew, useClockSession } from "@/components/shifts/ClockHeartbeat";
import { ClockCheckLine, ClockOutLine } from "@/components/shell/inflowwIcons";
import { HEADER_TILE, HEADER_TILE_ICON } from "@/components/shell/headerTile";
import { IfButton } from "@/components/ui/infloww";
import { IF_MODAL_BOX, IF_MODAL_MASK } from "@/components/ui/ifModal";
import { CLOCK_TEXT, convertSeconds } from "@/lib/shifts";

const TICK_MS = 30_000;

function Elapsed({ since, skew }: { since: string; skew: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), TICK_MS);
    return () => window.clearInterval(id);
  }, []);
  return (
    <span className="opacity-[.62] tabular-nums">
      {convertSeconds((now + skew - new Date(since).getTime()) / 1000)}
    </span>
  );
}

export default function ClockButton() {
  const clock = useClockSession();
  const status = clock.status.data;
  const [confirming, setConfirming] = useState(false);

  if (!status || !clock.visible) return null;
  const open = status.open;
  const skew = serverSkew(clock.status);

  return (
    <>
      <button
        type="button"
        // Infloww's `HeaderSignButton`: the header tile with `ClockCheckLine`
        // ("Clock in") or `ClockOutLine` ("Clock out" and the time since).
        className={HEADER_TILE}
        disabled={clock.busy}
        onClick={() => (clock.picks ? void clock.act() : setConfirming(true))}
      >
        {open ? <ClockOutLine aria-hidden className={HEADER_TILE_ICON} /> : <ClockCheckLine aria-hidden className={HEADER_TILE_ICON} />}
        {open ? (
          <>
            <span>{clock.label}</span>
            <span className="hidden sm:inline"><Elapsed since={open.in_utc} skew={skew} /></span>
          </>
        ) : clock.label}
      </button>
      {clock.picking && <ClockDialog onClose={clock.closePicker} />}
      <Dialog.Root open={confirming} onOpenChange={setConfirming}>
        <Dialog.Portal>
          <Dialog.Overlay className={`fixed inset-0 z-40 ${IF_MODAL_MASK}`} />
          <Dialog.Content
            aria-describedby={undefined}
            className={`fixed left-1/2 top-1/2 z-50 w-[416px] max-w-[calc(100vw-32px)] -translate-x-1/2 -translate-y-1/2 space-y-6 px-6 pb-5 pt-[22px] ${IF_MODAL_BOX}`}
          >
            <Dialog.Title className="text-[14px] font-normal">
              {open ? CLOCK_TEXT.confirmOut : CLOCK_TEXT.confirmIn}
            </Dialog.Title>
            <div className="flex justify-end gap-2">
              <Dialog.Close asChild>
                <IfButton>Cancel</IfButton>
              </Dialog.Close>
              <IfButton variant="primary" onClick={() => { setConfirming(false); void clock.act(); }}>
                Yes
              </IfButton>
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}
