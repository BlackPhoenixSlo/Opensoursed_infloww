"use client";


import { useMutation, useQueries, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { useUser } from "@/contexts/UserContext";
import { relay } from "@/lib/relay";

const KEY = ["of-consent"] as const;

export interface OfConsent {
  account_id: string;
  auto_accept: boolean;
  required: boolean;
  changed: { enabled: boolean; user_id: string | null; username: string | null;
             employee_id: number | null; at: string } | null;
}

const PERMANENT = new Set([401, 403, 404, 501]);

function queryFor(userId: string | undefined, accountId: string) {
  return {
    queryKey: [...KEY, userId ?? "anon", accountId] as const,
    queryFn: () => relay.get<OfConsent>(`/admin/of-consent/${encodeURIComponent(accountId)}`),
  };
}

export function useOfConsent(accountId: string) {
  const { user } = useUser();
  return useQuery<OfConsent>({ ...queryFor(user?.user_id, accountId), staleTime: 0 });
}

export function useOfConsents(accountIds: readonly string[]): ReadonlyMap<string, UseQueryResult<OfConsent>> {
  const { user } = useUser();
  const results = useQueries({
    queries: accountIds.map((accountId) => ({
      ...queryFor(user?.user_id, accountId),
      staleTime: 30_000,
      retry: (failures: number, err: unknown) =>
        failures < 1 && !PERMANENT.has(Number((err as { status?: unknown } | null)?.status)),
    })),
  });
  return new Map(accountIds.map((id, i) => [id, results[i]]));
}

export function useSetOfConsent() {
  const qc = useQueryClient();
  const { user } = useUser();
  return useMutation<OfConsent, Error, { accountId: string; autoAccept: boolean }>({
    mutationFn: ({ accountId, autoAccept }) => relay.put<OfConsent>(
      `/admin/of-consent/${encodeURIComponent(accountId)}`, { auto_accept: autoAccept }),
    onSuccess: (data, { accountId }) => {
      if (user && typeof data?.auto_accept === "boolean") {
        qc.setQueryData(queryFor(user.user_id, accountId).queryKey, data);
      }
      return qc.invalidateQueries({ queryKey: KEY });
    },
  });
}
