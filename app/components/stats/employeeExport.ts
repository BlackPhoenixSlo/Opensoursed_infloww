import type { ExportChoice } from "@/components/stats/ExportMenu";
import { granShown, rangeDays } from "@/components/stats/chart";
import type { ChattingSeriesResp, ChattingStatsResp, ChattingStatsRow, PerEmployeeResp } from "@/hooks/useStats";
import { mergeChattingSeries } from "@/lib/cellMerges";
import { acrossCellsPartial, mergePerEmployee, partialCellsLabel } from "@/lib/cellStats";
import { type Cell, type Section, usd } from "@/lib/reportExport";

export interface StatColumn { key: keyof ChattingStatsRow; label: string }

const name = (r: ChattingStatsRow) => r.display_name ?? `Employee #${r.employee_id}`;
const creator = (a: { account_nickname: string | null }) => a.account_nickname || "Unnamed Creator";

function value(key: string, v: unknown): Cell {
  if (typeof v !== "number") return null;
  if (key.endsWith("_cents")) return usd(v);
  if (key === "clocked_minutes") return Math.round((v / 60) * 100) / 100;
  return v;
}

function query(from: string | null, to: string | null, chatterOnly: boolean, extra: Record<string, string>) {
  const qs = new URLSearchParams(extra);
  if (from) qs.set("from", from);
  if (to) qs.set("to", to);
  if (chatterOnly) qs.set("chatter_only", "true");
  return qs.toString();
}

type StatsPartial = Pick<ChattingStatsResp, "failedCells" | "clockedState">;

export const CLOCKED: (keyof ChattingStatsRow)[] = ["clocked_minutes", "sales_per_clocked_hour_cents", "messages_per_clocked_hour",
  "fans_chatted_per_clocked_hour"];
export const RATES: (keyof ChattingStatsRow)[] = CLOCKED.filter((k) => k !== "clocked_minutes");
const MARKED = { missing: CLOCKED, ratesPartial: RATES };

function head(col: StatColumn, partial: StatsPartial | undefined): string {
  if (col.key === "avg_reply_seconds") return `${col.label} (seconds)`;
  const cells = partial?.failedCells ?? [];
  const marked = partial?.clockedState && cells.length && MARKED[partial.clockedState].includes(col.key);
  return marked ? `${col.label} (${partialCellsLabel(cells)})` : col.label;
}

export function employeeExport({ rows, columns, from, to, chatterOnly, partial }: {
  rows: ChattingStatsRow[]; columns: StatColumn[]; from: string | null; to: string | null; chatterOnly: boolean;
  partial?: StatsPartial;
}) {
  return async (c: ExportChoice): Promise<Section[]> => {
    const sections: Section[] = [];
    const missing = (cells?: string[]) => [...new Set([...(partial?.failedCells ?? []), ...(cells ?? [])])];
    if (c.displays.includes("total")) {
      sections.push({ title: "Total", failedCells: partial?.failedCells, rows: [
        ["Employee", "Creators", ...columns.map((col) => head(col, partial))],
        ...rows.map((r) => [
          name(r), r.per_account.map(creator).join(", "),
          ...columns.map((col) => value(col.key, r[col.key])),
        ]),
      ] });
    }
    if (c.displays.includes("day")) {
      // A range the Relay won't show by day (over 31 days) comes by week or month.
      const bucket = granShown("day", from && to ? rangeDays(from, to) : 30);
      const data = await acrossCellsPartial<ChattingSeriesResp>(
        `/admin/stats/chatting-stats?${query(from, to, chatterOnly, { bucket })}`, (parts) => mergeChattingSeries(parts, bucket));
      const unit = bucket === "day" ? "Day" : bucket === "week" ? "Week of" : "Month";
      const out: Cell[][] = [["Employee", unit, "Sales", "Direct messages sent", "Direct PPVs sent", "PPVs unlocked",
        "Fans chatted"]];
      for (const r of rows) {
        const points = data.by_employee[String(r.employee_id)] ?? [];
        data.series.forEach((s, i) => {
          const p = points[i];
          out.push([name(r), bucket === "month" ? s.start.slice(0, 7) : s.start.slice(0, 10), usd(p?.sales_cents ?? 0),
            p?.direct_messages_sent ?? 0, p?.direct_ppvs_sent ?? 0, p?.ppvs_unlocked ?? 0, p?.fans_chatted ?? 0]);
        });
      }
      sections.push({ title: "By day", failedCells: missing(data.failedCells), rows: out });
    }
    if (c.displays.includes("creator")) {
      const data = await acrossCellsPartial<PerEmployeeResp>(
        `/admin/stats/per-employee?${query(from, to, chatterOnly, { by_account: "true" })}`, mergePerEmployee);
      const byId = new Map(data.employees.map((e) => [e.employee_id, e]));
      const out: Cell[][] = [["Employee", "Creator", "Sales", "PPV sales", "Tips", "Messages sent", "PPV conversions"]];
      for (const r of rows) {
        for (const a of byId.get(r.employee_id)?.per_account ?? []) {
          out.push([name(r), creator(a), usd(a.revenue_cents), usd(a.revenue_by_kind.ppv),
            usd(a.revenue_by_kind.tip), a.messages_sent, a.ppv_conversions]);
        }
      }
      sections.push({ title: "By creator", failedCells: missing(data.failedCells), rows: out });
    }
    return sections;
  };
}
