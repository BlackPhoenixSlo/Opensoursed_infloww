"use client";


import { useEffect, useState } from "react";

import LazyClockDialog from "@/components/shifts/LazyClockDialog";
import { serverSkew, useClockSession } from "@/components/shifts/ClockHeartbeat";
import { ClockCheckLine, ClockOutLine } from "@/components/shell/inflowwIcons";
import { HEADER_TILE, HEADER_TILE_ICON } from "@/components/shell/headerTile";
import { preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { clockConfirmMod, clockDialogMod } from "@/components/shell/shellChunks";
import { convertSeconds } from "@/lib/shifts";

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
  const confirmDialog = useLazyModule(clockConfirmMod, confirming);
  const ConfirmDialog = confirmDialog?.default;

  if (!status || !clock.visible) return null;
  const open = status.open;
  const skew = serverSkew(clock.status);

  return (
    <>
      <button
        type="button"
        data-track="clock-btn"
        // Infloww's `HeaderSignButton`: the header tile with `ClockCheckLine`
        // ("Clock in") or `ClockOutLine` ("Clock out" and the time since).
        className={HEADER_TILE}
        disabled={clock.busy}
        onPointerEnter={() => { preloadQuietly(clockConfirmMod); preloadQuietly(clockDialogMod); }}
        onFocus={() => { preloadQuietly(clockConfirmMod); preloadQuietly(clockDialogMod); }}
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
      {clock.picking && <LazyClockDialog onClose={clock.closePicker} />}
      {confirming && ConfirmDialog && (
        <ConfirmDialog
          open={confirming}
          clockedIn={!!open}
          onOpenChange={setConfirming}
          onConfirm={() => { setConfirming(false); void clock.act(); }}
        />
      )}
    </>
  );
}
