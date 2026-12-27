import { expect, it } from "vitest";

import { staticReachable } from "@/test-import-graph";

const { modules: chat } = staticReachable("app/layout.tsx", "app/messages-pro/layout.tsx", "app/messages-pro/[accountId]/[fanId]/page.tsx", "components/chat/ChatSurface.tsx");

it.each([
  "components/chat/ViewerVideo.tsx",
  "components/chat/VaultGifLoop.tsx",
  "hooks/useVideoQuality.tsx",
  "hooks/useSavedReplies.ts",
])("opening a chat does not ship %s", (mod) => {
  expect(chat).toContain("components/chat/MessageMedia.tsx");
  expect(chat).not.toContain(mod);
});
