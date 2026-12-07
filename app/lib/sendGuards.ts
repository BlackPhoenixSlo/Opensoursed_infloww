// OF's minimum message price ("Minimum $3 USD or free").
export const MIN_PRICE = 3;
export const PRICE_NOTE = "Minimum $3 USD or free";

export function priceNote(price: number | null): string | null {
  return price != null && price > 0 && price < MIN_PRICE ? PRICE_NOTE : null;
}
