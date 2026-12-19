"use client";

import { useState } from "react";
import { Plus } from "lucide-react";

import { HEADER_TILE, HEADER_TILE_ICON } from "@/components/shell/headerTile";
import { useGrantedPages } from "@/components/shell/useGrantedPages";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import type { AccountPlatform } from "@/lib/platform";
import type { AccountMeta } from "@/lib/relay";

const popUpMod = lazyModule(() => import("./HeaderCreatePopUp"));

export function CreateMessageButton({
  accountId = null,
  accounts,
  scopePlatforms,
  className = HEADER_TILE,
  iconClassName = HEADER_TILE_ICON,
}: {
  accountId?: string | null;
  accounts?: readonly Pick<AccountMeta, "platform" | "live_check">[];
  scopePlatforms?: readonly AccountPlatform[];
  className?: string;
  iconClassName?: string;
} = {}) {
  const [open, setOpen] = useState(false);
  const [used, setUsed] = useState(false);
  const mod = useLazyModule(popUpMod, used);
  return (
    <>
      <button
        type="button"
        data-track="header-create"
        className={className}
        title="Create message"
        aria-label="Create message"
        aria-haspopup="dialog"
        aria-expanded={open}
        onPointerEnter={() => preloadQuietly(popUpMod)}
        onFocus={() => preloadQuietly(popUpMod)}
        onClick={() => { setUsed(true); setOpen(true); }}
      >
        <Plus aria-hidden className={iconClassName} />
      </button>
      {used && mod && (
        <mod.HeaderCreatePopUp
          open={open}
          accountId={accountId}
          accounts={accounts}
          scopePlatforms={scopePlatforms}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}

export function HeaderCreate() {
  const granted = useGrantedPages();
  if (granted !== null && !granted.has("/growth/smart-messages")) return null;
  return <CreateMessageButton />;
}
