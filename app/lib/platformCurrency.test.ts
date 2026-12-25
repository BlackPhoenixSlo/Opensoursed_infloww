import { describe, expect, it } from "vitest";

import { fmtCents, fmtPrice } from "@/lib/format";
import { priceCurrency, priceText, signedText } from "@/lib/platformCurrency";
import { PLATFORMS, UNKNOWN_PLATFORM, type AccountPlatform } from "@/lib/platformTable";

const OWN_CURRENCY = ["privacy"];
const usd = PLATFORMS.map((p) => p.key).filter((k) => !OWN_CURRENCY.includes(k));
const own: (AccountPlatform | null)[] = [...PLATFORMS.map((p) => p.key).filter((k) => OWN_CURRENCY.includes(k)), UNKNOWN_PLATFORM, null];
const AMOUNTS = [0, 5, 100, 1250, 123_450, -500, null, undefined];

describe("a platform that bills in USD", () => {
  it.each(usd)("%s reads as before, whatever currency its row carries", (platform) => {
    for (const row of [undefined, null, {}, { currency: null }, { currency: "EUR" }]) {
      expect(priceCurrency(platform, row)).toBe("USD");
      for (const cents of AMOUNTS) {
        expect(priceText(platform, cents, row)).toBe(fmtPrice(cents));
        expect(priceText(platform, cents, row, fmtCents)).toBe(fmtCents(cents));
      }
    }
    expect(signedText(platform, "$5.50")).toBe("$5.50");
  });
});

describe("a platform whose currency is not known up front", () => {
  it.each(own)("%s shows the bare number without a currency on the row", (platform) => {
    for (const row of [undefined, null, {}, { currency: null }, { currency: "" }]) {
      expect(priceCurrency(platform, row)).toBeNull();
      expect(AMOUNTS.map((c) => priceText(platform, c, row))).toEqual(["0", "0.05", "1", "12.50", "1,234.50", "-5", "—", "—"]);
    }
    expect(priceText(platform, 1250, null, fmtCents)).toBe("13");
    expect(signedText(platform, "$5.50")).toBe("5.50");
    expect(signedText(platform, "")).toBe("");
  });

  it.each(own)("%s shows the sign of the row's own currency", (platform) => {
    expect(priceText(platform, 1250, { currency: "EUR" })).toBe("€12.50");
    expect(priceText(platform, 1250, { currency: "USD" })).toBe("$12.50");
  });
});
