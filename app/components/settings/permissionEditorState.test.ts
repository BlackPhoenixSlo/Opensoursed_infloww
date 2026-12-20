import { describe, expect, it } from "vitest";

import {
  buildRolePayload,
  commonScope,
  initPermissionEditorState,
  PAGE_HREFS,
  permissionEditorReducer,
  permissionTabs,
  PLATFORM_TABS,
  tabFunctionKeys,
  tabGroupKeys,
  tabPageHrefs,
  triState,
  type PermissionRole,
  type PermissionTab,
  type Scope,
  type TriCheckState,
} from "@/components/settings/permissionEditorState";
import { CARD_PERMISSIONS } from "@/lib/dashboardCards";
import { PAGE_ACTIONS } from "@/lib/permissionActions";

const BASE_ROLE: PermissionRole = {
  id: "role-test",
  name: "Test Role",
  description: "",
  permissions: { "/": true, "/messages-pro": true, "/stale-page": true },
  scope: "team",
};

describe("triState", () => {
  it.each<[boolean[], TriCheckState]>([
    [[], "unchecked"],
    [[false, false], "unchecked"],
    [[true, true], "checked"],
    [[true, false], "indeterminate"],
    [[false, true, false], "indeterminate"],
  ])("triState(%j) -> %s", (values, want) => {
    expect(triState(values)).toBe(want);
  });
});

describe("commonScope", () => {
  it.each<[Record<string, Scope>, string[], Scope | null]>([
    [{ "/": "all", "/a": "all" }, ["/", "/a"], "all"],
    [{ "/": "team", "/a": "self" }, ["/", "/a"], null],
    [{ "/": "subordinates" }, [], null],
  ])("commonScope(%j, %j) -> %s", (scopes, hrefs, want) => {
    expect(commonScope(scopes, hrefs)).toBe(want);
  });
});

describe("permissionEditorReducer", () => {
  const tabs = permissionTabs();

  it("initializes General groups collapsed, single-group platform tabs expanded, and scopes from role.scopes ?? role.scope", () => {
    const role: PermissionRole = {
      ...BASE_ROLE,
      scope: "team",
      scopes: { "/messages-pro": "self" },
    };
    const s = initPermissionEditorState(role, tabs);
    expect(s.tab).toBe("General");
    expect(s.scopes["/"]).toBe("team");
    expect(s.scopes["/messages-pro"]).toBe("self");
    const generalGroups = tabGroupKeys(tabs.find((t) => t.tab === "General")!);
    expect(generalGroups.every((k) => s.expanded[k] === false)).toBe(true);
    for (const tab of PLATFORM_TABS.slice(1)) {
      const keys = tabGroupKeys(tabs.find((t) => t.tab === tab)!);
      expect(keys.every((k) => s.expanded[k] === true)).toBe(true);
    }
  });

  it("toggles single page, group pages, actions, cards, all functions, scopes, and expand state", () => {
    let s = initPermissionEditorState(BASE_ROLE, tabs);
    s = permissionEditorReducer(s, { type: "setTab", tab: "Fansly" });
    expect(s.tab).toBe("Fansly");

    s = permissionEditorReducer(s, { type: "togglePage", href: "/fansly-manager/home", checked: true });
    expect(s.allowed["/fansly-manager/home"]).toBe(true);

    const fanslyHrefs = tabPageHrefs(tabs.find((t) => t.tab === "Fansly")!);
    s = permissionEditorReducer(s, { type: "togglePages", hrefs: fanslyHrefs, checked: true });
    expect(fanslyHrefs.every((h) => s.allowed[h])).toBe(true);
    expect(s.allowed["/of-manager/home"]).toBe(false);

    const generalFuncs = tabFunctionKeys(tabs.find((t) => t.tab === "General")!);
    s = permissionEditorReducer(s, {
      type: "toggleAllFunctions",
      actionNames: generalFuncs.actionNames,
      cardKeys: generalFuncs.cardKeys,
      checked: false,
    });
    expect(generalFuncs.actionNames.every((a) => s.actions[a] === false)).toBe(true);
    expect(generalFuncs.cardKeys.every((c) => s.cards[c] === false)).toBe(true);

    s = permissionEditorReducer(s, { type: "toggleAction", action: "unsend", checked: true });
    expect(s.actions.unsend).toBe(true);
    s = permissionEditorReducer(s, { type: "toggleCard", key: "/#card-earnings", checked: true });
    expect(s.cards["/#card-earnings"]).toBe(true);

    const gk = tabGroupKeys(tabs.find((t) => t.tab === "General")!)[0];
    s = permissionEditorReducer(s, { type: "toggleExpand", groupKey: gk });
    expect(s.expanded[gk]).toBe(true);
    s = permissionEditorReducer(s, { type: "setExpandAll", groupKeys: tabGroupKeys(tabs[0]), expanded: true });
    expect(tabGroupKeys(tabs[0]).every((k) => s.expanded[k])).toBe(true);
  });

  it.each<[PermissionTab, boolean]>([
    ["General", true],
    ["Fansly", false],
  ])("setAllScopes on the %s tab changes only that tab's pages (General touched: %s)", (tab, generalChanged) => {
    const hrefs = tabPageHrefs(tabs.find((t) => t.tab === tab)!);
    const s = permissionEditorReducer(initPermissionEditorState(BASE_ROLE, tabs), { type: "setAllScopes", hrefs, scope: "all" });
    expect(commonScope(s.scopes, hrefs)).toBe("all");
    expect(s.scopes["/"] === "all").toBe(generalChanged);
    expect(s.scopes["/of-manager/home"]).toBe("team");
  });

  it.each<[string, Scope, Scope]>([
    ["/analytics/employee-reports", "self", "all"],
    ["/messages-pro", "self", "self"],
    ["/messages-pro", "team", "team"],
  ])("buildRolePayload saves the narrowest granted row scope when %s is %s -> %s", (href, scope, want) => {
    let s = permissionEditorReducer(initPermissionEditorState(BASE_ROLE, tabs), { type: "setAllScopes", hrefs: PAGE_HREFS, scope: "all" });
    s = permissionEditorReducer(s, { type: "setPageScope", href, scope });
    expect(buildRolePayload(BASE_ROLE, s).scope).toBe(want);
  });

  it.each<[string, Scope, Scope, Scope]>([
    ["subordinates + team do not nest", "subordinates", "team", "self"],
    ["all + subordinates", "all", "subordinates", "subordinates"],
  ])("buildRolePayload role scope: %s", (_, home, pro, want) => {
    let s = initPermissionEditorState(BASE_ROLE, tabs);
    s = permissionEditorReducer(s, { type: "setPageScope", href: "/", scope: home });
    s = permissionEditorReducer(s, { type: "setPageScope", href: "/messages-pro", scope: pro });
    expect(buildRolePayload(BASE_ROLE, s).scope).toBe(want);
  });

  it("buildRolePayload saves self when no page is granted, whatever the rows say", () => {
    let s = initPermissionEditorState(BASE_ROLE, tabs);
    s = permissionEditorReducer(s, { type: "togglePages", hrefs: PAGE_HREFS, checked: false });
    s = permissionEditorReducer(s, { type: "setAllScopes", hrefs: PAGE_HREFS, scope: "all" });
    expect(buildRolePayload(BASE_ROLE, s).scope).toBe("self");
  });

  it("setAllScopes updates every given page; setPageScope overrides one page", () => {
    let s = initPermissionEditorState(BASE_ROLE, tabs);
    s = permissionEditorReducer(s, { type: "setAllScopes", hrefs: PAGE_HREFS, scope: "all" });
    expect(commonScope(s.scopes, PAGE_HREFS)).toBe("all");
    expect(buildRolePayload(BASE_ROLE, s).scope).toBe("all");

    s = permissionEditorReducer(s, { type: "setPageScope", href: "/analytics/employee-reports", scope: "self" });
    expect(commonScope(s.scopes, PAGE_HREFS)).toBeNull();
    const payload = buildRolePayload(BASE_ROLE, s);
    expect(payload.scopes?.["/analytics/employee-reports"]).toBe("self");
    expect(payload.scopes?.["/"]).toBe("all");
    expect(payload.permissions["/stale-page"]).toBe(true);
    for (const k of Object.keys(PAGE_ACTIONS)) expect(typeof payload.permissions[k]).toBe("boolean");
    for (const k of Object.keys(CARD_PERMISSIONS)) expect(typeof payload.permissions[k]).toBe("boolean");
  });
});
