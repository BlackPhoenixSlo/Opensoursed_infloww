import type { ChatExportRow, ChatThreadMsg } from "@/hooks/useStats";
import { money } from "@/lib/format";

export interface ExportThread {
  rank: number;
  row: ChatExportRow;
  messages: ChatThreadMsg[];
  complete: boolean;
}

export interface SkippedChat {
  rank: number;
  row: ChatExportRow;
  reason: string;
}

export type ThreadItem = { kind: "msg"; m: ChatThreadMsg } | { kind: "mass"; n: number; at: string };

export function foldMass(messages: ChatThreadMsg[]): ThreadItem[] {
  const out: ThreadItem[] = [];
  for (const m of messages) {
    const last = out[out.length - 1];
    if (!m.mass) out.push({ kind: "msg", m });
    else if (last?.kind === "mass") out[out.length - 1] = { ...last, n: last.n + 1 };
    else out.push({ kind: "mass", n: 1, at: m.at });
  }
  return out;
}

export const massCount = (messages: ChatThreadMsg[]): number => messages.filter((m) => m.mass).length;
export const massHidden = (n: number): string => `${n} mass hidden`;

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
  const mass = massCount(t.messages);
  if (mass) parts.push(massHidden(mass));
  if (!t.complete) parts.push("partial history");
  return parts.join(" · ");
}

export const skippedLine = (s: SkippedChat): string => `- #${s.rank} ${fanLabel(s.row)}: ${s.reason}`;

export function messageLine(m: ChatThreadMsg, currency: string): string {
  const who = m.dir === "in" ? "Fan" : "Creator";
  const text = m.body.replace(/\s+/g, " ").trim();
  const extras: string[] = [];
  if (m.price_cents > 0 && !m.tip) extras.push(`(${money(m.price_cents, currency)} ${m.bought ? "bought" : "not bought"})`);
  if (m.tip) extras.push(m.price_cents > 0 ? `(tip ${money(m.price_cents, currency)})` : "(tip)");
  if (m.n_media > 0) extras.push(`[${m.n_media} media]`);
  if (m.ai) extras.push("[AI]");
  if (m.unsent) extras.push("[unsent]");
  const tail = extras.length ? `  ${extras.join(" ")}` : "";
  return `[${utcStamp(m.at)}] ${who}: ${text}${tail}`;
}

function itemLine(item: ThreadItem, currency: string): string {
  return item.kind === "msg" ? messageLine(item.m, currency) : `[${utcStamp(item.at)}] (${massHidden(item.n)})`;
}

export function toTxt(threads: ExportThread[], skipped: SkippedChat[] = []): string {
  const blocks = threads.map((t) =>
    [headerLine(t), ...foldMass(t.messages).map((i) => itemLine(i, t.row.currency))].join("\n"));
  if (skipped.length) {
    blocks.unshift([`Skipped ${skipped.length} chat${skipped.length === 1 ? "" : "s"}:`, ...skipped.map(skippedLine)].join("\n"));
  }
  return blocks.join("\n\n") + "\n";
}

export function toJson(
  accountId: string, range: { min: number; max: number }, threads: ExportThread[], skipped: SkippedChat[] = [],
): string {
  return JSON.stringify({
    account_id: accountId,
    min_cents: range.min,
    max_cents: range.max,
    times: "UTC",
    skipped: skipped.map((s) => ({
      rank: s.rank, fan_id: s.row.fan_id, name: s.row.name, username: s.row.username, reason: s.reason,
    })),
    threads: threads.map(({ rank, row: { pull: _pull, pull_result: _pull_result, ...row }, complete, messages }) => ({
      rank, ...row, history_complete: complete, messages,
    })),
  }, null, 2) + "\n";
}

export function exportFileName(creator: string, ext: "txt" | "json", now: Date): string {
  const slug = creator.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "creator";
  return `chat-export-${slug}-${now.toISOString().slice(0, 10)}.${ext}`;
}
