// OF's minimum message price ("Minimum $3 USD or free").
export const MIN_PRICE = 3;
export const PRICE_NOTE = "Minimum $3 USD or free";

export function priceNote(price: number | null): string | null {
  return price != null && price > 0 && price < MIN_PRICE ? PRICE_NOTE : null;
}

export const VAULT_PICK_MAX = 40;

export function readPrice(value: string): number | null {
  const s = value.trim().replace(/^\$\s*/, "");
  if (!s) return 0;
  if (!/^\d+(?:\.\d{1,2})?$/.test(s)) return null;
  const n = Number(s);
  return n === 0 || n >= MIN_PRICE ? n : null;
}
