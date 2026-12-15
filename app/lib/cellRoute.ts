// Must equal the Front door in deploy/fleet/fleet.py; cellRoute.test.ts fails on drift.
export const CONTROL_PATHS = [
  "/auth/*", "/chatter/*", "/livez", "/fleet/*", "/webhooks/fanvue", "/admin/chatters", "/admin/chatters/*",
  "/admin/employees", "/admin/employees/*", "/admin/employee-groups", "/admin/employee-groups/*",
  "/admin/agency-notifications", "/admin/agency-notifications/*", "/admin/shifts", "/admin/shifts/*",
  "/admin/clock", "/admin/clock/*", "/admin/impersonate", "/admin/support/*",
] as const;
export const CELL_PATHS = ["/health"] as const;
export const INTAKE_PATHS = [
  "/admin/login/remote/*", "/admin/session/bootstrap", "/admin/fanvue/link/start",
  "/admin/session/fansly", "/admin/session/privacy",
] as const;
export const RELAY_PATHS = ["/api/of/*", "/img", "/img/*", "/events", "/auth/*", "/chatter/*", "/livez"] as const;
export const ACCOUNT_PATH_RES = [
  String.raw`^/admin/(?:accounts|copilot|fans|messages|of-consent|ofm-writes|roster`
    + String.raw`|funnels/[^/]+/media|s4s/profiles)`
    + String.raw`/([0-9]+|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(?:/|$)`,
  String.raw`^/admin/ingest/transactions/([0-9]+|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})`
    + String.raw`/(?:pause|resume|run)(?:/|$)`,
] as const;

export const CONTROL_WRITES = [
  "DELETE /admin/bio-pages/{pid}",
  "DELETE /admin/bio-pages/{pid}/avatar",
  "DELETE /admin/bio-pages/{pid}/background",
  "DELETE /admin/bio-pages/{pid}/domain",
  "DELETE /admin/bio-pages/{pid}/links/{lid}",
  "DELETE /admin/bio-pages/{pid}/links/{lid}/background",
  "DELETE /admin/chatters/invites/{token}",
  "DELETE /admin/employee-groups/{group_id}",
  "DELETE /admin/employees/{employee_id}",
  "DELETE /admin/funnels/{funnel_id}",
  "DELETE /admin/impersonate",
  "DELETE /admin/leaks/watches/{account_id}",
  "DELETE /admin/mcp",
  "DELETE /admin/owner-tokens/{token_id}",
  "DELETE /admin/s4s/blocks/{profile_id}",
  "DELETE /admin/shifts/clock-events/{clock_event_id}",
  "DELETE /admin/training/fans/{fid}",
  "DELETE /admin/training/hiring/links/{link_id}",
  "DELETE /admin/training/scenarios/{sid}",
  "DELETE /admin/training/sessions/{sid}/notes/{nid}",
  "DELETE /admin/users/{user_id}",
  "DELETE /admin/users/{user_id}/accounts/{account_id}",
  "DELETE /admin/vault-ai/category-icons/{category}",
  "DELETE /push/subscription",
  "PATCH /admin/bio-pages/{pid}",
  "PATCH /admin/bio-pages/{pid}/links/{lid}",
  "PATCH /admin/employee-groups/{group_id}",
  "PATCH /admin/employees/{employee_id}",
  "PATCH /admin/shifts/clock-events/{clock_event_id}",
  "PATCH /admin/shifts/{shift_id}",
  "POST /admin/agency-notifications/dismiss-all",
  "POST /admin/agency-notifications/read-all",
  "POST /admin/agency-notifications/{notification_id}/dismiss",
  "POST /admin/agency-notifications/{notification_id}/read",
  "POST /admin/bio-pages",
  "POST /admin/bio-pages/{pid}/avatar",
  "POST /admin/bio-pages/{pid}/avatar/vault",
  "POST /admin/bio-pages/{pid}/background",
  "POST /admin/bio-pages/{pid}/background/vault",
  "POST /admin/bio-pages/{pid}/domain/check",
  "POST /admin/bio-pages/{pid}/links",
  "POST /admin/bio-pages/{pid}/links/{lid}/background",
  "POST /admin/bio-pages/{pid}/links/{lid}/background/vault",
  "POST /admin/chatters/invite",
  "POST /admin/chatters/invites/{token}/resend",
  "POST /admin/chatters/link",
  "POST /admin/employee-groups",
  "POST /admin/employees",
  "POST /admin/employees/login",
  "POST /admin/employees/{employee_id}/2fa/reset",
  "POST /admin/employees/{employee_id}/password",
  "POST /admin/funnels",
  "POST /admin/impersonate",
  "POST /admin/leaks/watches/{account_id}/offer-snooze",
  "POST /admin/leaks/watches/{account_id}/refresh",
  "POST /admin/leaks/watches/{account_id}/tracking",
  "POST /admin/mcp",
  "POST /admin/owner-tokens",
  "POST /admin/reports/files",
  "POST /admin/s4s/blocks",
  "POST /admin/s4s/requests",
  "POST /admin/s4s/requests/{request_id}/accept",
  "POST /admin/s4s/requests/{request_id}/cancel",
  "POST /admin/s4s/requests/{request_id}/decline",
  "POST /admin/s4s/requests/{request_id}/skip",
  "POST /admin/s4s/slots/{slot_id}/cancel",
  "POST /admin/sensitive-words/add",
  "POST /admin/sensitive-words/delete",
  "POST /admin/sensitive-words/import",
  "POST /admin/sensitive-words/update",
  "POST /admin/shifts",
  "POST /admin/shifts/clock-heartbeat",
  "POST /admin/shifts/clock-in",
  "POST /admin/shifts/clock-out",
  "POST /admin/shifts/{shift_id}/cancel",
  "POST /admin/support/messages",
  "POST /admin/support/messages/upload",
  "POST /admin/support/read",
  "POST /admin/training/assignments",
  "POST /admin/training/fans",
  "POST /admin/training/hiring",
  "POST /admin/training/hiring/finalize",
  "POST /admin/training/hiring/links",
  "POST /admin/training/hiring/start",
  "POST /admin/training/scenarios",
  "POST /admin/training/sessions",
  "POST /admin/training/sessions/{sid}/end",
  "POST /admin/training/sessions/{sid}/evaluate",
  "POST /admin/training/sessions/{sid}/fan-line",
  "POST /admin/training/sessions/{sid}/fan-turn",
  "POST /admin/training/sessions/{sid}/hint",
  "POST /admin/training/sessions/{sid}/messages",
  "POST /admin/training/sessions/{sid}/notes",
  "POST /admin/training/sessions/{sid}/skip-wait",
  "POST /admin/training/shifts",
  "POST /admin/training/shifts/{shift_id}/end",
  "POST /admin/training/trainees",
  "POST /admin/ultra/plans",
  "POST /admin/ultra/plans/{plan_id}/cancel",
  "POST /admin/ultra/plans/{plan_id}/ok",
  "POST /admin/ultra/plans/{plan_id}/pick",
  "POST /admin/users/{user_id}/accounts",
  "POST /admin/vault-ai/category-icons/{category}",
  "POST /api/cell/reservations/handoff",
  "POST /auth/2fa/activate",
  "POST /auth/2fa/disable",
  "POST /auth/2fa/init",
  "POST /auth/2fa/recovery-codes",
  "POST /auth/actor",
  "POST /auth/oauth/authorize",
  "POST /auth/oauth/register",
  "POST /auth/oauth/token",
  "POST /auth/register",
  "POST /auth/sessions/revoke-others",
  "POST /chatter/register",
  "POST /fleet/accounts/left",
  "POST /fleet/leak-watches/drop",
  "POST /fleet/notices",
  "POST /fleet/proxy-bindings",
  "POST /fleet/public-keys",
  "POST /fleet/public-keys/release",
  "POST /fleet/reservations",
  "POST /fleet/reservations/takeover",
  "POST /fleet/s4s/claim",
  "POST /fleet/s4s/sync",
  "POST /hire/{key}/api/session/end",
  "POST /hire/{key}/api/session/fan-turn",
  "POST /hire/{key}/api/session/messages",
  "POST /hire/{key}/api/session/skip-wait",
  "POST /hire/{key}/api/start",
  "POST /push/test",
  "PUT /admin/bio-pages/{pid}/domain",
  "PUT /admin/bio-pages/{pid}/links/order",
  "PUT /admin/chatters/{chatter_id}/account-access",
  "PUT /admin/chatters/{chatter_id}/folder-access",
  "PUT /admin/employee-groups/members",
  "PUT /admin/employees/{employee_id}/access",
  "PUT /admin/employees/{employee_id}/setup",
  "PUT /admin/leaks/key",
  "PUT /admin/leaks/watches/{account_id}",
  "PUT /admin/mcp",
  "PUT /admin/my-llm-keys",
  "PUT /admin/ofm-writes/{account_id}",
  "PUT /admin/settings/{tab}",
  "PUT /admin/split-inbox/default",
  "PUT /admin/system/switches/{name}",
  "PUT /admin/training/practice",
  "PUT /admin/training/team/supervisor",
  "PUT /admin/users/{user_id}/llm-keys",
  "PUT /push/native",
  "PUT /push/subscription"
] as const;

export const CONTROL_READS = [
  "GET /admin/agency-notifications",
  "GET /admin/assistant/history",
  "GET /admin/bio-pages",
  "GET /admin/bio-pages/files/{collection}/{rid}/{filename}",
  "GET /admin/bio-pages/stock/{name}",
  "GET /admin/bio-pages/{pid}",
  "GET /admin/chatters/invites",
  "GET /admin/chatters/{chatter_id}/access",
  "GET /admin/employee-groups",
  "GET /admin/employees",
  "GET /admin/employees/{employee_id}/access",
  "GET /admin/leaks/all",
  "GET /admin/leaks/offer-video/{part}",
  "GET /admin/leaks/roster",
  "GET /admin/leaks/setup",
  "GET /admin/leaks/watches/{account_id}",
  "GET /admin/leaks/watches/{account_id}/leaks/{leak_id}/thumb",
  "GET /admin/leaks/watches/{account_id}/offer",
  "GET /admin/mcp",
  "GET /admin/my-llm-keys",
  "GET /admin/owner-tokens",
  "GET /admin/s4s/blocks",
  "GET /admin/s4s/discover",
  "GET /admin/s4s/profiles",
  "GET /admin/s4s/requests",
  "GET /admin/s4s/requests/proposal",
  "GET /admin/s4s/schedule",
  "GET /admin/sensitive-words/export",
  "GET /admin/sensitive-words/template",
  "GET /admin/settings/applied",
  "GET /admin/settings/{tab}",
  "GET /admin/shifts",
  "GET /admin/shifts/clock-events",
  "GET /admin/shifts/clock-events/{clock_event_id}/sales-window",
  "GET /admin/shifts/clock-status",
  "GET /admin/shifts/clocked-in",
  "GET /admin/shifts/me",
  "GET /admin/shifts/records",
  "GET /admin/shifts/timesheet",
  "GET /admin/support/photos/{photo_id}",
  "GET /admin/support/thread",
  "GET /admin/support/unread",
  "GET /admin/training/assignments",
  "GET /admin/training/catalog",
  "GET /admin/training/chatters/{key}",
  "GET /admin/training/creators",
  "GET /admin/training/hiring",
  "GET /admin/training/hiring/links",
  "GET /admin/training/sessions",
  "GET /admin/training/sessions/{sid}",
  "GET /admin/training/sessions/{sid}/notes",
  "GET /admin/training/shifts/{shift_id}",
  "GET /admin/training/team",
  "GET /admin/training/team/report",
  "GET /admin/ultra/plans/{plan_id}",
  "GET /admin/users",
  "GET /admin/users/llm-key-status",
  "GET /admin/users/{user_id}/accounts",
  "GET /admin/users/{user_id}/llm-keys",
  "GET /auth/2fa",
  "GET /auth/cells",
  "GET /auth/fleet/whois",
  "GET /auth/me",
  "GET /auth/oauth/authorize",
  "GET /chatter/invite/{token}",
  "GET /chatter/me",
  "GET /chatter/me/accounts",
  "GET /chatter/me/folder-access",
  "GET /docs",
  "GET /docs/oauth2-redirect",
  "GET /fleet/agency-copy",
  "GET /hire/{key}/api/catalog",
  "GET /hire/{key}/api/info",
  "GET /hire/{key}/api/session",
  "GET /openapi.json",
  "GET /push/key",
  "GET /redoc"
] as const;

const controlRoutes = [...CONTROL_READS, ...CONTROL_WRITES].map((key) => {
  const [method, path] = key.split(" ");
  return { method, path: new RegExp(`^${path.replace(/\{[^}]+\}/g, "[^/]+")}$`) };
});

const ACCOUNT_RES = ACCOUNT_PATH_RES.map((r) => new RegExp(r));
const FANVUE_LINK_POLL = /^\/admin\/fanvue\/link\/s\d{2,}\.[A-Za-z0-9_-]{22}$/;

function matches(path: string, pattern: string): boolean {
  return pattern.endsWith("/*") ? path.startsWith(pattern.slice(0, -1)) : path === pattern;
}

const relayBound = (path: string) =>
  RELAY_PATHS.some((p) => matches(path, p)) || (path.startsWith("/admin/") && path !== "/admin/manage");

export function accountOf(url: string, headers: Headers): string | null {
  const u = new URL(url, "http://x");
  let account: string | null = null;
  for (const re of ACCOUNT_RES) account = re.exec(u.pathname)?.[1] ?? account;
  for (const v of [u.searchParams.get("account"), u.searchParams.get("account_id"), headers.get("X-Account-Id")]) {
    if (v) account = v;
  }
  return account;
}

export type Route = "app" | "control" | "account" | "cell" | null;

export function routeOf(url: string, headers: Headers, method = "GET"): Route {
  const u = new URL(url, "http://x");
  const cell = !!(u.searchParams.get("cell") || headers.get("X-Cell-Id"));
  const verb = method === "HEAD" ? "GET" : method;
  const creatorSettings = u.pathname === "/admin/settings/applied" && !!headers.get("X-Account-Id");
  if (controlRoutes.some((r) => r.method === verb && (verb !== "GET" || (!cell && !creatorSettings)) && r.path.test(u.pathname))) return "control";
  if (CONTROL_PATHS.some((p) => matches(u.pathname, p))) return "control";
  if (CELL_PATHS.some((p) => matches(u.pathname, p))) {
    const fanIn = /^((cell|t)=[^&;]*&)*all_accounts=1(&(cell|t)=[^&;]*)*$/.test(u.search.slice(1));
    return cell && fanIn ? "cell" : "app";
  }
  if (!relayBound(u.pathname)) return "app";
  if (method === "GET" && FANVUE_LINK_POLL.test(u.pathname)) return "cell";
  if (accountOf(url, headers)) return "account";
  if (cell || INTAKE_PATHS.some((p) => matches(u.pathname, p))) return "cell";
  return null;
}
