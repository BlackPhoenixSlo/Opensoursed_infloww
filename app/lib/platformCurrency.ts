import { fmtPrice, money } from "@/lib/format";
import { platformRow, type AccountPlatform } from "@/lib/platformTable";

type MaybePlatform = AccountPlatform | null | undefined;
export type Priced = { currency?: string | null } | null;

export function priceCurrency(platform: MaybePlatform, row?: Priced): string | null {
  const known = platformRow(platform);
  if (known && !("priceCurrency" in known)) return "USD";
  return row?.currency || null;
}

export const signedText = (platform: MaybePlatform, usdText: string): string =>
  priceCurrency(platform) ? usdText : usdText.replace("$", "");

export function priceText(
  platform: MaybePlatform, cents: number | null | undefined, row?: Priced,
  usd: (c: number | null | undefined) => string = fmtPrice,
): string {
  const currency = priceCurrency(platform, row);
  return currency ? money(cents, currency, usd) : signedText(platform, usd(cents));
}
