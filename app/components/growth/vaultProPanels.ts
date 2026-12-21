export type VaultProPanel = "addMedia" | "tools";
export type VaultProPanels = Record<VaultProPanel, boolean> & { uploadBusy: boolean };
export type VaultProPanelsAction = { type: "toggle"; panel: VaultProPanel } | { type: "busy"; busy: boolean };

export const initialPanels: VaultProPanels = { addMedia: false, tools: false, uploadBusy: false };

export function panelsReducer(state: VaultProPanels, action: VaultProPanelsAction): VaultProPanels {
  switch (action.type) {
    case "toggle":
      if (action.panel === "addMedia" && state.uploadBusy) return state;
      return { ...state, [action.panel]: !state[action.panel] };
    case "busy":
      if (action.busy === state.uploadBusy) return state;
      return action.busy ? { ...state, uploadBusy: true, addMedia: true } : { ...state, uploadBusy: false };
  }
}
