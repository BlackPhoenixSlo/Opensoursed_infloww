import { decodeHtmlEntities } from "@/lib/utils";

export interface FanNameSource {
  displayName?: string | null;
  customNickname?: string | null;
  name?: string | null;
  username?: string | null;
}

type Profile = FanNameSource & { notice?: string | null };
type CrmName = { custom_nickname?: string | null; of_display_name?: string | null };

export function fanSources(row: Profile | undefined, profile: Profile | null | undefined, crm?: CrmName | null) {
  const snapshot = profile === null ? { displayName: null, notice: null } : profile;
  const fallback = {
    ...row,
    displayName: snapshot && "displayName" in snapshot ? null : row?.displayName,
    notice: snapshot && "notice" in snapshot ? null : row?.notice,
  };
  return [snapshot, { customNickname: crm?.custom_nickname }, fallback, { name: crm?.of_display_name }] as const;
}

type Source = FanNameSource | null | undefined;

// The Creator's own label for a fan (OF displayName, our nickname) beats the fan's OF name: chatters know him by it.
const ORDER = ["displayName", "customNickname", "name", "username"] as const;

export function pickFanName(sources: readonly Source[]): string | undefined {
  for (const k of ORDER) {
    for (const s of sources) {
      const v = s?.[k];
      if (v) return decodeHtmlEntities(v);
    }
  }
  return undefined;
}

export function fanName(sources: readonly Source[], id: unknown): string {
  return pickFanName(sources) ?? (id != null && id !== "" ? `fan ${id}` : "Fan");
}
