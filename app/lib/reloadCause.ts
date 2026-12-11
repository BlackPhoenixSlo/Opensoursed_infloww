import REGISTRY from "@/lib/perfKinds.json";

export type ReloadCause = "chunk_error" | "deploy_notice" | "other";
export const RELOAD_CAUSE_KEY = "chatterly:reload-cause";
const CAUSES: readonly string[] = REGISTRY.kinds.tab.reloadCause;

const UA: readonly [RegExp, string][] = [
  [/SamsungBrowser\//, "samsung"],
  [/Edg(?:e|A|iOS)?\//, "edge"],
  [/OPR\/|Opera/, "opera"],
  [/Firefox\/|FxiOS\//, "firefox"],
  [/Chrome\/|CriOS\//, "chrome"],
  [/Safari\//, "safari"],
];

export function uaFamily(ua: string): string {
  return UA.find(([re]) => re.test(ua))?.[1] ?? "other";
}

export function reloadFor(cause: ReloadCause, reload: () => void = () => window.location.reload()): void {
  try { sessionStorage.setItem(RELOAD_CAUSE_KEY, `${cause}@${Date.now()}`); } catch { }
  reload();
}

const MAX_AGE_MS = 30_000;

export function takeReloadCause(navType?: string, now = Date.now()): ReloadCause | undefined {
  try {
    const v = sessionStorage.getItem(RELOAD_CAUSE_KEY);
    sessionStorage.removeItem(RELOAD_CAUSE_KEY);
    const [cause, at] = (v ?? "").split("@");
    const age = now - Number(at);
    if (navType != null && navType !== "reload") return undefined;
    return CAUSES.includes(cause) && age >= 0 && age <= MAX_AGE_MS ? cause as ReloadCause : undefined;
  } catch {
    return undefined;
  }
}
