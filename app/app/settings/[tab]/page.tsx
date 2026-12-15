import type { ComponentType } from "react";
import { notFound, redirect } from "next/navigation";

import AboutTab from "@/components/settings/AboutTab";
import AiKeysTab from "@/components/settings/AiKeysTab";
import AuditTab from "@/components/settings/AuditTab";
import BackupTab from "@/components/settings/BackupTab";
import BillingTab from "@/components/settings/BillingTab";
import CotagTab from "@/components/settings/CotagTab";
import MessagingSettingsTab from "@/components/settings/MessagingSettingsTab";
import OfConsentTab from "@/components/settings/OfConsentTab";
import OfmWritesTab from "@/components/settings/OfmWritesTab";
import PreferencesTab from "@/components/settings/PreferencesTab";
import RoleSettingsTab from "@/components/settings/RoleSettingsTab";
import SalesSettingsTab from "@/components/settings/SalesSettingsTab";
import SecurityOrgTab from "@/components/settings/SecurityOrgTab";
import SecurityPersonalTab from "@/components/settings/SecurityPersonalTab";
import SystemTab from "@/components/settings/SystemTab";
import TimeTrackingTab from "@/components/settings/TimeTrackingTab";
import YourAccountTab from "@/components/settings/YourAccountTab";
import { SETTINGS_TABS } from "@/lib/nav";

const SETTINGS_PANELS: Partial<Record<string, ComponentType>> = {
  "/settings/account": YourAccountTab,
  "/settings/preferences": PreferencesTab,
  "/settings/security-org": SecurityOrgTab,
  "/settings/security-personal": SecurityPersonalTab,
  "/settings/billing": BillingTab,
  "/settings/roles": RoleSettingsTab,
  "/settings/sales": SalesSettingsTab,
  "/settings/time-tracking": TimeTrackingTab,
  "/settings/messaging": MessagingSettingsTab,
  "/settings/cotag": CotagTab,
  "/settings/consent": OfConsentTab,
  "/settings/ofm-writes": OfmWritesTab,
  "/settings/ai-keys": AiKeysTab,
  "/settings/audit": AuditTab,
  "/settings/backup": BackupTab,
  "/settings/about": AboutTab,
  // Master only: SystemTab itself 404s anyone whose session is not users.is_admin.
  "/settings/system": SystemTab,
};

export default async function Page({ params }: { params: Promise<{ tab: string }> }) {
  const { tab } = await params;
  if (tab === "balance") redirect("/settings/account");
  const link = SETTINGS_TABS.find((t) => t.href === `/settings/${tab}`);
  if (!link) notFound();
  const Panel = SETTINGS_PANELS[link.href];
  if (!Panel) notFound();
  return <Panel />;
}
