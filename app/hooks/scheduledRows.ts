import type { OFScheduledMessage } from "@/lib/relay";

export interface ScheduleItem {
  type?: string;
  publishDateTime?: string;
  entity?: Record<string, unknown>;
}

export interface SchedulesResp {
  list?: ScheduleItem[];
  incomplete?: boolean;
}

function exactIdString(v: unknown): string | null {
  if (typeof v === "string") return /^\d+$/.test(v) ? v : null;
  if (typeof v === "number" && Number.isSafeInteger(v)) return String(v);
  return null;
}

export function scheduledRows(resp: SchedulesResp, accountId: string): { rows: OFScheduledMessage[]; incomplete: boolean } {
  const rows: OFScheduledMessage[] = [];
  let incomplete = resp.incomplete === true;
  for (const it of resp.list ?? []) {
    if (it.type !== "chat" || !it.entity) continue;
    const e = it.entity;
    const id = exactIdString(e.id);
    if (id === null) {
      if (typeof e.id === "number") incomplete = true;
      continue;
    }
    rows.push({
      id,
      type: it.type,
      text: typeof e.text === "string" ? e.text : "",
      scheduledDate: it.publishDateTime || (e.scheduledDate as string) || undefined,
      price: typeof e.price === "number" ? e.price : 0,
      ...(typeof e.currency === "string" && { currency: e.currency }),
      lockedText: !!e.lockedText,
      mediaCount: typeof e.mediaCount === "number" ? e.mediaCount : 0,
      media: (e.media as OFScheduledMessage["media"]) ?? [],
      userIds: (e.userIds as number[]) ?? [],
      userLists: (e.userLists as string[]) ?? [],
      groups: (e.groups as string[]) ?? [],
      __accountId: accountId,
    });
  }
  return { rows, incomplete };
}
