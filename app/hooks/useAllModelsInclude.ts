"use client";


import { useCallback, useMemo } from "react";

import { parseJSON } from "@/lib/persist";
import { createStoredValue } from "@/lib/storageSync";

const NONE: string[] = [];

function decode(raw: string | null): string[] {
  const parsed = parseJSON<unknown>(raw);
  return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string") : NONE;
}

// Exclude-list: absence means included, so models added later still surface.
const stored = createStoredValue<string[]>(
  "chatterly:allModelsExclude", "chatterly-all-models-include-change", NONE, decode, (v) => (v.length ? JSON.stringify(v) : null),
);

export interface AllModelsInclude {
  excluded: Set<string>;
  isIncluded: (id: string) => boolean;
  toggle: (id: string) => void;
  includeAll: () => void;
  excludeAll: (ids: string[]) => void;
}

// Fresh read(): storage is shared by every instance; captured state lets a quick second toggle clobber the first.
function toggle(id: string): void {
  const next = new Set(stored.read());
  if (!next.delete(id)) next.add(id);
  stored.set([...next]);
}
const includeAll = () => stored.set(NONE);
const excludeAll = (ids: string[]) => stored.set([...new Set([...stored.read(), ...ids])]);

export function useAllModelsInclude(): AllModelsInclude {
  const [list] = stored.use();
  const excluded = useMemo(() => new Set(list), [list]);
  const isIncluded = useCallback((id: string) => !excluded.has(id), [excluded]);
  return { excluded, isIncluded, toggle, includeAll, excludeAll };
}
