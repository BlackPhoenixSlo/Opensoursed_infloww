"use client";

import { IF_TABLE } from "@/components/ui/infloww";
import { useIsDesktop } from "@/hooks/useIsDesktop";
import { toCents, type TopSpender } from "@/lib/fanvueReads";
import { fmtPrice } from "@/lib/format";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { cn } from "@/lib/utils";

import { FanvueAvatar } from "./FanvueAvatar";
import { useFanvueCreator } from "./fanvueCreator";
import type { TopSort } from "./topSpendersView";

type SpendCol = "totalSumm" | "subscribesSumm" | "tipsSumm" | "messagesSumm";

const SPEND_HEAD: Record<SpendCol, string> = { totalSumm: "Total", subscribesSumm: "Subscriptions", tipsSumm: "Tips", messagesSumm: "Messages" };
const ALL_COLS: readonly SpendCol[] = ["totalSumm", "subscribesSumm", "tipsSumm", "messagesSumm"];

export function spendCols(desktop: boolean, sort: TopSort, users: readonly TopSpender[]): readonly SpendCol[] {
  const cols: readonly SpendCol[] = desktop ? ALL_COLS : sort === "total" ? ["totalSumm"] : ["totalSumm", `${sort}Summ`];
  return cols.filter((c) => c === "totalSumm" || users.some((u) => u.subscribedOnData?.[c] != null));
}

export function TopSpendersTable({ users, sort = "total" }: { users: TopSpender[]; sort?: TopSort }) {
  const { accountId } = useFanvueCreator();
  const cols = spendCols(useIsDesktop(), sort, users);
  return (
    <table className={cn(IF_TABLE.table, "mt-4")}>
      <thead>
        <tr>
          <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>Fan</th>
          {cols.map((c) => <th key={c} className={cn(IF_TABLE.th, IF_TABLE.thDivider, "text-right")}>{SPEND_HEAD[c]}</th>)}
        </tr>
      </thead>
      <tbody>
        {users.map((u) => (
          <tr key={u.id} className={IF_TABLE.row}>
            <td className={IF_TABLE.td}>
              <div className="flex min-w-0 items-center gap-3">
                <FanvueAvatar src={proxyImage(u.avatar, accountId, null, thumbWidth(32), "cover")} name={u.name ?? u.username ?? ""} className="size-8" />
                <div className="min-w-0">
                  <p className="truncate">{u.name ?? u.username}</p>
                  {u.username && <p className="truncate text-[12px] text-fg-dim">@{u.username}</p>}
                </div>
              </div>
            </td>
            {cols.map((c) => (
              <td key={c} className={cn(IF_TABLE.td, "text-right tabular-nums")}>{fmtPrice(toCents(u.subscribedOnData?.[c]))}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
