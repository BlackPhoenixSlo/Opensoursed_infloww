"use client";


import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { perRelay } from "@/lib/cellMap";
import type { RelayPart } from "@/lib/cellRelays";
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
  unsetCells?: string[];
}

export type SecretsStatus = Record<string, SecretKeyStatus>;
export interface SecretsResp {
  keys: SecretsStatus;
}

export function mergeSecrets(parts: readonly RelayPart<SecretsResp>[]): SecretsResp {
  const ok = answered(parts);
  if (ok.length === 1) return ok[0].value;
  const primary = ok.find((p) => p.control) ?? ok[0];
  const names = [...new Set([
    ...Object.keys(primary.value.keys),
    ...ok.flatMap((p) => Object.keys(p.value.keys)),
  ])];
  const keys: SecretsStatus = {};
  for (const name of names) {
    const entries = ok.flatMap((p) => (p.value.keys[name] ? [{ cell: p.cell, control: p.control, k: p.value.keys[name] }] : []));
    const setEntries = entries.filter((e) => e.k.set);
    const unset = entries.filter((e) => !e.k.set && e.cell).map((e) => e.cell!);
    const rep = (setEntries.find((e) => e.control) ?? setEntries[0] ?? entries.find((e) => e.control) ?? entries[0]).k;
    if (!setEntries.length) {
      keys[name] = { ...rep, set: false, source: "unset", hint: "", clearable: false };
    } else {
      keys[name] = {
        ...rep,
        set: true,
        clearable: entries.some((e) => e.k.clearable),
        ...(unset.length ? { unsetCells: unset } : {}),
      };
    }
  }
  return { keys };
}

export function useSecrets() {
  return useQuery<SecretsResp>({
    queryKey: ["secrets"],
    queryFn: async ({ signal }) => mergeSecrets(await perRelay((cellId, s) => relay.get<SecretsResp>("/admin/secrets", { cellId }, s), { signal })),
    staleTime: 30_000,
  });
}

export function useSaveSecrets() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (values: Record<string, string>) => {
      const parts = await perRelay((cellId) => relay.put<SecretsResp>("/admin/secrets", values, { cellId }), { timeoutMs: null });
      settleAll(parts);
      return mergeSecrets(parts);
    },
    onSuccess: (data) => qc.setQueryData(["secrets"], data),
  });
}
