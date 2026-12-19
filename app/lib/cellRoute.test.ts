import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  ACCOUNT_PATH_RES, CELL_FIRST_PATHS, CELL_PATHS, CONTROL_PATHS, CONTROL_READS, CONTROL_WRITES, INTAKE_PATHS, RELAY_PATHS, accountOf, resetAccountPaths, routeOf,
} from "@/lib/cellRoute";

const FLEET = readFileSync(resolve(__dirname, "../../deploy/fleet/fleet.py"), "utf8");

function pyTuple(name: string): string[] {
  const body = new RegExp(`^${name} = \\(([\\s\\S]*?)\\)\\n`, "m").exec(FLEET)?.[1];
  if (!body) throw new Error(`${name} not found in fleet.py`);
  return [...body.matchAll(/"([^"]*)"/g)].map((m) => m[1]);
}

describe("mirror of the Front door in fleet.py", () => {
  it("control and relay paths match", () => {
    expect([...CONTROL_PATHS]).toEqual(pyTuple("CONTROL_PATHS"));
    expect([...RELAY_PATHS]).toEqual(pyTuple("RELAY_PATHS"));
    expect([...CELL_PATHS]).toEqual(pyTuple("CELL_PATHS"));
    expect([...CELL_FIRST_PATHS]).toEqual(pyTuple("CELL_FIRST_PATHS"));
  });
  it("onboarding paths match", () => {
    expect([...INTAKE_PATHS]).toEqual(pyTuple("INTAKE_PATHS"));
  });
  it("matches fleet control reads and writes by method and path", () => {
    const { routes } = JSON.parse(readFileSync(resolve(__dirname, "../../service/cell_scope.json"), "utf8"));
    const agency = Object.keys(routes).filter((key) => routes[key].scope === "agency" && !key.split(" ")[1].startsWith("/fleet/"));
    expect([...CONTROL_READS]).toEqual(agency.filter((key) => key.startsWith("GET ")));
    expect([...CONTROL_WRITES]).toEqual(agency.filter((key) => !/^(GET|HEAD|OPTIONS) /.test(key)));
    expect(routeOf("/admin/users/42/accounts", h(), "POST")).toBe("control");
    expect(routeOf("/admin/users/42/accounts", h(), "GET")).toBe("control");
    expect(routeOf("/admin/users/42/accounts", h(), "HEAD")).toBe("control");
    expect(routeOf("/admin/users/u1/accounts/80000112", h(), "DELETE")).toBe("control");
    expect(accountOf("/admin/users/u1/accounts/80000112", h())).toBeNull();
    expect(routeOf("/admin/my-llm-keys", h(), "PUT")).toBe("control");
    expect(routeOf("/push/native", h(), "PUT")).toBe("control");
    expect(routeOf("/fleet/push/prune", h(), "POST")).toBe("control");
    expect(routeOf("/fleet/agency-copy?cell=s02", h())).toBe("control");
    expect(routeOf("/admin/settings/applied", h({ "X-Account-Id": "42" }))).toBe("account");
    expect(routeOf("/admin/settings/applied?cell=s02", h())).toBe("cell");
    expect(routeOf("/admin/s4s/media/9", h())).toBe("control");
    expect(routeOf("/admin/s4s/media/9?account_id=80000112&cell=s02", h())).toBe("account");
    expect(routeOf("/admin/users/llm-key-status", h({ "X-Cell-Id": "s02" }))).toBe("cell");
    expect(routeOf("/chatter/me/accounts", h())).toBe("control");
    expect(routeOf("/chatter/me/accounts", h({ "X-Cell-Id": "s02" }))).toBe("cell");
    expect(routeOf("/chatter/me/accounts?cell=s02", h())).toBe("cell");
    expect(routeOf("/chatter/me/accounts", h({ "X-Cell-Id": "s02" }), "POST")).toBe("control");
    expect(routeOf("/chatter/me", h({ "X-Cell-Id": "s02" }))).toBe("control");
    expect(routeOf("/livez", h())).toBe("control");
    expect(routeOf("/livez?cell=s02", h())).toBe("cell");
    expect(routeOf("/admin/settings/general?cell=s02", h(), "PUT")).toBe("control");
    expect(routeOf("/admin/errors", h())).toBeNull();
    expect(routeOf("/admin/errors?cell=s02", h())).toBe("cell");
  });
  it("routes every cell_scope path like the Front door table in test_fleet.py", () => {
    const { routes } = JSON.parse(readFileSync(resolve(__dirname, "../../service/cell_scope.json"), "utf8"));
    for (const [key, spec] of Object.entries<{ scope: string; key?: string }>(routes)) {
      const [method, path] = key.split(" ");
      if (["HEAD", "OPTIONS"].includes(method) || /^\/(fleet|auth|chatter)\//.test(path)) continue;
      if (spec.scope !== "agency" && (spec.scope !== "model" || spec.key !== "path")) continue;
      const sample = path.replace("{account_id}", "80000112").replace(/\{[^}]+\}/g, "x");
      const want = spec.scope === "agency" ? "control" : "account";
      expect([key, routeOf(sample, h(), method)]).toEqual([key, want]);
      if (want === "account") expect([key, accountOf(sample, h())]).toEqual([key, "80000112"]);
    }
  });
  it("account path regexes match", () => {
    const raw = (name: string) =>
      [...(new RegExp(`^${name} = \\(?((?:\\s*r"[^"]*")+)\\)?\\n`, "m").exec(FLEET)?.[1] ?? "").matchAll(/r"([^"]*)"/g)]
        .map((x) => x[1]).join("");
    const prefixes = raw("ACCOUNT_PATH_PREFIXES");
    const seg = raw("ACCOUNT_SEGMENT_RE");
    expect(prefixes).not.toBe("");
    expect([`^/admin/(?:${prefixes})/${seg}(?:/|$)`, `^/admin/ingest/transactions/${seg}/(?:pause|resume|run)(?:/|$)`])
      .toEqual([...ACCOUNT_PATH_RES]);
  });
});

const h = (o: Record<string, string> = {}) => new Headers(o);
const FANVUE = "12345678-9abc-def0-1234-56789abcdef0";

describe("routeOf", () => {
  it.each([
    ["/auth/me", {}, "control"],
    ["/admin/shifts/7/cancel", {}, "control"],
    ["/admin/chatters", {}, "control"],
    ["/admin/settings/roles", {}, "control"],
    ["/admin/agency-notifications?limit=30", {}, "control"],
    ["/admin/agency-notifications/read-all", {}, "control"],
    ["/admin/agency-notifications/17/dismiss", {}, "control"],
    ["/admin/notifications", {}, null],
    ["/api/assistant", {}, "app"],
    ["/admin/manage", {}, "app"],
    ["/admin/messages/900539700124344320/send", {}, "account"],
    ["/admin/accounts/42", {}, "account"],
    ["/admin/ingest/transactions/42/run", {}, "account"],
    [`/admin/accounts/${FANVUE}`, {}, "account"],
    [`/admin/accounts/${FANVUE}/profile`, {}, "account"],
    [`/admin/ingest/transactions/${FANVUE}/run`, {}, "account"],
    [`/admin/ingest/transactions/${FANVUE}/attribute`, {}, null],
    [`/admin/accounts/${FANVUE.toUpperCase()}/profile`, {}, null],
    [`/admin/accounts/${FANVUE.replaceAll("-", "")}/profile`, {}, null],
    [`/admin/accounts/${FANVUE}0/profile`, {}, null],
    ["/admin/sales?account_id=42", {}, "account"],
    ["/admin/audit?account_id=42", {}, "account"],
    ["/admin/audit?account_id=42", { "X-Cell-Id": "s01" }, "cell"],
    ["/admin/sales?account_id=42", { "X-Cell-Id": "s01" }, "account"],
    ["/admin/x?account=42", {}, "account"],
    ["/api/of/v2/users/me", { "X-Account-Id": "42" }, "account"],
    ["/admin/screens/inbox?cell=s02", {}, "cell"],
    ["/admin/screens/inbox", { "X-Cell-Id": "s02" }, "cell"],
    ["/health?all_accounts=1", {}, "app"],
    ["/health?all_accounts=1", { "X-Cell-Id": "s02" }, "cell"],
    ["/health?cell=s02&all_accounts=1&t=share%26token", {}, "cell"],
    ["/health?cell=s02", {}, "app"],
    ["/health?all_accounts=0", { "X-Cell-Id": "s02" }, "app"],
    ["/health?all_accounts=1&all_accounts=0", { "X-Cell-Id": "s02" }, "app"],
    ["/health?all_accounts=1&%61ll_accounts=0", { "X-Cell-Id": "s02" }, "app"],
    ["/admin/ingest/transactions/attribute", {}, null],
    ["/admin/mass-messages/1/cancel", {}, null],
    ["/api/of/v2/users/me", {}, null],
    ["/img", {}, null],
    ["/admin/view-lease", {}, null],
    ["/admin/login/remote/start", {}, "cell"],
    ["/admin/login/remote/job1/cancel", {}, "cell"],
    ["/admin/session/bootstrap", {}, "cell"],
    ["/admin/session/bootstrapx", {}, null],
    ["/admin/fanvue/link/start", {}, "cell"],
    ["/admin/fanvue/link/start", { "X-Account-Id": FANVUE }, "account"],
    ["/admin/fanvue/link/s02.abcdefghijklmnopqrstuv", {}, "cell"],
    ["/admin/fanvue/link/s105.abcdefghijklmnopqrstuv", {}, "cell"],
    ["/admin/fanvue/link/s02.short", {}, null],
  ] as const)("%s %j → %s", (url, headers, want) => {
    expect(routeOf(url, h(headers))).toBe(want);
  });

  it("header beats query beats path, as Caddy's last-wins vars", () => {
    expect(accountOf("/admin/accounts/1?account=2", h({ "X-Account-Id": "3" }))).toBe("3");
    expect(accountOf("/admin/accounts/1?account=2", h())).toBe("2");
    expect(accountOf("/admin/accounts/1", h())).toBe("1");
  });

  it("keeps ids above 2^53 as strings", () => {
    expect(accountOf("/admin/messages/900539700124344321/x", h())).toBe("900539700124344321");
  });
});

describe("extra OI_ACCOUNT_PATHS", () => {
  const prevEnv = process.env.OI_ACCOUNT_PATHS;

  afterEach(() => {
    if (prevEnv === undefined) delete process.env.OI_ACCOUNT_PATHS;
    else process.env.OI_ACCOUNT_PATHS = prevEnv;
    vi.unstubAllGlobals();
    resetAccountPaths();
  });

  it("routes extra env prefixes like Caddy and ignores invalid entries", () => {
    delete process.env.OI_ACCOUNT_PATHS;
    resetAccountPaths();
    expect(routeOf("/admin/handoffs/80000112/h1/seen", h())).toBeNull();
    process.env.OI_ACCOUNT_PATHS = "handoffs,x/notes,Bad,hand.*,/leading,trailing/";
    resetAccountPaths();
    expect(routeOf("/admin/handoffs/80000112", h())).toBe("account");
    expect(accountOf("/admin/handoffs/80000112/h1/seen", h())).toBe("80000112");
    expect(accountOf(`/admin/x/notes/${FANVUE}/`, h())).toBe(FANVUE);
    expect(routeOf("/admin/handoffsx/80000112", h())).toBeNull();
    expect(routeOf("/admin/Bad/80000112", h())).toBeNull();
    expect(routeOf("/admin/handab/80000112", h())).toBeNull();
  });

  it("reads and caches browser meta tag until resetAccountPaths", () => {
    const querySelector = vi.fn(() => ({ getAttribute: () => "handoffs,x/notes" }));
    vi.stubGlobal("document", { querySelector });
    resetAccountPaths();
    expect(accountOf("/admin/handoffs/80000112", h())).toBe("80000112");
    expect(routeOf("/admin/x/notes/80000112/sub", h())).toBe("account");
    expect(querySelector).toHaveBeenCalledTimes(1);
    resetAccountPaths();
    expect(accountOf("/admin/handoffs/80000112", h())).toBe("80000112");
    expect(querySelector).toHaveBeenCalledTimes(2);
  });
});
