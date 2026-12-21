"use client";


import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useMutation, useQueryClient, type InfiniteData } from "@tanstack/react-query";
import { Plus } from "lucide-react";

import { IfButton, IfSegmented } from "@/components/ui/infloww";
import { PostCard } from "@/components/messages/PostCard";
import EditPostModal from "@/components/messages/EditPostModal";
import InfiniteListFooter from "@/components/messages/InfiniteListFooter";
import ModelSelect, { usePickedModel } from "@/components/messages/ModelSelect";
import { PostComposer } from "@/components/compose/PostComposer";
import { useMyFeed, type FeedMediaType, type OFPost } from "@/hooks/usePosts";
import { useCapability } from "@/hooks/useCan";
import { refusalOf } from "@/lib/capabilityPresentation";
import { relay } from "@/lib/relay";
import { TableSkeleton } from "@/components/ui/Skeleton";

interface FeedPage {
  posts: OFPost[];
  hasMore: boolean;
  nextCursor: string | null;
}

const TYPES: { key: FeedMediaType; label: string }[] = [
  { key: "all", label: "All" },
  { key: "photo", label: "Photos" },
  { key: "video", label: "Videos" },
];

export default function MyFeedTab() {
  const search = useSearchParams();
  const creator = search?.get("creator") ?? null;
  const { accounts, accountId, setAccountId } = usePickedModel(creator);
  const [type, setType] = useState<FeedMediaType>("all");
  const [newPostOpen, setNewPostOpen] = useState(false);
  const composeFor = useRef(search?.get("compose") === "1" ? creator : null);
  useEffect(() => {
    if (composeFor.current && accountId === composeFor.current) {
      composeFor.current = null;
      setNewPostOpen(true);
    }
  }, [accountId]);
  const [editingPost, setEditingPost] = useState<OFPost | null>(null);
  const postsOff = refusalOf(useCapability(accountId, "posts"));

  const q = useMyFeed(accountId, type);
  const posts = useMemo(
    () => (q.data?.pages ?? []).flatMap((p) => p.posts),
    [q.data],
  );

  const qc = useQueryClient();
  const queryKey = useMemo(() => ["my-feed", accountId, type], [accountId, type]);
  const ctx = { accountId: accountId ?? undefined };

  const patchCache = (postId: number, fn: (p: OFPost) => OFPost) =>
    qc.setQueryData<InfiniteData<FeedPage>>(queryKey, (old) => {
      if (!old) return old;
      return {
        ...old,
        pages: old.pages.map((pg) => ({
          ...pg,
          posts: pg.posts.map((p) => (p.id === postId ? fn(p) : p)),
        })),
      };
    });

  const del = useMutation({
    mutationFn: (postId: number) => relay.delete(`/api/of/v2/posts/${postId}`, ctx),
    onSuccess: (_data, postId) => {
      qc.setQueryData<InfiniteData<FeedPage>>(queryKey, (old) => {
        if (!old) return old;
        return {
          ...old,
          pages: old.pages.map((pg) => ({
            ...pg,
            posts: pg.posts.filter((p) => p.id !== postId),
          })),
        };
      });
    },
  });

  const pin = useMutation({
    mutationFn: (post: OFPost) => {
      const path = `/api/of/v2/posts/${post.id}/pin`;
      return post.isPinned ? relay.delete(path, ctx) : relay.post(path, undefined, ctx);
    },
    onSuccess: (_data, post) => patchCache(post.id, (p) => ({ ...p, isPinned: !post.isPinned })),
  });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3 p-3 bg-panel border border-border rounded-xl">
        <ModelSelect accounts={accounts} value={accountId} onChange={setAccountId} />

        <IfSegmented aria-label="Type" value={type} onChange={setType} className="self-end"
          options={TYPES.map((t) => ({ value: t.key, label: t.label }))} />

        <div className="flex items-center gap-2 self-end ml-auto">
          <IfButton
            onClick={() => q.refetch()}
            disabled={!accountId || q.isFetching}
            className="hidden md:inline-flex"
          >
            {q.isFetching ? "Loading…" : "Refresh"}
          </IfButton>
          <IfButton
            variant="primary" icon={Plus} onClick={() => setNewPostOpen(true)}
            disabled={!!postsOff} title={postsOff ?? undefined}
          >
            New post
          </IfButton>
        </div>
      </div>

      {q.isError && (
        <div className="p-4 text-sm text-err border border-err/30 bg-err/10 rounded-xl">
          Failed to load feed: {(q.error as Error)?.message || "unknown error"}
        </div>
      )}

      {(del.isError || pin.isError) && (
        <div className="p-3 text-sm text-err border border-err/30 bg-err/10 rounded-xl">
          {del.isError
            ? `Delete failed: ${(del.error as Error)?.message || "unknown error"}`
            : `Pin failed: ${(pin.error as Error)?.message || "unknown error"}`}
        </div>
      )}

      {!accountId ? (
        <div className="p-8 text-center text-sm text-fg-dim border border-border rounded-xl bg-panel">
          Pick a model to see their profile feed.
        </div>
      ) : q.isPending ? (
        <TableSkeleton rows={6} className="m-4" />
      ) : posts.length === 0 ? (
        <div className="p-8 text-center text-sm text-fg-dim border border-border rounded-xl bg-panel">
          No posts on this profile yet.
        </div>
      ) : (
        <div className="space-y-3">
          {posts.map((p) => (
            <PostCard
              key={p.id}
              post={p}
              accountId={accountId}
              onDelete={(id) => del.mutate(id)}
              deleting={del.isPending && del.variables === p.id}
              onEdit={(post) => setEditingPost(post)}
              editOff={postsOff}
              onTogglePin={(post) => pin.mutate(post)}
              pinning={pin.isPending && pin.variables?.id === p.id}
            />
          ))}

          <InfiniteListFooter
            hasNextPage={q.hasNextPage}
            isFetchingNextPage={q.isFetchingNextPage}
            fetchNextPage={q.fetchNextPage}
            isError={q.isError}
            endLabel="end of feed"
          />
        </div>
      )}

      {newPostOpen && (
        <PostComposer
          open={newPostOpen}
          onClose={() => setNewPostOpen(false)}
          onSuccess={() => q.refetch()}
          defaultAccountId={accountId}
        />
      )}

      {editingPost && accountId && (
        <EditPostModal
          post={editingPost}
          accountId={accountId}
          onClose={() => setEditingPost(null)}
          onSaved={(patch) =>
            patchCache(editingPost.id, (p) => ({
              ...p,
              rawText: patch.text,
              text: patch.text,
              price: patch.price,
            }))
          }
        />
      )}
    </div>
  );
}
