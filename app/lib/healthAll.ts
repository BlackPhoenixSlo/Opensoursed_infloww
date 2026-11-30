import type { AvatarHealth } from "@/components/ui/AccountAvatarPicture";
import { cellMode } from "@/lib/cellFlag";
import { groupByCell } from "@/lib/cellInbox";
import { loadCellMap } from "@/lib/cellMap";
import { relay } from "@/lib/relay";

export interface HealthAllResp {
  ok: boolean;
  accounts: Array<{
    account_id: string;
    nickname?: string | null;
    ok: boolean;
    name?: string;
    profile?: AvatarHealth["profile"];
    error?: string;
    timed_out?: boolean;
    message?: string;
    upstream_body?: string;
    upstream_status?: number;
    proxy?: { label?: string | null; url?: string | null } | null;
  }>;
}

const PATH = "/health?all_accounts=1";

// Not askCells: its paint deadline is shorter than the relay's probe budget, and a slow probe must not grey the inbox.
export async function fetchHealthAll(): Promise<HealthAllResp> {
  if (!cellMode()) return relay.get<HealthAllResp>(PATH);
  const m = await loadCellMap();
  const groups = groupByCell(m.accounts.map((a) => a.account_id), m);
  const answers = await Promise.allSettled(groups.map(([cell]) => relay.get<HealthAllResp>(PATH, { cellId: cell })));
  return mergeCellHealth(groups, answers);
}

export function mergeCellHealth(
  groups: readonly (readonly [string, readonly string[]])[], answers: readonly PromiseSettledResult<HealthAllResp>[],
): HealthAllResp {
  const failed = answers.find((a): a is PromiseRejectedResult => a.status === "rejected");
  if (failed && answers.every((a) => a.status === "rejected")) throw failed.reason;
  const accounts = groups.flatMap(([, ids], i) => {
    const a = answers[i];
    if (a?.status !== "fulfilled") return [];
    const placed = new Set(ids);
    return (a.value.accounts ?? []).filter((r) => placed.has(r.account_id));
  });
  return { ok: !failed && accounts.length > 0 && accounts.every((r) => r.ok), accounts };
}
