import { describe, expect, it } from "vitest";

import { automationLabel } from "@/lib/automationLabel";

describe("automationLabel", () => {
  it.each([
    ["full_ai_chat", "Full AI"],
    ["full_ai_live", "Full AI"],
    ["welcome", "Welcome"],
    [null, null],
  ])("%s -> %s", (kind, label) => expect(automationLabel(kind)).toBe(label));
});
