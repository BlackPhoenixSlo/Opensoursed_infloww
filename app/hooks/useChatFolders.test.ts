import { describe, expect, it } from "vitest";

import { selectPinned, type ChatFolder } from "@/hooks/useChatFolders";

describe("selectPinned", () => {
  it.each<[string, ChatFolder, boolean]>([
    ["pinned", { id: 1, isPinnedToChat: true }, true],
    ["unpinned and pinnable", { id: 2, isPinnedToChat: false, canPinnedToChat: true }, false],
    ["unpinned, pinnable unknown", { id: 3, isPinnedToChat: false }, false],
    ["unpinnable is always a chip", { id: 4, isPinnedToChat: false, canPinnedToChat: false }, true],
  ])("%s", (_n, row, chip) => {
    expect(selectPinned([row])).toEqual(chip ? [row] : []);
  });
});
