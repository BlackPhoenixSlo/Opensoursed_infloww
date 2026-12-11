"use client";


import { Settings } from "lucide-react";
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";

import { useCreatorProfiles } from "@/lib/creatorProfiles";
import { onIdle } from "@/lib/idle";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";

const tagManagerMod = lazyModule(() => import("@/components/setup/TagManager"));

export default function TagSettings() {
  const profiles = useCreatorProfiles();
  const [open, setOpen] = useState(false);
  const TagManager = useLazyModule(tagManagerMod, open)?.default;
  useEffect(() => onIdle(() => preloadQuietly(tagManagerMod), 3000), []);
  return (
    <>
      <button
        type="button" aria-label="Tag settings" title={profiles.wired ? "Tag settings" : "not wired"}
        disabled={!profiles.wired} onClick={() => setOpen(true)}
        className="text-fg-dim hover:text-fg disabled:cursor-not-allowed disabled:opacity-50"
      >
        <Settings className="h-4 w-4" aria-hidden />
      </button>
      {/* Portalled: the gear sits in a table head, whose type styles the modal must not take. */}
      {open && TagManager && createPortal(<TagManager onClose={() => setOpen(false)} />, document.body)}
    </>
  );
}
