export type Press = { kind: "idle" } | { kind: "pressed" };

export type PressAction =
  | { type: "down"; pointerType: string; button: number; mods: boolean }
  | { type: "up"; inside: boolean }
  | { type: "cancel" }
  | { type: "settle" }
  | { type: "click"; pointer: boolean };

export type PressEffect = "select" | "revert" | "swallow" | null;

export const IDLE_PRESS: Press = { kind: "idle" };
const PRESSED: Press = { kind: "pressed" };

export function pressStep(state: Press, action: PressAction): [Press, PressEffect] {
  switch (action.type) {
    case "down":
      return action.pointerType === "mouse" && action.button === 0 && !action.mods ? [PRESSED, "select"] : [IDLE_PRESS, null];
    case "up":
      return action.inside || state.kind === "idle" ? [state, null] : [IDLE_PRESS, "revert"];
    case "cancel":
      return [IDLE_PRESS, state.kind === "pressed" ? "revert" : null];
    case "settle":
      return [IDLE_PRESS, null];
    case "click":
      return [IDLE_PRESS, state.kind === "pressed" && action.pointer ? "swallow" : "select"];
  }
}
