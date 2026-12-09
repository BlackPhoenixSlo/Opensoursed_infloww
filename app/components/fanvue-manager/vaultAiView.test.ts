import { describe, expect, it } from "vitest";

import { INITIAL_VAULT_AI_VIEW as I, aiSummary, vaultAiViewReducer, type VaultAiAction, type VaultAiView } from "./vaultAiView";

const open: VaultAiView = { open: 1, playing: false };
const playing: VaultAiView = { open: 1, playing: true };

describe("vaultAiViewReducer", () => {
  it.each<[string, VaultAiView, VaultAiAction, VaultAiView]>([
    ["open", I, { type: "open", id: 1 }, open],
    ["open another stops the player", playing, { type: "open", id: 2 }, { open: 2, playing: false }],
    ["close", playing, { type: "close" }, I],
    ["escape closes the player first", playing, { type: "escape" }, open],
    ["escape then closes the item", open, { type: "escape" }, I],
    ["expand needs an open item", I, { type: "expand" }, I],
    ["expand", open, { type: "expand" }, playing],
    ["closePlayer", playing, { type: "closePlayer" }, open],
  ])("%s", (_, s, a, want) => {
    expect(vaultAiViewReducer(s, a)).toEqual(want);
  });
});

describe("aiSummary", () => {
  it.each([
    ["undefined", undefined, { text: null, tags: [] }],
    ["description wins", { description: " d ", video_description: "v" }, { text: "d", tags: [] }],
    ["video fallback", { description: "  ", video_description: "v" }, { text: "v", tags: [] }],
    ["tags filtered", { tags: ["a", "", 3, " "] }, { text: null, tags: ["a"] }],
    ["non-array tags", { tags: "a,b" }, { text: null, tags: [] }],
  ])("%s", (_, ai, want) => {
    expect(aiSummary(ai)).toEqual(want);
  });
});
