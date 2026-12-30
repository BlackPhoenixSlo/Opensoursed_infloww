import { describe, expect, it } from "vitest";

import { staticReachable } from "@/test-import-graph";

const { modules: layout } = staticReachable("app/layout.tsx");
const { modules: chat, unresolved } = staticReachable(
  "app/layout.tsx", "app/messages-pro/layout.tsx", "app/messages-pro/[accountId]/[fanId]/page.tsx",
);

describe("root layout first load", () => {
  it.each([
    "hooks/useUpdateEpisode.ts",
    "lib/updateEpisode.ts",
    "hooks/useScriptCursor.ts",
    "lib/chatDrafts.ts",
    "lib/groupChannel.ts",
    "lib/chatterFactsProbes.ts",
    "components/deepLinkWalk.ts",
    "lib/deepLink.ts",
  ])("does not ship %s", (mod) => {
    expect(layout).toContain("components/DeployNotice.tsx");
    expect(layout).not.toContain(mod);
  });
});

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
    "lib/groupChannel.ts",
    "lib/chatterFactsProbes.ts",
    "components/deepLinkWalk.ts",
    "lib/deepLink.ts",
  ])("does not ship %s", (mod) => {
    expect(chat).not.toContain(mod);
  });
});
