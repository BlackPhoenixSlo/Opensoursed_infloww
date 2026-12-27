import { describe, expect, it } from "vitest";

import { staticReachable } from "@/test-import-graph";

const MIRROR_LEAF_ALLOWLIST = new Set(["lib/ofMirrorKeys.ts", "lib/ofMirrorFormat.ts"]);
const KNOWN_DEP: Record<string, string> = { "components/growth/createPromotionForm.ts": "lib/ofPromotionForm.ts" };

describe("chat, growth & smart-messages import graph excludes OF mirror modules", () => {
  it.each([
    "hooks/useGrowth.ts",
    "components/growth/createPromotionForm.ts",
    "app/growth/tracking-links/page.tsx",
    "app/growth/redirect-links/page.tsx",
    "app/growth/bio-pages/page.tsx",
    "app/growth/bio-pages/[profileId]/page.tsx",
    "app/growth/smart-messages/page.tsx",
    "app/growth/profile-promotion/page.tsx",
    "app/messages-pro/page.tsx",
    "app/messages-pro/[accountId]/[fanId]/page.tsx",
    "components/chat/FanDrawer.tsx",
    "components/chat/SaveToListsModal.tsx",
  ])("%s does not transitively import OF mirror modules", (entry) => {
    const { modules } = staticReachable(entry);
    expect(modules).toContain(KNOWN_DEP[entry] ?? "lib/relay.ts");
    const pulled = modules.filter(
      (mod) => /^lib\/ofMirror[^/]*\.tsx?$/.test(mod) && !MIRROR_LEAF_ALLOWLIST.has(mod),
    );
    expect(pulled, `${entry} unexpectedly pulls OF mirror modules`).toEqual([]);
  });
});
