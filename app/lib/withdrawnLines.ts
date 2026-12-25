import type { OFMessage } from "@/lib/relay";
import type { AttributionEntry } from "@/hooks/useChatAttribution";
import { MASS_PLACEHOLDER_MIN } from "@/hooks/useChatMessages";
import { toUtcIso } from "@/hooks/useInboxRealtime";
import { compareFanIds, fanIdFromParam, type FanId } from "@/lib/fanId";

export interface WithdrawnLine {
  id: FanId;
  createdAt?: string;
  auto: boolean;
  before: number;
}

const realId = (v: FanId): FanId | null => {
  const id = fanIdFromParam(String(v));
  return id != null && (typeof id === "string" || id < MASS_PLACEHOLDER_MIN) ? id : null;
};

// Only unsends WE made (messages.unsent_at); OF's own unsend push is unknown. The server's created_at is naive UTC, so tag it UTC before any local-day comparison.
export function withdrawnLines(
  messages: OFMessage[], attribution: Record<string, AttributionEntry> | null | undefined,
): WithdrawnLine[] {
  const shown = new Set(messages.map((m) => String(m.id)));
  return Object.entries(attribution ?? {})
    .flatMap(([key, e]) => {
      const id = realId(key);
      return e.unsent_at && !shown.has(key) && id != null ? [{ id, e }] : [];
    })
    .sort((a, b) => compareFanIds(a.id, b.id))
    .map(({ id, e }) => {
      const at = messages.findIndex((m) => {
        const mid = realId(m.id);
        return mid != null && compareFanIds(mid, id) > 0;
      });
      return {
        id, createdAt: e.created_at ? toUtcIso(e.created_at) : undefined,
        auto: (e.unsent_reason ?? "").startsWith("automation:"),
        before: at < 0 ? messages.length : at,
      };
    });
}
