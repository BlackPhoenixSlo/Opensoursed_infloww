"use client";

import type { ReactNode } from "react";

import { EmptyState, IfButton } from "@/components/ui/infloww";
import { Skeleton } from "@/components/ui/Skeleton";
import { refusalGrey } from "@/lib/fanvueControls";
import { useManagerControl } from "@/lib/useManagerControl";

import { fanvueReadState } from "./fanvueReadState";

export type FrameQuery<D> = {
  data: D | undefined;
  error: unknown;
  isPending: boolean;
  isError: boolean;
  isFetching: boolean;
  refetch: () => Promise<unknown>;
};

type EmptyPair<D> = { isEmpty: (d: D) => boolean; empty: string } | { isEmpty?: never; empty?: never };

export function ReadFrame<D>({ query, isEmpty, empty, failed, skeleton, children }: EmptyPair<D> & {
  query: FrameQuery<D>;
  failed: string;
  skeleton?: ReactNode;
  children: (d: D) => ReactNode;
}) {
  const retry = useManagerControl("shell#retry");
  const st = fanvueReadState(
    { isPending: query.isPending || (query.isError && query.isFetching), error: query.error, data: query.data },
    isEmpty,
  );
  switch (st.kind) {
    case "loading":
      return skeleton ?? (
        <div className="mt-4 space-y-2">
          <Skeleton className="h-4 w-1/2" />
          <Skeleton className="h-4 w-1/3" />
        </div>
      );
    case "empty":
      return empty === undefined ? null : <EmptyState size="sm" text={empty} />;
    case "failed":
      return (
        <EmptyState size="sm" kind="error" text={failed} action={retry && (
          <span className="relative inline-flex">
            <IfButton variant="primary" onClick={() => void query.refetch()} {...retry.props}>Retry</IfButton>
            {retry.note}
          </span>
        )} />
      );
    case "lacks":
    case "not_wired": {
      const g = refusalGrey(st)!;
      return (
        <div aria-disabled="true" title={g.text} data-oi-reason={g.reason}
          className="mt-4 rounded-md border border-dashed border-border px-4 py-6 text-center text-[14px] text-fg-dim opacity-60">
          <p>{g.text}</p>
        </div>
      );
    }
    case "reauth":
      return null;
    case "ready":
      return <>{children(st.data)}</>;
  }
}
