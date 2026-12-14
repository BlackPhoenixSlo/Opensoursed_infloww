import { BRAND_NAME } from "@/lib/brand";
import { cellMode } from "@/lib/cellFlag";
import { cellIsQuiet, cellScopeToken, eachCellSettled } from "@/lib/cellMap";
import { mergeProxies } from "@/lib/cellMerges";
import { relay, type AccountMeta, type PoolSlot, type ProxyMeta, type ProxyPool, type RelayContext } from "@/lib/relay";

export type ProxyChoice = { type: "infloww" } | { type: "none" } | { type: "custom"; label: string; ok: boolean | null; cell?: string };

export const PROXY_TARGET_REQUIRED = "Add or test a proxy from a Creator to choose its Cell.";

export type CellAccount = AccountMeta & { cell?: string };
export type CellProxy = ProxyMeta & { cell?: string };

export function proxyTarget(accountId?: string, cellId?: string): RelayContext {
  if (accountId) return { cellAccountId: accountId };
  if (cellId) return { cellId };
  if (cellMode()) throw new Error(PROXY_TARGET_REQUIRED);
  return { cellId: null };
}

export const cellRowKey = (cell: string | undefined, id: string) => JSON.stringify([cell, id]);

export const POOL_LABEL = `${BRAND_NAME} pool`;

export const slotLabel = ({ cell, slot }: Pick<PoolSlot, "cell" | "slot">) => cell ? `${cell} slot ${slot}` : `slot ${slot}`;

export interface ProxiesCellCache<T> {
  scope: string;
  answers: Record<string, T>;
}

export async function readProxies<T extends { proxies: CellProxy[]; accounts?: Pick<CellAccount, "id" | "cell">[]; pool?: ProxyPool }>(
  opts?: { exclude?: boolean; prior?: T & { cellProxies?: ProxiesCellCache<T> } },
): Promise<T & { excludedCells?: string[]; cellProxies?: ProxiesCellCache<T> }> {
  if (!cellMode()) return relay.get<T>("/admin/proxies", undefined);
  const settled = await eachCellSettled(async (cell, signal) => {
    const list = await relay.get<T>("/admin/proxies", { cellId: cell }, signal);
    return {
      ...list, proxies: list.proxies.map((p) => ({ ...p, cell })),
      ...(list.accounts ? { accounts: list.accounts.map((a) => ({ ...a, cell })) } : {}),
      ...(list.pool?.proxies ? { pool: { ...list.pool, proxies: list.pool.proxies.map((r) => ({ ...r, cell })) } } : {}),
    };
  }, opts);
  const scope = cellScopeToken() ?? "";
  const prior = opts?.prior?.cellProxies?.scope === scope ? opts.prior.cellProxies.answers : {};
  const failed = settled.filter((s) => !s.ok);
  const hard = failed.find((s) => !opts?.exclude || (!s.down && !s.late));
  const answers: Record<string, T> = {};
  const excludedCells: string[] = [];
  for (const s of settled) {
    if (s.ok) answers[s.cell] = s.value;
    else if (prior[s.cell] && cellIsQuiet(s.cell)) answers[s.cell] = prior[s.cell];
    else excludedCells.push(s.cell);
  }
  const parts = Object.values(answers);
  if (hard) throw hard.error;
  if (failed.length && !parts.length) {
    if (opts?.exclude && failed.every((s) => cellIsQuiet(s.cell))) {
      return { proxies: [], accounts: [], excludedCells, cellProxies: { scope, answers } } as unknown as T & {
        excludedCells?: string[]; cellProxies?: ProxiesCellCache<T>;
      };
    }
    throw failed[0].error;
  }
  return { ...mergeProxies<T>(parts), excludedCells, cellProxies: { scope, answers } };
}

export interface ProxyList {
  proxies: CellProxy[];
  pool: ProxyPool;
}

export const proxyUseCount = (p: Pick<CellProxy, "assigned_account_ids">) => p.assigned_account_ids?.length ?? 0;

export const unusedFirst = <P extends Pick<CellProxy, "assigned_account_ids">>(proxies: P[]) =>
  [...proxies].sort((a, b) => proxyUseCount(a) - proxyUseCount(b));

export function currentProxy(list: ProxyList | undefined, accountId: string): ProxyChoice {
  if (list?.pool?.account_ids.includes(accountId)) return { type: "infloww" };
  const bound = list?.proxies.find((p) => p.assigned_account_ids?.includes(accountId));
  return bound ? { type: "custom", label: bound.label, ok: true, ...(bound.cell ? { cell: bound.cell } : {}) } : { type: "none" };
}

export async function bindPoolProxy(accountId: string) {
  await relay.post("/admin/proxy-pool/assign", { account_id: accountId }, proxyTarget(accountId));
}

export type ProxyOp =
  | { op: "bindPool" }
  | { op: "unbindPool" }
  | { op: "unbind"; label: string }
  | { op: "assign"; label: string }
  | { op: "reload" };

export function proxyOps(current: ProxyChoice, next: ProxyChoice): ProxyOp[] {
  if (next.type === "infloww") return current.type === "infloww" ? [] : [{ op: "bindPool" }, { op: "reload" }];
  const oldLabel = current.type === "custom" ? current.label : undefined;
  const nextLabel = next.type === "custom" ? next.label : undefined;
  if (current.type === next.type && oldLabel === nextLabel) return [];
  const ops: ProxyOp[] = [];
  if (current.type === "infloww") ops.push({ op: "unbindPool" });
  if (oldLabel) ops.push({ op: "unbind", label: oldLabel });
  if (nextLabel) ops.push({ op: "assign", label: nextLabel });
  ops.push({ op: "reload" });
  return ops;
}

async function runOp(accountId: string, o: ProxyOp) {
  switch (o.op) {
    case "bindPool": return bindPoolProxy(accountId);
    case "unbindPool": return relay.post("/admin/proxy-pool/unbind", { account_id: accountId }, proxyTarget(accountId));
    case "unbind": return relay.post(`/admin/proxies/${encodeURIComponent(o.label)}/unbind`, { account_id: accountId },
      proxyTarget(accountId));
    case "assign": return assignProxy(o.label, accountId);
    case "reload": return reloadSession(accountId);
  }
}

export async function assignProxy(label: string, accountId: string) {
  await relay.post("/admin/proxies/assign", { label, account_id: accountId }, proxyTarget(accountId));
}

export function reloadSession(accountId: string) {
  return relay.post(`/admin/reload-session?account_id=${encodeURIComponent(accountId)}`);
}

// A wrong proxy on a Creator can get the account banned: calls run one at a time, in order, a failure stops the rest.
export async function applyProxy(accountId: string, current: ProxyChoice, next: ProxyChoice) {
  for (const o of proxyOps(current, next)) await runOp(accountId, o);
}

export async function attachDefaultProxy(accountId: string): Promise<boolean> {
  const list = await relay.get<ProxyList>("/admin/proxies", proxyTarget(accountId));
  if (!list.pool?.size || currentProxy(list, accountId).type === "custom") return false;
  await bindPoolProxy(accountId);
  return true;
}
