"use client";


import { useCallback } from "react";

import { createKeyedStorage } from "@/lib/storageSync";
import { parse, reorder as reorderLayout, show as showIn, toggle as toggleIn, view, type InsightsBlockId, type Layout } from "./insightsLayout";

const STORAGE_KEY = "chatterly:fan-insights-blocks:v3";
const EVENT = "chatterly-fan-insights-blocks-change";
const insightsBlocksStore = createKeyedStorage(EVENT);

let cache: { raw: string | null; value: Layout } = { raw: null, value: parse(null) };
function parsed(raw: string | null): Layout {
  if (cache.raw !== raw) cache = { raw, value: parse(raw) };
  return cache.value;
}

function update(step: (cur: Layout) => Layout) {
  const cur = parsed(insightsBlocksStore.read(STORAGE_KEY));
  const next = step(cur);
  if (next !== cur) insightsBlocksStore.write(STORAGE_KEY, JSON.stringify(next));
}

export function useInsightsBlocks(withheld: InsightsBlockId | null) {
  const { shown, notes, menu } = view(parsed(insightsBlocksStore.useRaw(STORAGE_KEY)), withheld);

  const reorder = useCallback((next: InsightsBlockId[]) => update((cur) => reorderLayout(cur, next)), []);
  const toggle = useCallback((id: InsightsBlockId) => update((cur) => toggleIn(cur, id)), []);
  const show = useCallback((id: InsightsBlockId) => update((cur) => showIn(cur, id)), []);

  return { shown, notes, menu, reorder, toggle, show };
}
