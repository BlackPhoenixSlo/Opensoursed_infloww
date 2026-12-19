"use client";


import { startTransition, useEffect, useId, useRef, useState } from "react";
import { Image as ImageIcon, Search } from "lucide-react";
import { CreateMessageButton } from "@/components/shell/HeaderCreate";
import type { FanId } from "@/lib/fanId";
import { useCanOrFallback } from "@/hooks/useCan";
import { scopeCan, type AccountPlatform } from "@/lib/platform";
import type { AccountMeta } from "@/lib/relay";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { useLazyModule } from "@/lib/lazyModule";
import { useTrailingDebounce } from "@/hooks/useTrailingDebounce";
import { chatGalleryMod } from "./chatChunks";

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
        onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}
        className="w-full bg-bg border border-border rounded-md px-3 py-2.5 text-base md:px-2 md:py-1.5 md:text-xs placeholder:text-muted focus:outline-none focus:border-accent"
      />
    </div>
  );
}

export function FanListHeader({
  title, creatorId, scopePlatforms, accounts, query, debounceMs, onQueryChange, galleryFan,
}: {
  title: string;
  creatorId: string | null;
  scopePlatforms: readonly AccountPlatform[];
  accounts: readonly Pick<AccountMeta, "platform" | "live_check">[];
  query: string;
  debounceMs: number;
  onQueryChange: (next: string) => void;
  galleryFan: { accountId: string; fanId: FanId } | null;
}) {
  const [galleryFor, setGalleryFor] = useState<typeof galleryFan>(null);
  const scoped = galleryFan?.accountId ?? creatorId;
  const scopedGallery = useCanOrFallback(scoped, "chat_media");
  const showGallery = scoped ? scopedGallery : scopeCan(accounts, scopePlatforms, "chat_media");
  const chatGallery = useLazyModule(chatGalleryMod, Boolean(galleryFor && showGallery));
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
        {showGallery && (
          <button
            type="button"
            onClick={() => setGalleryFor(galleryFan)}
            disabled={galleryFan === null}
            aria-haspopup="dialog"
            title={galleryFan ? "Chat gallery" : "Open a conversation to browse its media"}
            className={cn(G.gallery, ICON_BUTTON, "disabled:opacity-50 disabled:cursor-not-allowed")}
            aria-label="Gallery"
          >
            <ImageIcon aria-hidden className={G.iconButtonIcon} />
          </button>
        )}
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
      {galleryFor && showGallery && chatGallery && (
        <chatGallery.ChatGallery accountId={galleryFor.accountId} fanId={galleryFor.fanId} onClose={() => setGalleryFor(null)} />
      )}
    </>
  );
}
