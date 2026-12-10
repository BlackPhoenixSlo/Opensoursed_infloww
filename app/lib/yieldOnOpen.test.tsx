import { describe, expect, it } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { StrictMode, type ReactNode } from "react";
import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from "@tanstack/react-query";

import { asBackground, useYieldOnOpen } from "@/lib/yieldOnOpen";

const KEY = ["yield-test", "a"];

function held(signal: AbortSignal): Promise<string> {
  return new Promise((_, rej) => signal.addEventListener("abort", () => rej(new DOMException("aborted", "AbortError"))));
}

describe("useYieldOnOpen", () => {
  it.each([{ strict: false }, { strict: true }])(
    "an open during a background read re-reads at user priority exactly once (StrictMode $strict)",
    async ({ strict }) => {
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      const lanes: string[] = [];
      void client.prefetchQuery({
        queryKey: KEY,
        queryFn: ({ signal }) => { lanes.push("background"); return asBackground(KEY, () => held(signal)); },
      });
      const wrapper = ({ children }: { children: ReactNode }) => {
        const tree = <QueryClientProvider client={client}>{children}</QueryClientProvider>;
        return strict ? <StrictMode>{tree}</StrictMode> : tree;
      };
      const { result } = renderHook(() => {
        const q = useQuery({ queryKey: KEY, queryFn: async () => { lanes.push("user"); return "fresh"; } });
        useYieldOnOpen(useQueryClient(), KEY, true, q.refetch);
        return q;
      }, { wrapper });
      await waitFor(() => expect(result.current.data).toBe("fresh"));
      await new Promise((r) => setTimeout(r, 20));
      expect(lanes).toEqual(["background", "user"]);
    },
  );
});
