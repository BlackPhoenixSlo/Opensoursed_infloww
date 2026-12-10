"use client";

import { useEffect, useMemo, useState } from "react";

import { EMOJI_LIST, QUICK_EMOJIS } from "./emojiData";
import { buildQuickRow, loadRecents, pushRecent, subscribeRecents } from "./emojiRecents";

export { EMOJI_LIST, QUICK_EMOJIS };

export function EmojiQuickRow({
  onInsert, disabled, slots = 8,
}: { onInsert: (e: string) => void; disabled?: boolean; slots?: number }) {
  const [recents, setRecents] = useState<string[]>([]);

  useEffect(() => {
    setRecents(loadRecents());
    return subscribeRecents(() => setRecents(loadRecents()));
  }, []);

  const row = useMemo(() => buildQuickRow(recents, slots), [recents, slots]);

  const quickBtn = (size: string) => function QuickBtn(e: string) {
    return (
      <button
        key={e}
        type="button"
        disabled={disabled}
        onClick={() => { pushRecent(e); onInsert(e); }}
        title={`Insert ${e}`}
        className={`${size} grid place-items-center rounded-md hover:bg-bg-elev-1 disabled:opacity-40 text-base`}
      >
        {e}
      </button>
    );
  };

  return (
    <>
      <div className="hidden md:flex gap-1">{row.map(quickBtn("w-7 h-7"))}</div>
      <div className="md:hidden flex gap-1">{row.slice(0, 5).map(quickBtn("w-10 h-10"))}</div>
    </>
  );
}
