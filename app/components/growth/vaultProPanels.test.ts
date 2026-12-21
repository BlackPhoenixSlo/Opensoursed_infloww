import { describe, expect, it } from "vitest";

import { initialPanels, panelsReducer, type VaultProPanels, type VaultProPanelsAction } from "@/components/growth/vaultProPanels";

const run = (actions: VaultProPanelsAction[], from: VaultProPanels = initialPanels) => actions.reduce(panelsReducer, from);
const addMedia = { type: "toggle", panel: "addMedia" } as const;
const tools = { type: "toggle", panel: "tools" } as const;
const busy = { type: "busy", busy: true } as const;
const idle = { type: "busy", busy: false } as const;

describe("panelsReducer", () => {
  it.each<[string, VaultProPanelsAction[], Omit<VaultProPanels, "uploadBusy">]>([
    ["toggle addMedia opens only it", [addMedia], { addMedia: true, tools: false }],
    ["toggle tools opens only it", [tools], { addMedia: false, tools: true }],
    ["toggling twice closes again", [tools, tools], { addMedia: false, tools: false }],
    ["busy opens Add media", [busy], { addMedia: true, tools: false }],
    ["busy then idle stays open", [busy, idle], { addMedia: true, tools: false }],
    ["toggle while busy is refused", [busy, addMedia], { addMedia: true, tools: false }],
    ["toggle after idle closes", [busy, idle, addMedia], { addMedia: false, tools: false }],
    ["tools still toggles while busy", [busy, tools], { addMedia: true, tools: true }],
    ["idle on a closed panel keeps it closed", [idle], { addMedia: false, tools: false }],
  ])("%s", (_, actions, want) => {
    const { uploadBusy: _b, ...panels } = run(actions);
    expect(panels).toEqual(want);
  });
});
