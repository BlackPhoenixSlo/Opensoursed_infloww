export function chatTogglesInSettings(): boolean {
  return process.env.NEXT_PUBLIC_CHAT_TOGGLES_IN_SETTINGS !== "0";
}
