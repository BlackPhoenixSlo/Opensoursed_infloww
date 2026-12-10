import { useEffect, useReducer } from "react";

export interface LazyModule<T> {
  preload: () => Promise<T>;
  prime: (m: T) => void;
  readonly current: T | undefined;
}

// Not next/dynamic: React.lazy suspends on first render and holds the fallback ~300 ms (measured). An on-demand load failure is left unhandled so the root layout's stale-chunk script reloads the page; background preloads go through preloadQuietly so a miss never reloads mid-typing.
export function lazyModule<T>(load: () => Promise<T>): LazyModule<T> {
  let mod: T | undefined;
  let pending: Promise<T> | undefined;
  return {
    preload: () => (pending ??= load().then(
      (m) => (mod = m),
      (e: unknown) => { pending = undefined; throw e; },
    )),
    prime: (m) => {
      mod = m;
      pending = Promise.resolve(m);
    },
    get current() { return mod; },
  };
}

export function preloadQuietly<T>(m: LazyModule<T>): void {
  m.preload().catch(() => {});
}

export interface LoadState {
  tick: number;
  failed: boolean;
}

export type LoadAction = "landed" | "failed" | "retry";

export function loadReducer(s: LoadState, a: LoadAction): LoadState {
  return { tick: s.tick + 1, failed: a === "failed" };
}

export interface LazyModuleState<T> {
  mod: T | undefined;
  failed: boolean;
  retry: () => void;
}

export function useLazyModuleState<T>(m: LazyModule<T>, want = true): LazyModuleState<T> {
  const [{ failed }, dispatch] = useReducer(loadReducer, { tick: 0, failed: false });
  const mod = m.current;
  useEffect(() => {
    if (!want || mod !== undefined || failed) return;
    void m.preload().then(
      () => dispatch("landed"),
      (e: unknown) => { dispatch("failed"); throw e; },
    );
  }, [m, mod, want, failed]);
  return { mod, failed: failed && mod === undefined, retry: () => dispatch("retry") };
}

export function useLazyModule<T>(m: LazyModule<T>, want = true): T | undefined {
  return useLazyModuleState(m, want).mod;
}
