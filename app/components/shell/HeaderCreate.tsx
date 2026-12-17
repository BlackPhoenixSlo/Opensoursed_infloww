"use client";

import { useState } from "react";
import { Plus } from "lucide-react";

import { HEADER_TILE, HEADER_TILE_ICON } from "@/components/shell/headerTile";
import { useGrantedPages } from "@/components/shell/useGrantedPages";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";

const popUpMod = lazyModule(() => import("./HeaderCreatePopUp"));

export function HeaderCreate() {
  const [open, setOpen] = useState(false);
  const [used, setUsed] = useState(false);
  const mod = useLazyModule(popUpMod, used);
  const granted = useGrantedPages();
  if (granted !== null && !granted.has("/growth/smart-messages")) return null;
  return (
    <>
      <button
        type="button"
        data-track="header-create"
        className={HEADER_TILE}
        title="Create message"
        aria-label="Create message"
        aria-haspopup="dialog"
        aria-expanded={open}
        onPointerEnter={() => preloadQuietly(popUpMod)}
        onFocus={() => preloadQuietly(popUpMod)}
        onClick={() => { setUsed(true); setOpen(true); }}
      >
        <Plus aria-hidden className={HEADER_TILE_ICON} />
      </button>
      {used && mod && <mod.HeaderCreatePopUp open={open} onClose={() => setOpen(false)} />}
    </>
  );
}
