import { describe, expect, it } from "vitest";
import { QueryClient } from "@tanstack/react-query";

import { applyVaultItemEdit, mirrorItemsKey, ofFoldersMirrorKey } from "@/hooks/useVaultCacheRead";

describe("applyVaultItemEdit", () => {
  it("refreshes the grid, the AI media summary and the AI folder counts, not the whole-vault folders", () => {
    const qc = new QueryClient();
    const keys = {
      grid: [...mirrorItemsKey("a"), "all"],
      summary: [...mirrorItemsKey("a"), "ai-media-summary"],
      aiFolders: [...ofFoldersMirrorKey("a"), "ai"],
      wholeFolders: ofFoldersMirrorKey("a"),
    };
    for (const k of Object.values(keys)) qc.setQueryData(k, { list: [] });
    applyVaultItemEdit(qc, "a", 1, {});
    const stale = (k: readonly unknown[]) => qc.getQueryState(k)?.isInvalidated;
    expect([stale(keys.grid), stale(keys.summary), stale(keys.aiFolders), stale(keys.wholeFolders)])
      .toEqual([true, true, true, false]);
  });
});
