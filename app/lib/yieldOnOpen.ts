import { hashKey, type QueryClient, type QueryKey } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

const backgroundReads = new Set<string>();

export async function asBackground<T>(queryKey: QueryKey, read: () => Promise<T>): Promise<T> {
  const hash = hashKey(queryKey);
  backgroundReads.add(hash);
  try {
    return await read();
  } finally {
    backgroundReads.delete(hash);
  }
}

export function useYieldOnOpen(qc: QueryClient, queryKey: QueryKey, enabled: boolean, refetch: () => unknown): void {
  const hash = hashKey(queryKey);
  const keyRef = useRef(queryKey);
  const refetchRef = useRef(refetch);
  useEffect(() => {
    keyRef.current = queryKey;
    refetchRef.current = refetch;
  });
  useEffect(() => {
    if (!enabled || !backgroundReads.has(hash)) return;
    let cancelled = false;
    void qc.cancelQueries({ queryKey: keyRef.current, exact: true }).then(() => {
      if (!cancelled) void refetchRef.current();
    });
    return () => { cancelled = true; };
  }, [hash, enabled, qc]);
}
