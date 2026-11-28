"use client";

import { IfButton, IfModal } from "@/components/ui/infloww";

export const PREVIEW_LINE = "Google previews are automated search matches. They can be explicit or show someone else. "
  + "They stay blurred until you click one, and this app keeps no copy.";

const seenKey = (who: string, previews: boolean) => `chatterly:leak_disclaimer_seen:${previews ? "v2:" : ""}${who}`;

function seen(key: string): boolean {
  try {
    return window.localStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

export const disclaimerSeen = (who: string, previews: boolean) =>
  seen(seenKey(who, previews)) || (!previews && seen(seenKey(who, true)));

export function markDisclaimerSeen(who: string, previews: boolean) {
  try {
    window.localStorage.setItem(seenKey(who, previews), "1");
  } catch {}
}

const SOURCES = ["Google", "Mega", "Pirate sites"];

export function LeakDisclaimer({ previews, onClose }: { previews: boolean; onClose: () => void }) {
  return (
    <IfModal title="Before you read these results" width={416} onClose={onClose} maskClosable
      footer={<IfButton variant="primary" onClick={onClose}>Got it</IfButton>}>
      <ul aria-label="Sources" className="mb-3 flex flex-wrap gap-2">
        {SOURCES.map((s) => <li key={s} className="rounded-[4px] bg-bg-elev-2 px-2 py-1 text-[13px] text-fg-dim">{s}</li>)}
      </ul>
      <p>These Leaks are found automatically by bots searching Google, Mega and pirate sites. Some results may be wrong.</p>
      <p className="mt-2">Before any removal starts, the Removal team personally checks that every Leak is correct.</p>
      {previews && <p className="mt-2">{PREVIEW_LINE}</p>}
    </IfModal>
  );
}
