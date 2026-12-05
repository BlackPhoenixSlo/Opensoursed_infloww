import type { ChatExportRow, ChatThreadMsg } from "@/hooks/useStats";
import { money } from "@/lib/format";

export interface ExportThread {
  rank: number;
  row: ChatExportRow;
  messages: ChatThreadMsg[];
  complete: boolean;
}

export const utcStamp = (iso: string | null): string => (iso ? iso.slice(0, 16).replace("T", " ") : "—");
const utcDay = (iso: string | null): string => (iso ? iso.slice(0, 10) : "—");

export function fanLabel(row: Pick<ChatExportRow, "fan_id" | "name" | "username">): string {
  const name = row.name?.trim() || `Fan ${row.fan_id}`;
  return row.username ? `${name} (@${row.username})` : name;
}

export function headerLine(t: ExportThread): string {
  const { row } = t;
  const c = row.currency;
  const parts = [
    `#${t.rank}`, utcDay(row.first_at), fanLabel(row), `made ${money(row.made_cents, c)}`,
    `fan's lifetime ${money(row.lifetime_cents, c)}`, `${t.messages.length} msgs`,
  ];
  if (row.cut_at) parts.push(`cut at ${utcStamp(row.cut_at)}`);
  if (row.unverified_cents > 0) parts.push(`${money(row.unverified_cents, c)} unverified`);
  if (!t.complete) parts.push("partial history");
  return parts.join(" · ");
}

export function messageLine(m: ChatThreadMsg, currency: string): string {
  const who = m.dir === "in" ? "Fan" : "Creator";
  const text = m.body.replace(/\s+/g, " ").trim();
  const extras: string[] = [];
  if (m.price_cents > 0 && !m.tip) extras.push(`(${money(m.price_cents, currency)} ${m.bought ? "bought" : "not bought"})`);
  if (m.tip) extras.push(m.price_cents > 0 ? `(tip ${money(m.price_cents, currency)})` : "(tip)");
  if (m.n_media > 0) extras.push(`[${m.n_media} media]`);
  if (m.mass) extras.push("[mass]");
  if (m.ai) extras.push("[AI]");
  if (m.unsent) extras.push("[unsent]");
  const tail = extras.length ? `  ${extras.join(" ")}` : "";
  return `[${utcStamp(m.at)}] ${who}: ${text}${tail}`;
}

export function toTxt(threads: ExportThread[]): string {
  return threads
    .map((t) => [headerLine(t), ...t.messages.map((m) => messageLine(m, t.row.currency))].join("\n"))
    .join("\n\n") + "\n";
}

export function toJson(accountId: string, range: { min: number; max: number }, threads: ExportThread[]): string {
  return JSON.stringify({
    account_id: accountId,
    min_cents: range.min,
    max_cents: range.max,
    times: "UTC",
    threads: threads.map((t) => ({
      rank: t.rank,
      ...t.row,
      history_complete: t.complete,
      messages: t.messages,
    })),
  }, null, 2) + "\n";
}

export function exportFileName(creator: string, ext: "txt" | "json", now: Date): string {
  const slug = creator.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "creator";
  return `chat-export-${slug}-${now.toISOString().slice(0, 10)}.${ext}`;
}
