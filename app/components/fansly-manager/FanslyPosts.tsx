"use client";

import { PostCard } from "@/components/messages/PostCard";
import { EmptyState, IfCard } from "@/components/ui/infloww";
import { TableSkeleton } from "@/components/ui/Skeleton";
import { usePosts } from "@/hooks/usePosts";

export function FanslyPosts({ accountId }: { accountId: string }) {
  const q = usePosts(accountId);
  const posts = q.data?.pages[0]?.posts ?? [];
  return (
    <IfCard title="Latest posts" className="max-w-3xl">
      {q.isError ? (
        <EmptyState kind="error" size="sm" text="Could not load posts." onRetry={() => void q.refetch()} />
      ) : q.isPending ? (
        <TableSkeleton rows={3} className="mt-4" />
      ) : posts.length === 0 ? (
        <EmptyState size="sm" text="No posts yet" />
      ) : (
        <div className="mt-4 space-y-3">
          {posts.map((p) => <PostCard key={p.id} post={p} accountId={accountId} />)}
        </div>
      )}
    </IfCard>
  );
}
