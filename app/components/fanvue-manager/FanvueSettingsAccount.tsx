"use client";

import { avatar, displayName, handle, MeFields, type Field } from "./FanvueMeFields";

const FIELDS: readonly Field[] = [
  { label: "Display name", value: displayName, action: ["/settings/account#name", "Edit"] },
  { label: "Handle", value: handle, action: ["/settings/account#handle", "Edit"] },
  { label: "Avatar", value: avatar, action: ["/settings/account#avatar", "Change"] },
];

export function FanvueSettingsAccount() {
  return <MeFields title="Profile" failed="Couldn't load the account." fields={FIELDS} />;
}
