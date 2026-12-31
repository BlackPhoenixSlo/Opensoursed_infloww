"use client";


import {
  QueryClient,
  QueryClientProvider,
  IsRestoringProvider,
  type DefaultError,
  type DefaultedQueryObserverOptions,
  type QueryKey,
  type QueryObserverOptions,
} from "@tanstack/react-query";
import { ReactQueryDevtools } from "@tanstack/react-query-devtools";
import { useEffect, useMemo, useState } from "react";

import { UserProvider } from "@/contexts/UserContext";
import { ChatterProvider } from "@/contexts/ChatterContext";
import { EmployeeProvider } from "@/contexts/EmployeeContext";
import { ScopeProvider, useDropWatcherScope } from "@/contexts/ScopeContext";
import { useWatcherAccounts } from "@/hooks/useAccounts";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { installGlobalErrorHandlers } from "@/lib/errorReporter";
import { installFrameNotify } from "@/lib/frameNotify";
import { perfBoot } from "@/lib/perfLog";
import { watchSendPath } from "@/lib/sendPerf";
import { registerImageSW } from "@/lib/registerImageSW";
import { invalidateForBootCause } from "@/lib/reloadCause";
import { inNativeShell, install as installNativeShell, leaveTarget, navigateToServer } from "@/lib/nativeShell";
import { leaveServer, listenNotificationClicks } from "@/lib/webPush";
import { KeyedQueryCache } from "@/lib/keyedQueryCache";
import { createIdbPersister, LEGACY_LOCALSTORAGE_KEY, persistQueryClientLazily } from "@/lib/rqPersister";
import { attachRqBounds } from "@/lib/rqBounds";
import { onScreenRefreshed } from "@/lib/screenBundle";
import { PER_QUERY_MAX_IDLE_MS, shouldPersistKey, snapshotOptions } from "@/lib/persistPolicy";
import { STALE_CELL_GEN_EVENT, chatListRetry, queryRetry, threadRetryDelay } from "@/lib/relay";

// Bump when the persisted cache shape changes, else old snapshots render as garbage.
const CACHE_BUSTER = "v3.6";
const PERSIST_MAX_AGE = 24 * 60 * 60 * 1000;
const LAST_GOOD_GC_MS = 12 * 60 * 60 * 1000;
const DEFAULT_GC_MS = 15 * 60 * 1000;
const GC_SWEEP_MS = 60_000;

const SWEEP_TTL = Symbol("sweepGcTime");
type SweptOpt<T> = T & { [SWEEP_TTL]?: number };
type SweepCtrl = { usedAt: (q: { queryHash: string; state: { dataUpdatedAt: number } }) => number; setPaused: (p: boolean) => void };
const sweepControls = new WeakMap<QueryClient, SweepCtrl>();

export function effectiveGcTime(qc: QueryClient, queryKey: readonly unknown[]): number {
  const opts = qc.defaultQueryOptions({ queryKey }) as SweptOpt<{ gcTime?: number }>;
  return opts[SWEEP_TTL] ?? opts.gcTime ?? DEFAULT_GC_MS;
}

class SweptQueryClient extends QueryClient {
  override defaultQueryOptions<T = unknown, E = DefaultError, D = T, QD = T, K extends QueryKey = QueryKey, P = never>(
    options: QueryObserverOptions<T, E, D, QD, K, P> | DefaultedQueryObserverOptions<T, E, D, QD, K>,
  ): DefaultedQueryObserverOptions<T, E, D, QD, K> {
    const r = super.defaultQueryOptions(options) as SweptOpt<DefaultedQueryObserverOptions<T, E, D, QD, K>>;
    if (SWEEP_TTL in r) return r;
    const gc = r.gcTime;
    if (typeof gc === "number" && Number.isFinite(gc) && gc > 0) return Object.assign({ ...r, gcTime: Infinity }, { [SWEEP_TTL]: gc });
    return gc === Infinity ? Object.assign({ ...r }, { [SWEEP_TTL]: Infinity }) : r;
  }
}

function attachGcSweep(qc: QueryClient): SweepCtrl {
  const cache = qc.getQueryCache();
  const lastUsed = new Map<string, number>();
  const ttlByHash = new Map<string, number>();
  const addedAt = new Map<string, number>();
  let timer: ReturnType<typeof setTimeout> | null = null;
  let paused = false;
  const finite = new Set<string>();
  const disarm = () => { if (timer !== null) { clearTimeout(timer); timer = null; } };
  const arm = () => { if (!paused && timer === null && finite.size > 0) timer = setTimeout(sweep, GC_SWEEP_MS); };
  const sweep = () => {
    timer = null;
    if (paused) return;
    const now = Date.now();
    for (const q of cache.getAll()) {
      if (q.getObserversCount() > 0 || q.state.fetchStatus !== "idle") continue;
      const ttl = ttlByHash.get(q.queryHash) ?? DEFAULT_GC_MS;
      if (Number.isFinite(ttl) && now - Math.max(lastUsed.get(q.queryHash) ?? 0, addedAt.get(q.queryHash) ?? 0) >= ttl) cache.remove(q);
    }
    arm();
  };
  cache.subscribe((ev) => {
    const hash = ev.query.queryHash;
    const live = cache.get(hash);
    if (ev.type === "removed") {
      if (live) return;
      lastUsed.delete(hash);
      ttlByHash.delete(hash);
      addedAt.delete(hash);
      finite.delete(hash);
      if (finite.size === 0) disarm();
      return;
    }
    if (live !== ev.query) return;
    if (ev.type === "added") addedAt.set(hash, Date.now());
    const next = (ev.query.options as SweptOpt<typeof ev.query.options>)[SWEEP_TTL];
    if (typeof next === "number" && next > (ttlByHash.get(hash) ?? -1)) ttlByHash.set(hash, next);
    if (ttlByHash.get(hash) === Infinity) finite.delete(hash);
    else finite.add(hash);
    if (ev.type === "observerAdded" || ev.type === "observerRemoved" || ev.type === "updated"
      || (ev.type === "added" && ev.query.state.dataUpdatedAt === 0)) lastUsed.set(hash, Date.now());
    if (finite.size === 0) disarm();
    else arm();
  });
  return { usedAt: (q) => lastUsed.get(q.queryHash) ?? q.state.dataUpdatedAt, setPaused: (p) => { paused = p; if (p) disarm(); else arm(); } };
}

function DropWatcherScope() {
  const watchers = useWatcherAccounts();
  const ids = useMemo(() => watchers.map((w) => w.id), [watchers]);
  useDropWatcherScope(ids);
  return null;
}

export function createAppQueryClient(): QueryClient {
  const qc = new SweptQueryClient({
    queryCache: new KeyedQueryCache(),
    defaultOptions: {
      queries: {
        // chatters re-open tabs across days; per-query overrides where freshness matters
        staleTime: 3 * 24 * 60 * 60 * 1000,
        gcTime:    DEFAULT_GC_MS,
        refetchOnWindowFocus: false,
        retry: queryRetry,
      },
      mutations: {
        retry: 0,
      },
    },
  });
  sweepControls.set(qc, attachGcSweep(qc));
  qc.setQueryDefaults(["chats"], { retry: chatListRetry, gcTime: PER_QUERY_MAX_IDLE_MS });
  qc.setQueryDefaults(["messages"], { retryDelay: threadRetryDelay, gcTime: LAST_GOOD_GC_MS });
  qc.setQueryDefaults(["accounts"], { gcTime: PER_QUERY_MAX_IDLE_MS });
  qc.setQueryDefaults(["dashboard", "revenue-by-kind"], { gcTime: PER_QUERY_MAX_IDLE_MS });
  qc.setQueryDefaults(["dashboard", "revenue-reversed-by-kind"], { gcTime: PER_QUERY_MAX_IDLE_MS });
  qc.setQueryDefaults(["dashboard", "per-employee"], { gcTime: PER_QUERY_MAX_IDLE_MS });
  qc.setQueryDefaults(["stats", "referrals"], { gcTime: PER_QUERY_MAX_IDLE_MS });
  qc.setQueryDefaults(["of-mirror-data"], { gcTime: LAST_GOOD_GC_MS });
  qc.setQueryDefaults(["shifts", "timesheet"], { gcTime: LAST_GOOD_GC_MS });
  qc.setQueryDefaults(["shifts", "records"], { gcTime: LAST_GOOD_GC_MS });
  return qc;
}

export default function Providers({ children }: { children: React.ReactNode }) {
  // lazy init: StrictMode would re-create the client every render and lose in-flight cache
  const [queryClient] = useState(createAppQueryClient);

  // true until the IndexedDB restore ends: otherwise queries race it and refetch what is already persisted
  const [isRestoring, setIsRestoring] = useState(true);

  useEffect(() => {
    const uninstallFrameNotify = installFrameNotify();
    installGlobalErrorHandlers();
    registerImageSW();
    const uninstallShell = installNativeShell();
    const leaveTo = inNativeShell() ? leaveTarget(window.SHELL_LEAVE_TO, window.location.href, window.SHELL_SERVER_URL) : null;
    if (leaveTo) void leaveServer(leaveTo, navigateToServer);
    const unlistenPush = listenNotificationClicks();
    perfBoot();
    watchSendPath();
    return () => {
      unlistenPush();
      uninstallShell();
      uninstallFrameNotify();
    };
  }, []);

  useEffect(() => onScreenRefreshed((queryKey) => { void queryClient.invalidateQueries({ queryKey }); }), [queryClient]);

  useEffect(() => {
    const refetch = (event: Event) => {
      const reason = (event as CustomEvent).detail?.reason;
      if (!reason || reason === "stale") void queryClient.invalidateQueries({ refetchType: "active" });
    };
    window.addEventListener(STALE_CELL_GEN_EVENT, refetch);
    return () => window.removeEventListener(STALE_CELL_GEN_EVENT, refetch);
  }, [queryClient]);

  useEffect(() => {
    const ctrl = sweepControls.get(queryClient);
    ctrl?.setPaused(false);
    // the old localStorage copy could pin the origin at its ~5MB quota and starve every other localStorage write
    try { window.localStorage.removeItem(LEGACY_LOCALSTORAGE_KEY); } catch { }
    const usedAt = ctrl?.usedAt ?? ((q: { queryHash: string; state: { dataUpdatedAt: number } }) => q.state.dataUpdatedAt);
    const unsubBounds = attachRqBounds(queryClient, usedAt);
    const [unsubscribe, restorePromise] = persistQueryClientLazily({
      queryClient,
      persister: createIdbPersister(),
      maxAge: PERSIST_MAX_AGE,
      buster: CACHE_BUSTER,
      dehydrateOptions: () => snapshotOptions(usedAt),
      shouldPersistQueryKey: shouldPersistKey,
    });
    const restored = () => {
      invalidateForBootCause(queryClient);
      setIsRestoring(false);
    };
    restorePromise.then(restored, restored);
    return () => {
      ctrl?.setPaused(true);
      unsubBounds();
      unsubscribe();
    };
  }, [queryClient]);

  return (
    <QueryClientProvider client={queryClient}>
      <IsRestoringProvider value={isRestoring}>
        <UserProvider>
          <ChatterProvider>
            <EmployeeProvider>
              <ScopeProvider>
                <DropWatcherScope />
                <ErrorBoundary scope="root">{children}</ErrorBoundary>
              </ScopeProvider>
            </EmployeeProvider>
          </ChatterProvider>
        </UserProvider>
      </IsRestoringProvider>
      <ReactQueryDevtools initialIsOpen={false} buttonPosition="bottom-left" />
    </QueryClientProvider>
  );
}
