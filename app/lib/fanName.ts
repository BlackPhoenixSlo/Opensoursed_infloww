import { decodeHtmlEntities } from "@/lib/utils";

export interface FanNameSource {
  displayName?: string | null;
  customNickname?: string | null;
  name?: string | null;
  username?: string | null;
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
