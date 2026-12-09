"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, type Dispatch } from "react";

import { VaultVideoPreview } from "@/components/chat/VaultVideoPreview";
import { IfButton } from "@/components/ui/infloww";
import { Skeleton } from "@/components/ui/Skeleton";
import { FolderCard, multiFolderIds } from "@/components/vault/VaultAiFoldersModal";
import VaultItemModal from "@/components/vault/VaultItemModal";
import type { Tile } from "@/components/vault/vaultManageActions";
import { patchMirrorItem, useAiFolderPlan, useMirrorItems } from "@/hooks/useVaultCache";
import { errText } from "@/lib/errText";
import type { FanId } from "@/lib/fanId";
import type { VaultMedia } from "@/lib/relayTypes";
import { useManagerControl } from "@/lib/useManagerControl";

import { ControlButton } from "./ControlButton";
import { aiSummary, type AiReading, type VaultAiAction, type VaultAiView } from "./vaultAiView";

const time = (iso: string | null | undefined) => (iso ? Date.parse(iso) : NaN);

export function useVaultAiReadings(accountId: string, folder: FanId | null, grid: readonly VaultMedia[] | undefined) {
  const mirror = useMirrorItems({ accountId, ofFolderId: folder });
  const items = mirror.items as Tile[];
  const seen = new Set(items.map((m) => m.id));
  const byId = new Map(items.flatMap((m): [number, AiReading][] => (m._ai ? [[m.id, m._ai]] : [])));
  const missing = !!grid?.some((m) => !seen.has(m.id));
  const inReach = folder !== null
    || time(items.at(-1)?.createdAt) >= Math.min(...(grid ?? []).map((m) => time(m.createdAt)));
  const deeper = missing && inReach && mirror.hasMore && !mirror.isFetching && !mirror.error;
  const { loadMore } = mirror;
  useEffect(() => {
    if (deeper) loadMore();
  }, [deeper, loadMore]);
  return { byId, error: mirror.error, isFetching: mirror.isFetching, refetch: mirror.refetch };
}

export type VaultAiReadings = ReturnType<typeof useVaultAiReadings>;

export function VaultAiReadingError({ ai }: { ai: VaultAiReadings }) {
  const c = useManagerControl("/vault#ai-reading");
  if (!c || !ai.error || ai.isFetching) return null;
  return (
    <div role="alert" className="relative mb-3 flex flex-wrap items-center gap-2 rounded-md border border-border p-3 text-[13px]" {...c.props}>
      <p className="flex-1 text-err">{`Couldn't load the AI reading: ${errText(ai.error)}`}</p>
      <IfButton onClick={() => void ai.refetch()}>Retry</IfButton>
      {c.note}
    </div>
  );
}

export function TileAi({ ai }: { ai: AiReading }) {
  const c = useManagerControl("/vault#ai-reading");
  if (!c) return null;
  const { text, tags } = aiSummary(ai);
  if (!text && tags.length === 0) return null;
  return (
    <div aria-label="AI reading" className="space-y-1 px-2 pb-2" {...c.props}>
      {text && <p className="line-clamp-2 text-[12px] text-fg">{text}</p>}
      {tags.length > 0 && (
        <ul aria-label="AI tags" className="flex flex-wrap gap-1">
          {tags.slice(0, 3).map((t) => (
            <li key={t} className="rounded bg-bg-elev-2 px-1.5 text-[11px] text-fg-dim">{t}</li>
          ))}
          {tags.length > 3 && <li className="text-[11px] text-fg-dim">{`+${tags.length - 3}`}</li>}
        </ul>
      )}
    </div>
  );
}

export function VaultAiDetails({ accountId, media, ai, view, dispatch }: {
  accountId: string;
  media: readonly VaultMedia[];
  ai: VaultAiReadings;
  view: VaultAiView;
  dispatch: Dispatch<VaultAiAction>;
}) {
  const qc = useQueryClient();
  const c = useManagerControl("/vault#ai-details");
  const tiles = media.flatMap((m): Tile[] => {
    const r = ai.byId.get(m.id);
    return r ? [{ ...m, _ai: r }] : [];
  });
  const i = tiles.findIndex((t) => t.id === view.open);
  if (!c || i < 0) return null;
  const tile = tiles[i];
  return (
    <>
      <VaultItemModal
        media={tile}
        accountId={accountId}
        prev={tiles[i - 1] ?? null}
        next={tiles[i + 1] ?? null}
        onStep={(t) => dispatch({ type: "open", id: t.id })}
        onClose={() => dispatch({ type: "close" })}
        onEscape={() => dispatch({ type: "escape" })}
        keysOff={view.playing}
        onExpand={() => dispatch({ type: "expand" })}
        onSaved={(item) => void patchMirrorItem(qc, accountId, tile.id, item)}
        describeSlot={null}
        control="/vault#ai-details"
      />
      {view.playing && (
        <VaultVideoPreview media={tile} accountId={accountId} control="/vault#ai-details"
          onClose={() => dispatch({ type: "closePlayer" })} />
      )}
    </>
  );
}

export function VaultAiFolders({ id, accountId }: { id: string; accountId: string }) {
  const c = useManagerControl("/vault#ai-folders");
  const plan = useAiFolderPlan(accountId, {}, true);
  const folders = plan.data?.folders ?? [];
  const multi = multiFolderIds(folders);
  if (!c) return null;
  const s = plan.data?.summary;
  return (
    <section id={id} aria-label="AI folders" className="relative mb-4 space-y-3 rounded-md border border-border p-3" {...c.props}>
      <header className="flex flex-wrap items-center gap-2">
        <h2 className="text-[14px] font-semibold text-fg">AI folders</h2>
        {s && <span className="text-[12px] text-fg-dim">{`${s.folders} folders · ${s.unique_media} media`}</span>}
        <span className="ml-auto">
          <ControlButton id="/vault#ai-folders-apply">Create on Fanvue</ControlButton>
        </span>
      </header>
      {plan.isPending || (plan.isError && plan.isFetching) ? (
        <div role="status" aria-label="Loading AI folders" className="space-y-2">
          <Skeleton className="h-4 w-1/2" />
          <Skeleton className="h-16 w-full" />
        </div>
      ) : plan.isError ? (
        <div role="alert" className="flex flex-wrap items-center gap-2 text-[13px]">
          <p className="flex-1 text-err">{`Couldn't load the AI folders: ${errText(plan.error)}`}</p>
          <IfButton onClick={() => void plan.refetch()}>Retry</IfButton>
        </div>
      ) : folders.length === 0 ? (
        <p className="text-[13px] text-fg-dim">Nothing to group yet: the vault needs to be collected and described first.</p>
      ) : (
        folders.map((f) => <FolderCard key={f.name} accountId={accountId} folder={f} multi={multi} />)
      )}
      {c.note}
    </section>
  );
}
