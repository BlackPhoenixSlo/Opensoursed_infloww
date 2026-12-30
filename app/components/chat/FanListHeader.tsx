"use client";


import { memo, startTransition, useEffect, useId, useRef, useState } from "react";
import { Search } from "lucide-react";
import { CreateMessageButton } from "@/components/shell/HeaderCreate";
import type { AccountPlatform } from "@/lib/platform";
import type { AccountMeta } from "@/lib/relay";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { useTrailingDebounce } from "@/hooks/useTrailingDebounce";

const G = MP.fanList;

const ICON_BUTTON = "grid place-items-center shrink-0 text-fg-dim hover:text-fg hover:bg-bg-elev-1";

function FanSearchBox({
  id,
  initialQuery,
  debounceMs,
  onCommit,
  onClose,
}: {
  id: string;
  initialQuery: string;
  debounceMs: number;
  onCommit: (next: string) => void;
  onClose: () => void;
}) {
  const [draft, setDraft] = useState(initialQuery);
  const settled = useTrailingDebounce(draft.trim(), debounceMs, (q) => !q);
  useEffect(() => {
    startTransition(() => onCommit(settled));
  }, [settled, onCommit]);
  const handleChange = (value: string) => {
    if (value === "") {
      onClose();
      return;
    }
    setDraft(value);
  };
  return (
    <div id={id} className="px-4 pb-3">
      <input
        type="text"
        data-track="fan-search"
        autoFocus
        placeholder="Search…"
        value={draft}
        onChange={(e) => handleChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Escape" && !e.defaultPrevented) {
            e.preventDefault();
            e.stopPropagation();
            onClose();
          }
        }}
        className="w-full bg-bg border border-border rounded-md px-3 py-2.5 text-base md:px-2 md:py-1.5 md:text-xs placeholder:text-muted focus:outline-none focus:border-accent"
      />
    </div>
  );
}

export const FanListHeader = memo(function FanListHeader({
  title, creatorId, scopePlatforms, accounts, query, debounceMs, onQueryChange,
}: {
  title: string;
  creatorId: string | null;
  scopePlatforms: readonly AccountPlatform[];
  accounts: readonly Pick<AccountMeta, "platform" | "live_check">[];
  query: string;
  debounceMs: number;
  onQueryChange: (next: string) => void;
}) {
  const [searchOpen, setSearchOpen] = useState(false);
  const searchButtonRef = useRef<HTMLButtonElement | null>(null);
  const searchRowId = useId();
  const closeSearch = () => {
    setSearchOpen(false);
    startTransition(() => onQueryChange(""));
    searchButtonRef.current?.focus();
  };
  return (
    <>
      <div role="group" aria-label="Fan List header" className={cn(G.head, "flex items-center border-[var(--inf-rule,var(--color-border))]")}>
        <h2 className={cn(G.title, "flex-1 min-w-0 truncate")}>{title}</h2>
        <button
          ref={searchButtonRef}
          type="button"
          data-track="fan-search"
          onClick={() => (searchOpen ? closeSearch() : setSearchOpen(true))}
          className={cn(G.iconButton, ICON_BUTTON)}
          aria-label="Search"
          title={searchOpen ? "Close search" : "Search chats by fan name or username"}
          aria-expanded={searchOpen}
          aria-controls={searchOpen ? searchRowId : undefined}
        >
          <Search aria-hidden className={G.iconButtonIcon} />
        </button>
        <CreateMessageButton
          accountId={creatorId}
          accounts={accounts}
          scopePlatforms={scopePlatforms}
          className={cn(G.iconButton, ICON_BUTTON)}
          iconClassName={G.iconButtonIcon}
        />
      </div>
      {searchOpen && (
        <FanSearchBox
          id={searchRowId}
          initialQuery={query}
          debounceMs={debounceMs}
          onCommit={onQueryChange}
          onClose={closeSearch}
        />
      )}
    </>
  );
});
