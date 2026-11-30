"use client";


import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { controlCell, perRelay } from "@/lib/cellMap";
import { relay } from "@/lib/relay";
import { answered, settleAll } from "@/lib/relayParts";

export interface SecretKeyStatus {
  label: string;
  group: string;
  secret: boolean;
  multiline: boolean;
  help: string;
  set: boolean;
  clearable: boolean;
  source: "store" | "env" | "unset";
  hint: string;
}

export type SecretsStatus = Record<string, SecretKeyStatus>;
export interface SecretsResp {
  keys: SecretsStatus;
}

export function useSecrets() {
  return useQuery<SecretsResp>({
    queryKey: ["secrets"],
    queryFn: async () => relay.get<SecretsResp>("/admin/secrets", { cellId: await controlCell() }),
    staleTime: 30_000,
  });
}

export function useSaveSecrets() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (values: Record<string, string>) => {
      const parts = await perRelay((cellId) => relay.put<SecretsResp>("/admin/secrets", values, { cellId }));
      settleAll(parts);
      return answered(parts).find((p) => p.control)!.value;
    },
    onSuccess: (data) => qc.setQueryData(["secrets"], data),
  });
}
