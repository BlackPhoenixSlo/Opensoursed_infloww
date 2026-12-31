const DRAFT_OWNER_KEY = "oi:draft-owner";

export function tabOwner(): string | null {
  try { return window.sessionStorage.getItem(DRAFT_OWNER_KEY); } catch { return null; }
}

export function isOthersTab(who: string | null): boolean {
  const owner = tabOwner();
  return !!who && !!owner && owner !== who;
}

export function claimTabDrafts(who: string | null, wipe: () => void): void {
  if (!who) return;
  if (isOthersTab(who)) wipe();
  try {
    if (window.sessionStorage.getItem(DRAFT_OWNER_KEY) !== who) window.sessionStorage.setItem(DRAFT_OWNER_KEY, who);
  } catch { }
}
