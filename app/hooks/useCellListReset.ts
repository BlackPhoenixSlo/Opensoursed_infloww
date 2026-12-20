import { type QueryKey, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

export function useCellListReset(queryKey: QueryKey, pages: readonly { reset?: true }[] | undefined): () => void {
  const qc = useQueryClient();
  const reset = !!pages?.some((p) => p.reset);
  useEffect(() => {
    if (reset) void qc.resetQueries({ queryKey, exact: true });
  }, [reset, qc, queryKey]);
  return () => void qc.resetQueries({ queryKey, exact: true });
}
