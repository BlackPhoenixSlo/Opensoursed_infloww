"use client";


import { Check } from "lucide-react";

import { IfModal } from "@/components/ui/infloww";
import { useInflowwPalette } from "@/components/chat/InflowwPalette";
import { fmtPrice } from "@/lib/format";
import type { Catalog } from "@/lib/training";
import { cn } from "@/lib/utils";
import { canSendPicker, pickerCents, type Action, type ChatState } from "../trainingChatState";

const FIELD = "h-9 w-full rounded-md border border-border bg-bg px-3 text-sm text-fg placeholder:text-muted focus:outline-none focus:border-accent";

export function PpvSheet({ state, dispatch, catalog, onSend }: {
  state: ChatState;
  dispatch: (a: Action) => void;
  catalog: Catalog;
  onSend: () => void;
}) {
  const palette = useInflowwPalette();
  const p = state.picker!;
  const cents = pickerCents(p);
  const close = () => dispatch({ type: "closePicker" });
  return (
    <IfModal title="Practice Vault" width={680} onClose={close}
      footer={(
        <div style={palette} className="flex items-center justify-end gap-2">
          <button type="button" onClick={close} disabled={p.sending}
            className="h-8 rounded-full px-4 text-sm text-fg-dim hover:text-fg hover:bg-bg-elev-1">Cancel</button>
          <button type="button" onClick={onSend} disabled={!canSendPicker(p) || state.inFlight > 0}
            className="h-8 rounded-full bg-accent px-4.75 text-sm text-white hover:bg-accent-hover disabled:bg-bg-elev-2 disabled:text-fg-dim disabled:cursor-not-allowed">
            {cents ? `Send PPV ${fmtPrice(cents)}` : "Send Free"}
          </button>
        </div>
      )}>
      <div style={palette} className="flex flex-col gap-4 text-sm text-fg">
        <p className="text-fg-dim">
          Choose what to send. Set a price to lock it, or leave it at 0 to send it free.
          {p.media.length > 1 && <strong className="ml-1 text-fg">Bundle of {p.media.length} pieces, one price.</strong>}
        </p>
        <ul aria-label="Practice vault" className="grid grid-cols-3 gap-2 sm:grid-cols-4">
          {catalog.vault.map((v) => {
            const on = p.media.includes(v.id);
            return (
              <li key={v.id}>
                <button type="button" aria-pressed={on} disabled={p.sending} onClick={() => dispatch({ type: "toggleMedia", id: v.id })}
                  className={cn("relative block w-full overflow-hidden rounded-lg border text-left",
                    on ? "border-accent ring-2 ring-accent" : "border-border hover:border-border-light")}>
                  {/* eslint-disable-next-line @next/next/no-img-element -- static practice thumbs */}
                  <img src={v.thumb} alt="" className="aspect-square w-full object-cover" />
                  <span aria-hidden className={cn("absolute right-1.5 top-1.5 grid size-5 place-items-center rounded-full border",
                    on ? "border-accent bg-accent text-white" : "border-white/70 bg-black/30")}>
                    {on && <Check className="size-3" />}
                  </span>
                  <span className="block px-2 py-1.5 text-xs font-semibold">
                    {v.label}<span className="ml-1 font-normal text-fg-dim">{v.kind}</span>
                  </span>
                  {v.note && <span className="block px-2 pb-1.5 text-[11px] text-fg-dim">{v.note}</span>}
                </button>
              </li>
            );
          })}
        </ul>
        <div className="grid grid-cols-[140px_1fr] gap-3">
          <label className="flex flex-col gap-1">
            <span className="text-xs text-fg-dim">Price</span>
            <span className="relative">
              <span aria-hidden className="absolute left-3 top-1/2 -translate-y-1/2 text-fg-dim">$</span>
              <input aria-label="Price in dollars" inputMode="decimal" placeholder="0" value={p.price} disabled={p.sending}
                onChange={(e) => dispatch({ type: "setPrice", price: e.target.value })} className={cn(FIELD, "pl-6")} />
            </span>
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-fg-dim">Caption</span>
            <input aria-label="Caption" placeholder="Optional" value={p.caption} disabled={p.sending} className={FIELD}
              onChange={(e) => dispatch({ type: "setCaption", caption: e.target.value })} />
          </label>
        </div>
        {cents === null && <p role="alert" className="text-err">Enter 0 to send it free, or a price from $3 to $200.</p>}
        {cents !== null && state.error && <p role="alert" className="text-err">{state.error}</p>}
      </div>
    </IfModal>
  );
}
