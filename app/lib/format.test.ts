import { describe, expect, it, vi } from "vitest";

import {
  currencyOf, currencySign, dollarsToCents, fmtAgo, fmtSpend, fmtCents, fmtDateShort, fmtDateTime, fmtDuration, fmtInt, fmtMoney, fmtPrice, fmtTimeOnly, growthOf, mergeSubtotals, money, otherSubtotals, parseUtc,
  plainAmount, rosterUnreadText,
} from "./format";

describe("fmtDuration", () => {
  it("renders m:ss", () => {
    expect(fmtDuration(599)).toBe("9:59");
    expect(fmtDuration(300)).toBe("5:00");
    expect(fmtDuration(25)).toBe("0:25");
  });

  it("renders h:mm:ss from an hour up", () => {
    expect(fmtDuration(3600)).toBe("1:00:00");
    expect(fmtDuration(3725)).toBe("1:02:05");
    expect(fmtDuration(3599)).toBe("59:59");
  });

  it("floors fractional seconds rather than rounding into the next minute", () => {
    expect(fmtDuration(59.9)).toBe("0:59");
  });

  it("returns a FALSY empty string for absent/zero, so callers can fall back", () => {
    expect(fmtDuration(0)).toBe("");
    expect(fmtDuration(-5)).toBe("");
    expect(fmtDuration(null)).toBe("");
    expect(fmtDuration(undefined)).toBe("");
  });
});

describe("fmtAgo", () => {
  const at = (secsAgo: number) => new Date(Date.now() - secsAgo * 1000).toISOString();

  it("coarsens as it gets older", () => {
    expect(fmtAgo(at(12))).toBe("12s ago");
    expect(fmtAgo(at(5 * 60))).toBe("5 min ago");
    expect(fmtAgo(at(3 * 3600))).toBe("3 h ago");
    expect(fmtAgo(at(2 * 86400))).toBe("2 d ago");
  });

  it("returns null (render nothing) for absent or unparseable stamps", () => {
    expect(fmtAgo(null)).toBeNull();
    expect(fmtAgo(undefined)).toBeNull();
    expect(fmtAgo("not a date")).toBeNull();
  });

  it("reads a future stamp as 'soon' rather than negative time", () => {
    expect(fmtAgo(at(-120))).toBe("soon");
  });
});

describe("parseUtc", () => {
  it("reads a zone-less relay stamp as UTC, keeps a zoned stamp and a date alone, and refuses junk", () => {
    expect(parseUtc("2026-10-19T23:30:00")?.toISOString()).toBe("2026-10-19T23:30:00.000Z");
    expect(parseUtc("2026-10-19 23:30:00.123456")?.toISOString()).toBe("2026-10-19T23:30:00.123Z");
    expect(parseUtc("2026-10-19T23:30:00+02:00")?.toISOString()).toBe("2026-10-19T21:30:00.000Z");
    expect(parseUtc("2026-10-19T23:30:00Z")?.toISOString()).toBe("2026-10-19T23:30:00.000Z");
    expect(parseUtc("2026-10-19")?.toISOString()).toBe("2026-10-19T00:00:00.000Z");
    expect(parseUtc("nope")).toBeNull();
    expect(parseUtc(null)).toBeNull();
  });
});

describe("money: fmtCents (aggregates) and fmtPrice (unit prices)", () => {
  it("fmtCents is whole dollars with commas at every size, like the dashboard", () => {
    expect(fmtCents(28126)).toBe("$281");
    expect(fmtCents(8629)).toBe("$86");
    expect(fmtCents(13500)).toBe("$135");
    expect(fmtCents(1113468)).toBe("$11,135");
    expect(fmtCents(100587500)).toBe("$1,005,875");
    expect(fmtCents(0)).toBe("$0");
    expect(fmtCents(-28126)).toBe("-$281");
  });
  it("fmtPrice keeps real cents, drops .00, never rounds", () => {
    expect(fmtPrice(1999)).toBe("$19.99");
    expect(fmtPrice(4000)).toBe("$40");
    expect(fmtPrice(125022)).toBe("$1,250.22");
  });
  it("fmtPrice keeps an average's cents (rounded to the cent) and reads a missing one as —", () => {
    expect(fmtPrice(8642.4)).toBe("$86.42");
    expect(fmtPrice(25000 / 168)).toBe("$1.49");
    expect(fmtPrice(-1240)).toBe("-$12.40");
    expect(fmtPrice(100.5)).toBe("$1.01");
    expect(fmtPrice(-100.5)).toBe("-$1.01");
    expect(fmtPrice(null)).toBe("—");
    expect(fmtPrice(undefined)).toBe("—");
    expect(fmtPrice(Number.NaN)).toBe("—");
  });
  it("fmtMoney reuses one formatter per currency (drawer charts format hundreds of prices per chat open)", () => {
    fmtMoney(100, "EUR");
    const made = vi.spyOn(Intl, "NumberFormat");
    try {
      for (let i = 0; i < 50; i++) fmtMoney(i * 100, "EUR");
      expect(fmtMoney(123456, "EUR")).toBe("€1,234.56");
      expect(made).not.toHaveBeenCalled();
    } finally {
      made.mockRestore();
    }
  });
  it("reuses cached Intl formatters in date, int, spend, and growth helpers", () => {
    const iso = "2026-10-19T14:35:00Z";
    fmtDateShort(iso);
    fmtDateTime(iso);
    fmtTimeOnly(iso);
    fmtSpend(12345);
    fmtInt(12345);
    growthOf(150, 100);
    const dtf = vi.spyOn(Intl, "DateTimeFormat");
    const nf = vi.spyOn(Intl, "NumberFormat");
    const toLoc = vi.spyOn(Date.prototype, "toLocaleString");
    const toLocD = vi.spyOn(Date.prototype, "toLocaleDateString");
    const toLocT = vi.spyOn(Date.prototype, "toLocaleTimeString");
    try {
      expect(fmtDateShort(iso)).toBeTruthy();
      expect(fmtDateTime(iso)).toBeTruthy();
      expect(fmtTimeOnly(iso)).toBeTruthy();
      expect(fmtSpend(12345)).toBe("$123");
      expect(fmtInt(12345)).toBeTruthy();
      expect(growthOf(150, 100)).toEqual({ text: "50.00%", dir: "up" });
      expect(dtf).not.toHaveBeenCalled();
      expect(nf).not.toHaveBeenCalled();
      expect(toLoc).not.toHaveBeenCalled();
      expect(toLocD).not.toHaveBeenCalled();
      expect(toLocT).not.toHaveBeenCalled();
    } finally {
      dtf.mockRestore();
      nf.mockRestore();
      toLoc.mockRestore();
      toLocD.mockRestore();
      toLocT.mockRestore();
    }
  });
  it("returns Invalid Date without throwing RangeError on unparsable date strings", () => {
    expect(fmtDateShort("not-a-date")).toBe("Invalid Date");
    expect(fmtDateTime("not-a-date")).toBe("Invalid Date");
    expect(fmtTimeOnly("not-a-date")).toBe("Invalid Date");
    expect(fmtDateTime(null)).toBe("—");
    expect(fmtTimeOnly(null)).toBe("—");
  });
});

describe("dollarsToCents (MessageDashboardFilters' and MessageDashboardForm's `toCents`, moved)", () => {
  function legacyToCents(raw: string): number | null {
    const n = Number(raw);
    return raw.trim() === "" || !Number.isFinite(n) || n < 0 ? null : Math.round(n * 100);
  }
  const rows: [string, number | null][] = [
    ["9.99", 999], ["", null], ["  ", null], ["abc", null], ["0.005", 1], ["1,000", null], ["-5", null], ["0", 0],
    ["10", 1000],
  ];
  it.each(rows)("%j → %j", (raw, want) => {
    expect(dollarsToCents(raw)).toBe(want);
    expect(dollarsToCents(raw)).toBe(legacyToCents(raw));
  });
});

describe("fmtCents stands in for CustomsTab's `money`", () => {
  function legacyMoney(cents: number | null | undefined): string {
    if (cents == null) return "—";
    return fmtCents(cents);
  }
  const rows: (number | null | undefined)[] = [null, undefined, Number.NaN, 0, -1, -49, -51, -1250, 49, 50, 150, 123456, 0.4];
  it.each(rows)("%s", (c) => {
    expect(fmtCents(c)).toBe(legacyMoney(c));
  });
});

describe("rosterUnreadText", () => {
  it.each<[number, string]>([
    [3, "3"],
    [25, "25"],
    [99, "99"],
    [100, "99+"],
    [250, "99+"],
  ])("%i → %s (exact, never \"N+\"; \"99+\" past 99)", (n, want) => {
    expect(rosterUnreadText(n)).toBe(want);
  });
});

describe("fmtMoney", () => {
  it.each([
    [123456, "USD", "$1,234.56"],
    [261, "EUR", "€2.61"],
    [-80, "EUR", "-€0.80"],
    [1050, "BRL", "R$10.50"],
    [1234, "CLP", "CLP 1,234"],
    [0, "CLP", "CLP 0"],
    [500, "XYZ", "XYZ 5.00"],
    [1234, "JPY", "¥1,234"],
    [12345, "KWD", "KWD 12.345"],
    [null, "EUR", "—"],
  ] as const)("%s %s → %s", (cents, currency, want) => {
    expect(fmtMoney(cents, currency).replace(/\u00a0/g, " ")).toBe(want);
  });

  it("never prints a bare $ for a non-USD code", () => {
    for (const code of ["EUR", "BRL", "CLP", "XYZ"]) expect(fmtMoney(100, code)).not.toMatch(/(^|[^A-Z])\$/);
  });

  it("plainAmount takes the currency's own minor digits, an unlisted 2-digit code included", () => {
    expect([plainAmount(12345, "USD"), plainAmount(500, "XYZ"), plainAmount(1234, "CLP"), plainAmount(12345, "KWD")])
      .toEqual(["123.45", "5.00", "1234", "12.345"]);
  });

  it("money: USD through the legacy formatter, any other code through fmtMoney, no code is unknown", () => {
    expect(money(123456, "USD")).toBe(fmtPrice(123456));
    expect(money(123456, "USD", fmtCents)).toBe("$1,235");
    expect(money(261, "EUR")).toBe("€2.61");
    expect(money(261, null)).toBe("—");
  });

  it("leaves fmtCents the USD path", () => {
    expect(fmtCents(123456)).toBe("$1,235");
  });
});

describe("subtotals", () => {
  it("merges per currency, never across, USD first", () => {
    expect(mergeSubtotals([
      [{ currency: "USD", cents: 100 }, { currency: "EUR", cents: 261 }],
      undefined,
      [{ currency: "BRL", cents: 50 }, { currency: "EUR", cents: 80 }, { currency: "USD", cents: 5 }],
    ])).toEqual([{ currency: "USD", cents: 105 }, { currency: "BRL", cents: 50 }, { currency: "EUR", cents: 341 }]);
  });

  it("otherSubtotals lists the non-USD, non-zero ones in their own currency", () => {
    expect(otherSubtotals([{ currency: "USD", cents: 100 }, { currency: "EUR", cents: 261 },
      { currency: "CLP", cents: 0 }, { currency: "CLP", cents: 1234 }]).replace(/\u00a0/g, " ")).toBe("CLP 1,234 · €2.61");
    expect(otherSubtotals([{ currency: "USD", cents: 100 }])).toBe("");
    expect(otherSubtotals(undefined)).toBe("");
  });
});

describe("currencyOf: one currency only when every part with money agrees", () => {
  const usd = (cents: number) => ({ currency: "USD", cents });
  const eur = (cents: number) => ({ currency: "EUR", cents });
  it.each([
    ["no part names a currency", [{ rows: [] }], {}],
    ["all EUR", [{ currency: "EUR" }, { currency: "EUR" }], { currency: "EUR" }],
    ["USD and EUR rows disagree", [{ currency: "USD", rows: [1] }, { currency: "EUR", rows: [1] }], { currency: null }],
    ["a part without money doesn't vote", [{ currency: "USD", rows: [], subtotals: [usd(0)] }, { currency: "EUR", rows: [1] }],
      { currency: "EUR" }],
    ["subtotals count as money", [{ currency: "USD", subtotals: [usd(5)] }, { currency: "EUR", subtotals: [eur(9)] }], { currency: null }],
    ["no part holds money: every part votes", [{ currency: "USD", rows: [] }, { currency: "EUR", rows: [] }], { currency: null }],
    ["a mixed Creator (null) is not a vote", [{ currency: "EUR" }, { currency: null }], { currency: "EUR" }],
    ["a part without currency is USD", [{ currency: "EUR" }, {}], { currency: null }],
  ])("%s", (_name, parts, want) => {
    expect(currencyOf(parts)).toEqual(want);
  });
});

describe("currencySign", () => {
  it.each([["USD", "$"], ["EUR", "€"], ["BRL", "R$"]])("%s -> %s", (cur, out) => {
    expect(currencySign(cur)).toBe(out);
  });
});

describe("fmtSpend", () => {
  it.each([
    [2400, undefined, "$24"],
    [2400, "EUR", "€24"],
    [1_234_500, "USD", "$12.3k"],
    [1_234_500, "BRL", "R$12.3k"],
    [2400, "JPY", "¥2,400"],
  ])("%i %s -> %s", (cents, cur, out) => {
    expect(fmtSpend(cents, cur)).toBe(out);
  });
});
