export type VaultProPanel = "addMedia" | "tools";
export type VaultProPanels = Record<VaultProPanel, boolean>;
export type VaultProPanelsAction = { type: "toggle"; panel: VaultProPanel };

export const initialPanels: VaultProPanels = { addMedia: false, tools: false };

export function panelsReducer(state: VaultProPanels, action: VaultProPanelsAction): VaultProPanels {
  switch (action.type) {
    case "toggle":
      return { ...state, [action.panel]: !state[action.panel] };
  }
}

export function addMediaShown(state: VaultProPanels, forced: { tour: boolean; uploadBusy: boolean }): boolean {
  return state.addMedia || forced.tour || forced.uploadBusy;
}
