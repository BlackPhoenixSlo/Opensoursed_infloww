import { RelayError } from "@/lib/relay";

export interface LeftCreatorMoney {
  currency?: string | null;
  sales: number;
  revenue_cents: number;
  gross_cents: number;
  net_cents: number;
  fee_cents?: number;
  net_missing_count?: number;
  fee_missing_count?: number;
  of_net_cents: number;
  of_gross_cents?: number;
  of_sales?: number;
}

export interface LeftCreatorCurrencySubtotal extends LeftCreatorMoney {
  currency: string;
}

export interface LeftCreatorMonth extends LeftCreatorMoney {
  month: string;
  mtd: boolean;
}

export interface LeftCreatorChatter {
  month: string;
  mtd: boolean;
  currency?: string | null;
  employee_id: number | null;
  employee_name: string | null;
  sales: number;
  gross_cents: number;
  net_cents: number;
  net_missing_count?: number;
}

export interface LeftCreatorArchive {
  account_id: string;
  name: string | null;
  platform: string;
  currency?: string | null;
  by_currency?: LeftCreatorCurrencySubtotal[];
  left_at: string | null;
  state?: "left" | "disconnected" | "deactivated";
  cell?: string | null;
  built_at: string | null;
  tx_count: number;
  gross_cents: number;
  net_cents: number;
  totals: Partial<LeftCreatorMoney>;
  months: LeftCreatorMonth[];
  chatters: LeftCreatorChatter[];
}

export interface LeftCreatorSalesResponse {
  creators: LeftCreatorArchive[];
}

export interface LeftCreatorsState {
  expanded: Record<string, boolean>;
  downloading: Record<string, boolean>;
  downloadError: Record<string, string>;
}

export type LeftCreatorsAction =
  | { type: "toggleExpand"; key: string }
  | { type: "downloadStart"; key: string }
  | { type: "downloadDone"; key: string }
  | { type: "downloadFailed"; key: string; message: string }
  | { type: "clearError"; key: string };

export const INITIAL_LEFT_CREATORS_STATE: LeftCreatorsState = {
  expanded: {},
  downloading: {},
  downloadError: {},
};

function omitKey<T>(rec: Record<string, T>, key: string): Record<string, T> {
  if (!(key in rec)) return rec;
  const next = { ...rec };
  delete next[key];
  return next;
}

export function leftCreatorsReducer(
  state: LeftCreatorsState,
  action: LeftCreatorsAction,
): LeftCreatorsState {
  switch (action.type) {
    case "toggleExpand":
      return {
        ...state,
        expanded: { ...state.expanded, [action.key]: !state.expanded[action.key] },
      };
    case "downloadStart":
      return {
        ...state,
        downloading: { ...state.downloading, [action.key]: true },
        downloadError: omitKey(state.downloadError, action.key),
      };
    case "downloadDone":
      return {
        ...state,
        downloading: { ...state.downloading, [action.key]: false },
      };
    case "downloadFailed":
      return {
        ...state,
        downloading: { ...state.downloading, [action.key]: false },
        downloadError: { ...state.downloadError, [action.key]: action.message },
      };
    case "clearError":
      return {
        ...state,
        downloadError: omitKey(state.downloadError, action.key),
      };
  }
}

export function archiveKey(c: Pick<LeftCreatorArchive, "account_id" | "left_at">): string {
  return `${c.account_id}::${c.left_at ?? "live"}`;
}

export function canDownload(state: LeftCreatorsState, key: string): boolean {
  return !state.downloading[key];
}

export function leftCreatorCsvPath(accountId: string, leftAt: string): string {
  const qs = new URLSearchParams({ left_at: leftAt }).toString();
  return `/admin/left-creators/${encodeURIComponent(accountId)}/sales.csv?${qs}`;
}

export function creatorCsvPath(c: Pick<LeftCreatorArchive, "account_id" | "left_at">): string {
  if (c.left_at) return leftCreatorCsvPath(c.account_id, c.left_at);
  return `/admin/backup/sales/sales.csv?${new URLSearchParams({ account_id: c.account_id }).toString()}`;
}

export function creatorStatusLabel(c: Pick<LeftCreatorArchive, "left_at" | "state">): string {
  if (c.left_at) return `Left ${c.left_at.slice(0, 10)}`;
  return c.state === "deactivated" ? "Deactivated" : "Disconnected";
}

export function creatorDisplayName(c: Pick<LeftCreatorArchive, "account_id" | "name">): string {
  return c.name?.trim() || c.account_id;
}

export function creatorTotals(c: LeftCreatorArchive): {
  sales: number;
  revenueCents: number;
  grossCents: number;
  netCents: number;
  netMissingCount: number;
  ofNetCents: number | null;
  currency: string | null;
  byCurrency: LeftCreatorCurrencySubtotal[];
} {
  const t = c.totals ?? {};
  const byCurrency = Array.isArray(c.by_currency) ? c.by_currency : [];
  const currency = typeof c.currency === "string" && c.currency
    ? c.currency
    : (typeof t.currency === "string" && t.currency
      ? t.currency
      : (byCurrency.length === 1 ? byCurrency[0].currency : null));
  return {
    sales: typeof t.sales === "number" ? t.sales : c.tx_count,
    revenueCents: typeof t.revenue_cents === "number" ? t.revenue_cents : c.gross_cents,
    grossCents: typeof t.gross_cents === "number" ? t.gross_cents : c.gross_cents,
    netCents: typeof t.net_cents === "number" ? t.net_cents : c.net_cents,
    netMissingCount: typeof t.net_missing_count === "number" ? t.net_missing_count : 0,
    ofNetCents: typeof t.of_net_cents === "number" ? t.of_net_cents : null,
    currency,
    byCurrency,
  };
}

export function isForbiddenError(err: unknown): boolean {
  if (err instanceof RelayError) return err.status === 403 || err.status === 401 || err.status === 404;
  if (err && typeof err === "object" && "status" in err) {
    const s = (err as { status?: unknown }).status;
    return s === 403 || s === 401 || s === 404;
  }
  return false;
}
