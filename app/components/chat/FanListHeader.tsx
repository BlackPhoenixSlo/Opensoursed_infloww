"use client";


import { startTransition, useEffect, useId, useRef, useState, type ComponentProps } from "react";
import { Image as ImageIcon, Plus, Search } from "lucide-react";
import { LazyMassMessageComposer } from "@/components/compose/LazyMassMessageComposer";
import { massMessageComposerMod } from "@/components/compose/massMessageChunk";
import type { FanId } from "@/lib/fanId";
import { useCanOrFallback, useCapability } from "@/hooks/useCan";
import { CAPABILITY_HIDDEN_UNRESOLVED, scopePresentation, type Presentation } from "@/lib/capabilityPresentation";
import { can, scopeCan, type AccountPlatform } from "@/lib/platform";
import type { AccountMeta } from "@/lib/relay";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { useTrailingDebounce } from "@/hooks/useTrailingDebounce";
import { chatGalleryMod } from "./chatChunks";
import { MENU, MENU_ITEM } from "./MenuParts";
import { useFanListMenu } from "./useFanListMenu";

const G = MP.fanList;

const ICON_BUTTON = "grid place-items-center shrink-0 text-fg-dim hover:text-fg hover:bg-bg-elev-1";

type ComposerMode = NonNullable<ComponentProps<typeof LazyMassMessageComposer>["mode"]>;

type NewMenuItem = { label: string } & ({ composer: ComposerMode } | { href: string });

const NEW_MENU_ITEMS: readonly NewMenuItem[] = [
  { label: "Mass message", composer: "standard" },
  { label: "Message online fans", composer: "online" },
  { label: "Post", href: "/of-manager/new-post" },
];

function NewMenu({ massP, online, onCompose }: { massP: Presentation; online: boolean; onCompose: (mode: ComposerMode) => void }) {
  const mass = massP.mode === "show";
  const massOff = massP.mode === "grey" ? massP.reason : undefined;
  const offered = (item: NewMenuItem) => "href" in item || (item.composer === "online" ? online : mass || !!massOff);
  const { open, setOpen, ref, triggerProps, menuProps } = useFanListMenu<HTMLDivElement>();
  const row = (item: NewMenuItem) =>
    "href" in item ? (
      <a key={item.label} href={item.href} target="_blank" rel="noopener" onClick={() => setOpen(false)} className={MENU_ITEM}>
        {item.label}
      </a>
    ) : (
      <button
        key={item.label}
        type="button"
        onPointerEnter={() => { if (mass) preloadQuietly(massMessageComposerMod); }}
        onFocus={() => { if (mass) preloadQuietly(massMessageComposerMod); }}
        onClick={() => { setOpen(false); onCompose(item.composer); }}
        disabled={!mass}
        title={mass ? undefined : massOff}
        className={cn(MENU_ITEM, !mass && "opacity-40 cursor-not-allowed")}
      >
        {item.label}
      </button>
    );
  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        {...triggerProps}
        className={cn(G.iconButton, ICON_BUTTON)}
        aria-label="New"
        title={online ? "New: mass message, message online fans, or post" : mass ? "New: mass message or post" : "New: post"}
      >
        <Plus aria-hidden className={G.iconButtonIcon} />
      </button>
      {open && (
        <section {...menuProps} aria-label="New" className={cn(MENU, MP.ours.FanListHeader.menuPlace)}>
          {NEW_MENU_ITEMS.filter(offered).map(row)}
        </section>
      )}
    </div>
  );
}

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
  const scopedMass = useCapability(creatorId, "mass_message");
  const [firstPlatform, ...restPlatforms] = scopePlatforms;
  const massP = creatorId ? scopedMass
    : accounts.length === 0 && !firstPlatform ? CAPABILITY_HIDDEN_UNRESOLVED
    : scopePresentation(accounts, [firstPlatform ?? "onlyfans", ...restPlatforms], "mass_message");
  const online = massP.mode === "show" && scopePlatforms.every((p) => can(p, "mass_message"));
  const [searchOpen, setSearchOpen] = useState(false);
  const [composer, setComposer] = useState<ComposerMode | null>(null);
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
        <NewMenu massP={massP} online={online} onCompose={setComposer} />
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
      {composer && (
        <LazyMassMessageComposer
          mode={composer}
          forcedAccountId={creatorId ?? undefined}
          onClose={() => setComposer(null)}
        />
      )}
    </>
  );
}
