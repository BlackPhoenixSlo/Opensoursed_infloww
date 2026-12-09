import { SCRIPT_SOURCE, type RelayRoute } from "@/lib/chatSlots";

type ManagerRoute = RelayRoute | { method: "PATCH"; path: string };

export const MANAGER_AI_ROUTES = {
  copilot: [{ method: "POST", path: "/admin/copilot/{account_id}/{fan_id}/suggest" }],
  fanRecord: [{ method: "GET", path: "/admin/fans/{account_id}/{fan_id}" }],
  fanInsights: [{ method: "GET", path: "/admin/fans/{account_id}/{fan_id}/insights" }],
  scriptSuggest: SCRIPT_SOURCE?.StepAction ? SCRIPT_SOURCE.stepRoutes ?? [] : [],
  vaultItems: [{ method: "GET", path: "/admin/vault-ai/items" }],
  vaultItemEdit: [{ method: "PATCH", path: "/admin/vault-ai/items/{media_id}" }],
  vaultFolderPlan: [{ method: "GET", path: "/admin/vault-ai/folder-plan" }],
  fullAiMode: [{ method: "GET", path: "/admin/full-ai/mode" }],
  appliedSettings: [{ method: "GET", path: "/admin/settings/applied" }],
} as const satisfies Record<string, readonly ManagerRoute[]>;

export type AiRouteKey = keyof typeof MANAGER_AI_ROUTES;

export const SCRIPT_SUGGEST_IN_BUILD = MANAGER_AI_ROUTES.scriptSuggest.length > 0;

const ALL: readonly ManagerRoute[] = Object.values(MANAGER_AI_ROUTES).flat();

const pattern = (path: string) =>
  new RegExp(`^${path.replace(/\{(?:fan_id|media_id)\}/g, "\\d+").replace(/\{[^}]+\}/g, "[^/?#]+")}$`);
const COMPILED = ALL.map((r) => ({ route: r, re: pattern(r.path) }));

export function managerAiRoute(method: string, url: string): ManagerRoute | null {
  const sameOriginRelay = window.location.origin;
  const u = new URL(url, sameOriginRelay);
  if (u.origin !== sameOriginRelay) return null;
  const m = method.toUpperCase();
  return COMPILED.find((c) => c.route.method === m && c.re.test(u.pathname))?.route ?? null;
}
