import { describe, expect, it } from "vitest";

import { staticReachable } from "@/test-import-graph";

const { modules: chat, unresolved } = staticReachable(
  "app/layout.tsx", "app/messages-pro/layout.tsx", "app/messages-pro/[accountId]/[fanId]/page.tsx",
);

describe("chat route first load", () => {
  it("resolves every local import", () => {
    expect(unresolved).toEqual([]);
  });

  it.each([
    "components/DeployNotice.tsx",
    "hooks/useAccountVaultWarm.ts",
  ])("walks into %s", (mod) => {
    expect(chat).toContain(mod);
  });

  it.each([
    "components/DeployPrePopup.tsx",
    "components/ui/ifModal.tsx",
    "hooks/accountVaultWarm.ts",
    "hooks/accountVaultPrefetch.ts",
    "hooks/useVaultCacheRead.ts",
    "hooks/vaultRefresh.ts",
  ])("does not ship %s", (mod) => {
    expect(chat).not.toContain(mod);
  });
});
