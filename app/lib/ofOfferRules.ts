import type { MenuOption } from "@/lib/ofMirrorMenu";
import type { Ask } from "@/lib/ofMirrorWrites";
import { SELECT_MODEL } from "@/lib/ofWriteErrors";

export const MIN_DISCOUNT = 5;
export const MIN_SUBSCRIPTION_PRICE = 3;

export interface TrialForm {
  name: string;
  limit: number;
  expiration: number;
  duration: number;
}
export interface TrialBody {
  name: string;
  subscribe_counts: number;
  expire_days: number;
  subscribe_days: number;
}
export const TRIAL_DEFAULTS: TrialForm = { name: "", limit: 10, expiration: 7, duration: 7 };
export const trialBody = (f: TrialForm): TrialBody => ({ name: f.name.replace(/^ +/, ""), subscribe_counts: f.limit, expire_days: f.expiration, subscribe_days: f.duration });

export interface BundleForm {
  discount: number;
  duration: number;
}
export const bundleBody = (f: BundleForm) => ({ discount: f.discount, duration: f.duration });

export const plural = (n: number, unit: string) => `${n} ${unit}${n === 1 ? "" : "s"}`;
const range = (from: number, to: number, step = 1) => Array.from({ length: Math.floor((to - from) / step) + 1 }, (_, i) => from + i * step);
const opts = (values: number[], label: (n: number) => string): MenuOption[] => values.map((v) => ({ value: String(v), label: label(v) }));
const limitLabel = (n: number) => (n ? plural(n, "subscriber") : "No limits");
const expireLabel = (n: number) => (n ? plural(n, "day") : "No expiration");
export const daysHuman = (n: number) => (n < 30 ? plural(n, "day") : plural(Math.round(n / 30), "month"));

export const PROMO_LIMITS = opts([...range(0, 10), ...range(20, 100, 10)], limitLabel);
export const EXPIRATIONS = opts(range(0, 30), expireLabel);
export const PROMO_DURATIONS = opts(range(1, 30), (n) => plural(n, "day"));
export const TRIAL_LIMITS = opts([...range(0, 10), 50, 100], limitLabel);
export const TRIAL_DURATIONS = opts([1, 3, 7, 14, 30, 90, 180, 360], daysHuman);

export function discountOptions(price: number): MenuOption[] {
  const max = price > 0 ? Math.min(Math.floor((100 * (price - MIN_SUBSCRIPTION_PRICE)) / price), 100) : 0;
  return opts(range(MIN_DISCOUNT, Math.min(max, 95), 5), (n) => `${n}% discount`);
}
export const discountDisabled = (price: number) => (price * (100 - MIN_DISCOUNT)) / 100 < MIN_SUBSCRIPTION_PRICE;

export interface BundleSettings {
  canAddSubscriberByBundle?: false | { discounts?: Record<string, string>; durations?: Record<string, string> } | null;
  bundleMaxPrice?: number | null;
}
export function bundleOptions(settings: BundleSettings | undefined, existing: number[]): { discounts: MenuOption[]; durations: MenuOption[] } {
  const c = settings?.canAddSubscriberByBundle || {};
  const list = (o: Record<string, string> | undefined) => Object.entries(o ?? {}).map(([value, label]) => ({ value: String(Number(value)), label }));
  return { discounts: list(c.discounts), durations: list(c.durations).filter((d) => !existing.includes(Number(d.value))) };
}
export const NO_BUNDLES_LEFT = "OnlyFans offers no more subscription bundles for this page";
export const bundleAmount = (f: BundleForm, price: number) => Math.round(f.duration * price * (100 - f.discount)) / 100;
export function bundleBlock(o: { noModel?: boolean; settings: BundleSettings | undefined; discounts: MenuOption[]; durations: MenuOption[]; amount: number }): string {
  const max = Number(o.settings?.bundleMaxPrice ?? 0);
  if (o.noModel) return SELECT_MODEL;
  if (!o.settings) return "Loading OnlyFans' bundle options";
  if (!o.discounts.length || !o.durations.length) return NO_BUNDLES_LEFT;
  if (max && o.amount > max) return `Maximum bundle price is $${max}`;
  return "";
}
export const bundleHelp = (amount: number, durationLabel: string) => `Promotional subscription $${amount.toFixed(2)} for ${durationLabel}.`;

export interface Bundle {
  id?: number | string;
  price?: number | null;
  duration?: number | null;
  discount?: number | null;
}
export function bundleLabel(b: Bundle): { price: string; time: string; discount: string | null } {
  const months = b.duration ?? 0;
  return {
    price: `$${(b.price ?? 0).toFixed(2).replace(".00", "")} USD`,
    time: `total for ${months} ${months === 1 ? "month" : "months"}`,
    discount: b.discount ? `-${b.discount}%` : null,
  };
}

export const ASKS = {
  bundle: { title: "Delete subscription bundle", text: "Are you sure you want to delete this subscription bundle?", ok: "Delete" },
  campaign: { title: "Delete tracking link", text: "Are you sure you want to delete this tracking link?", ok: "Delete" },
  trial: { title: "Delete free trial link", text: "Are you sure you want to delete this trial link?", ok: "Delete" },
  trialFinished: { title: "Remove free trial link", text: "Are you sure you want to remove this trial link?", ok: "Remove" },
} satisfies Record<string, Ask>;
