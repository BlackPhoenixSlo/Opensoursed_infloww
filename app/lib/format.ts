const wholeFormat = new Intl.NumberFormat("en-US");
const localIntFormat = new Intl.NumberFormat();
const priceFormats = { 0: new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 }), 2: new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) };
const DATE_SHORT = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
const DATE_TIME = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
const TIME_ONLY = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" });

export function fmtCents(c: number | null | undefined): string {
  if (c == null || Number.isNaN(c)) return "—";
  const d = Math.round(Math.abs(c) / 100);
  return `${c < 0 && d > 0 ? "-" : ""}$${wholeFormat.format(d)}`;
}

export const isLoss = (c: number): boolean => fmtCents(c).startsWith("-");

export function fmtPrice(cents: number | null | undefined, exact = false): string {
  if (cents == null || Number.isNaN(cents)) return "—";
  const c = Math.sign(cents) * Math.round(Math.abs(cents));
  const digits = exact || c % 100 !== 0 ? 2 : 0;
  const s = priceFormats[digits].format(Math.abs(c) / 100);
  return `${c < 0 ? "-" : ""}$${s}`;
}

const currencyFormats = new Map<string, Intl.NumberFormat>();
const currencyFormat = (currency: string) => {
  let f = currencyFormats.get(currency);
  if (!f) currencyFormats.set(currency, (f = new Intl.NumberFormat("en-US", { style: "currency", currency })));
  return f;
};

export const minorDigits = (currency: string): number => currencyFormat(currency).resolvedOptions().maximumFractionDigits!;

export function fmtMoney(cents: number | null | undefined, currency: string): string {
  if (cents == null || Number.isNaN(cents)) return "—";
  return currencyFormat(currency).format(Math.round(cents) / 10 ** minorDigits(currency));
}

export function plainAmount(cents: number, currency: string): string {
  const digits = minorDigits(currency);
  return (cents / 10 ** digits).toFixed(digits);
}

export function money(
  cents: number | null | undefined, currency: string | null, usd: (c: number | null | undefined) => string = fmtPrice,
): string {
  if (currency == null) return "—";
  return currency === "USD" ? usd(cents) : fmtMoney(cents, currency);
}

export interface Subtotal { currency: string; cents: number }

export function mergeSubtotals(lists: (Subtotal[] | null | undefined)[]): Subtotal[] {
  const by = new Map<string, number>();
  for (const s of lists.flatMap((l) => l ?? [])) by.set(s.currency, (by.get(s.currency) ?? 0) + s.cents);
  return [...by].map(([currency, cents]) => ({ currency, cents }))
    .sort((a, b) => Number(b.currency === "USD") - Number(a.currency === "USD") || a.currency.localeCompare(b.currency));
}

export function subtotalsOf(parts: ({ subtotals?: Subtotal[] } | null | undefined)[]): { subtotals?: Subtotal[] } {
  return parts.some((p) => p?.subtotals) ? { subtotals: mergeSubtotals(parts.map((p) => p?.subtotals)) } : {};
}

type Priced = { currency?: string | null; rows?: readonly unknown[]; subtotals?: readonly Subtotal[] | null };
export const codeOf = (p: { currency?: string | null }): string | null => (p.currency === undefined ? "USD" : p.currency);
const holdsMoney = (p: Priced) =>
  (p.rows === undefined && p.subtotals == null) || !!p.rows?.length || !!p.subtotals?.some((s) => s.cents !== 0);

export function currencyOf(parts: readonly Priced[]): { currency?: string | null } {
  if (!parts.some((p) => p.currency !== undefined)) return {};
  const priced = parts.filter(holdsMoney);
  const codes = new Set((priced.length ? priced : parts).map(codeOf)
    .filter((c): c is string => c !== null));
  return { currency: codes.size === 1 ? [...codes][0] : null };
}

export function sameCurrencyParts<T extends Priced>(parts: readonly T[]): readonly T[] {
  return currencyOf(parts).currency === null ? parts.filter((p) => (p.currency ?? "USD") === "USD") : parts;
}

export const OTHER_CURRENCIES = "Other currencies, each in its own currency, never converted or added to the USD figure";

export function otherSubtotalList(subs: Subtotal[] | null | undefined, own: string | null = "USD"): Subtotal[] {
  return mergeSubtotals([subs]).filter((s) => s.currency !== own && s.cents !== 0);
}

export function otherSubtotals(subs: Subtotal[] | null | undefined, own: string | null = "USD"): string {
  return otherSubtotalList(subs, own).map((s) => fmtMoney(s.cents, s.currency)).join(" · ");
}

export function fmtCentsBlankZero(c: number | null | undefined): string {
  if (c == null || c === 0 || Number.isNaN(c)) return "—";
  return fmtCents(c);
}

export function dollarsToCents(raw: string): number | null {
  const n = Number(raw);
  return raw.trim() === "" || !Number.isFinite(n) || n < 0 ? null : Math.round(n * 100);
}

export const currencySign = (currency: string): string =>
  currency === "USD" ? "$" : currencyFormat(currency).formatToParts(0).find((p) => p.type === "currency")!.value;

export function fmtSpend(cents: number, currency = "USD"): string {
  const whole = Math.round(cents / 10 ** minorDigits(currency));
  const sign = currencySign(currency);
  return whole > 9_999 ? `${sign}${Math.round(whole / 100) / 10}k` : `${sign}${wholeFormat.format(whole)}`;
}

export function fmtInt(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return "—";
  return localIntFormat.format(n);
}

export function fmtDuration(sec: number | null | undefined): string {
  if (!sec || sec <= 0) return "";
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = String(Math.floor(sec % 60)).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}

export function fmtReplyTime(sec: number | null): string {
  if (sec == null) return "—";
  const s = Math.round(sec);
  if (s < 60) return `${s}s`;
  const two = (n: number) => String(n).padStart(2, "0");
  if (s < 3600) return `${Math.floor(s / 60)}m ${two(s % 60)}s`;
  return `${Math.floor(s / 3600)}h ${two(Math.floor((s % 3600) / 60))}m`;
}

export interface Growth { text: string; dir: "up" | "down" | null }
export function growthOf(cur: number, prev: number | null | undefined): Growth {
  if (prev == null || !(prev > 0)) return { text: "-", dir: null };
  if (cur === prev) return { text: "0.00%", dir: null };
  const g = (cur - prev) / prev;
  const text = `${priceFormats[2].format(Math.abs(g * 100))}%`;
  return { text, dir: g > 0 ? "up" : "down" };
}

export function fmtAgo(iso: string | null | undefined, now = Date.now()): string | null {
  if (!iso) return null;
  const then = new Date(iso).getTime();
  if (!Number.isFinite(then)) return null;
  const secs = Math.round((now - then) / 1000);
  if (secs < 0) return "soon";
  if (secs < 60) return `${secs}s ago`;
  const mins = Math.round(secs / 60);
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 24) return `${hrs} h ago`;
  return `${Math.round(hrs / 24)} d ago`;
}

export function parseUtc(s: string | null | undefined): Date | null {
  if (!s) return null;
  // The relay writes zone-less utcnow() stamps: read them as UTC, not the browser's zone.
  const naive = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}/.test(s) && !/(Z|[+-]\d{2}:?\d{2})$/i.test(s);
  const d = new Date(naive ? `${s.replace(" ", "T")}Z` : s);
  return Number.isNaN(d.getTime()) ? null : d;
}

const fmtAt = (f: Intl.DateTimeFormat, iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "Invalid Date" : f.format(d);
};

export function fmtDateShort(iso: string): string {
  return fmtAt(DATE_SHORT, iso);
}

export function fmtDateTime(iso: string | null): string {
  if (!iso) return "—";
  return fmtAt(DATE_TIME, iso);
}

export function localWhen(iso: string): string {
  const d = new Date(iso);
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  const city = (tz.split("/").pop() ?? tz).replace(/_/g, " ");
  const day = d.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
  const time = d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  return `${day} ${time} (${city})`;
}

export function fmtTimeOnly(iso: string | null): string {
  if (!iso) return "—";
  return fmtAt(TIME_ONLY, iso);
}

export function clockTime(d: Date): string {
  return CLOCK.format(d).toLowerCase();
}
const CLOCK = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit" });

export function rosterUnreadText(unread: number): string {
  return unread > 99 ? "99+" : String(unread);
}
