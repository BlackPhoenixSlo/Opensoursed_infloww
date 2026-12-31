const DRAFT_OWNER_KEY = "oi:draft-owner";

export function isOthersTab(who: string | null): boolean {
  if (!who) return false;
  try {
    const owner = window.sessionStorage.getItem(DRAFT_OWNER_KEY);
    return !!owner && owner !== who;
  } catch { return false; }
}

export function claimTabDrafts(who: string | null, wipe: () => void): void {
  if (!who) return;
  if (isOthersTab(who)) wipe();
  try {
    if (window.sessionStorage.getItem(DRAFT_OWNER_KEY) !== who) window.sessionStorage.setItem(DRAFT_OWNER_KEY, who);
  } catch { }
}
