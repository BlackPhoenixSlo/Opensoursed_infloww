import { describe, expect, it } from "vitest";

import { staticReachable } from "@/test-import-graph";

const { modules: inbox } = staticReachable("app/layout.tsx", "app/messages-pro/page.tsx");

describe("Messages Pro inbox first load", () => {
  it.each([
    "components/growth/CreateMessagePopUp.tsx",
    "components/growth/PriorityMass.tsx",
    "components/chat/VaultPicker.tsx",
    "components/chat/MessageList.tsx",
    "components/chat/MassSendingCard.tsx",
    "components/ui/infloww.tsx",
  ])("does not ship %s", (mod) => {
    expect(inbox).toContain("components/chat/FanList.tsx");
    expect(inbox).not.toContain(mod);
  });
});
