import { IfButton, IfCard } from "@/components/ui/infloww";

import { handleChips } from "./leakIdentityForm";
import type { IdentityStart } from "./IdentityForm";

export const HANDLES_EMPTY = "Add Instagram, X, stage names or other tag ids (TikTok, Reddit, Fansly) to find more Leaks";

export function OtherHandles({ identity, canWrite, onAdd }: { identity: IdentityStart; canWrite: boolean; onAdd: () => void }) {
  const chips = handleChips(identity);
  return (
    <IfCard aria-label="Other handles" title="Other handles" className="min-w-0 max-md:px-4"
      extra={canWrite && chips.length > 0 && <IfButton variant="link" onClick={onAdd}>Edit handles</IfButton>}>
      {chips.length ? (
        <ul className="mt-3 flex flex-wrap gap-2">
          {chips.map((c) => (
            <li key={c.key} data-handle={c.key}
              className="inline-flex h-[26px] max-w-full items-center truncate rounded-full bg-bg-elev-2 px-3 text-[14px] text-fg">
              {c.label}
            </li>
          ))}
        </ul>
      ) : (
        <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-2">
          <p className="min-w-0 text-[14px] text-fg-dim">{HANDLES_EMPTY}</p>
          {canWrite && <IfButton className="max-md:h-10 max-md:w-full" onClick={onAdd}>Add handles</IfButton>}
        </div>
      )}
    </IfCard>
  );
}
