import { existsSync, readFileSync, readdirSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { SETTINGS_TABS_DATA } from "@/lib/navData";

const DIR = path.resolve(__dirname, "../app/settings");
const tabs = SETTINGS_TABS_DATA.map((t) => t.href.replace("/settings/", ""));
const PANELS: Record<string, string> = {
  account: "YourAccountTab", preferences: "PreferencesTab", "security-org": "SecurityOrgTab",
  "security-personal": "SecurityPersonalTab", billing: "BillingTab", roles: "RoleSettingsTab",
  sales: "SalesSettingsTab", "time-tracking": "TimeTrackingTab", messaging: "MessagingSettingsTab",
  cotag: "CotagTab", consent: "OfConsentTab", "ofm-writes": "OfmWritesTab",
  "ai-keys": "AiKeysTab", audit: "AuditTab", backup: "BackupTab", about: "AboutTab", system: "SystemTab",
};

describe("settings routes", () => {
  it("has one route per tab and no shared page", () => {
    const routes = readdirSync(DIR, { withFileTypes: true }).filter((d) => d.isDirectory()).map((d) => d.name);
    expect(routes.sort()).toEqual([...tabs].sort());
  });

  it.each(tabs)("%s ships its own panel only", (tab) => {
    const page = path.join(DIR, tab, "page.tsx");
    expect(existsSync(page)).toBe(true);
    const imports = [...readFileSync(page, "utf8").matchAll(/from "([^"]+)"/g)].map((m) => m[1]);
    expect(imports).toHaveLength(1);
    expect(imports[0]).toBe(`@/components/settings/${PANELS[tab]}`);
  });
});
