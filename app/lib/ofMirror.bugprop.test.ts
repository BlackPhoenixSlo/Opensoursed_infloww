import fc from "fast-check";
import { describe, expect, it } from "vitest";

import { attributionAsks } from "@/components/chat/attributionRefresh";
import { ALERT_FRESH_MS, SALE_SOUND_FRESH_MS, alertFresh, saleSoundFresh } from "./alertFresh";
import {
  CAP_RELAY_METHODS,
  UNKNOWN_PLATFORM_REASON,
  capForRefusal,
  capabilityPresentation,
} from "./capabilityPresentation";
import { codeOf, currencyOf } from "./format";
import { colorClass } from "./ofMirrorFormat";
import { COLORS } from "./ofRichTokens";
import { PLATFORMS } from "./platformTable";
import { isPlatformLacks, namesLack, plainRefusal, platformRefusalText } from "./refusalDetail";
import { fanInboxGroup, groupOf, pickEveryModel, type InboxModel } from "./splitInbox";

const FC_OPTS = { seed: 20261216, numRuns: Number(process.env.FC_RUNS) || 80 };

const capArb = fc.stringMatching(/^[a-z][a-z0-9_]{2,14}$/);

describe("refusalDetail, alertFresh, splitInbox, format, and ofMirrorFormat bug properties", () => {
  it("8f204e33b5 namesLack requires platform_lacks detail so bare 501 stays uncertain", () => {
    fc.assert(
      fc.property(capArb, (cap) => {
        const bare501 = { status: 501, body: { detail: "not_implemented" } };
        expect(namesLack(bare501)).toBe(false);
        expect(isPlatformLacks(bare501)).toBe(true);

        const lacks501 = { status: 501, body: { detail: `platform_lacks:${cap}` } };
        expect(namesLack(lacks501)).toBe(true);
        expect(isPlatformLacks(lacks501)).toBe(true);

        const non501Lacks = { status: 400, body: { detail: `platform_lacks:${cap}` } };
        expect(namesLack(non501Lacks)).toBe(true);
      }),
      FC_OPTS,
    );
  });

  it("04f08022f2 platformRefusalText translates not_built codes to capability tooltip copy across platforms", () => {
    const allMethods = Object.values(CAP_RELAY_METHODS).flat();
    const allPlatforms = PLATFORMS.map((p) => p.key);
    fc.assert(
      fc.property(
        fc.constantFrom(...allMethods),
        fc.constantFrom(...allPlatforms),
        (method, platform) => {
          const code = `not_built:${method}`;
          const cap = capForRefusal(code);
          if (!cap) return;
          const pres = capabilityPresentation(platform, cap);
          if (pres.mode !== "show") {
            const text = platformRefusalText(code, platform);
            expect(text).toBe(pres.reason);
            expect(text).not.toContain("not_built:");
          }
        },
      ),
      FC_OPTS,
    );
  });

  it("ed40fc87db plainRefusal translates platform_unknown and raw lack codes while keeping code", () => {
    fc.assert(
      fc.property(capArb, (cap) => {
        const unk = plainRefusal({ status: 501, body: { detail: `platform_unknown:${cap}` } }, null);
        expect(unk).toEqual({ text: UNKNOWN_PLATFORM_REASON, code: `platform_unknown:${cap}` });

        const lacks = plainRefusal({ status: 501, body: { detail: `platform_lacks:${cap}` } }, null);
        expect(lacks).not.toBeNull();
        expect(lacks!.code).toBe(`platform_lacks:${cap}`);
        expect(lacks!.text).toContain(": not on this platform");
        expect(lacks!.text).not.toContain("platform_lacks:");
      }),
      FC_OPTS,
    );
  });

  it("770486f737 attributionAsks matches ownerUserId across number and string types via sameUserId", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 1000, max: 9_999_999 }),
        fc.integer({ min: 10_000, max: 9_999_999 }),
        (ownerNum, msgNum) => {
          const now = Date.UTC(2026, 11, 10, 12, 0, 0);
          const createdAt = new Date(now - 30_000).toISOString();
          const fetchedAt = now - 60_000;
          const resStrOwner = attributionAsks(
            [{ id: msgNum, fromUser: { id: ownerNum }, createdAt }],
            String(ownerNum),
            {},
            fetchedAt,
            new Map(),
            now,
          );
          expect(resStrOwner.ask).toEqual([String(msgNum)]);

          const resNumOwner = attributionAsks(
            [{ id: msgNum, fromUser: { id: String(ownerNum) }, createdAt }],
            ownerNum,
            {},
            fetchedAt,
            new Map(),
            now,
          );
          expect(resNumOwner.ask).toEqual([String(msgNum)]);
        },
      ),
      FC_OPTS,
    );
  });

  it("17c551d9bf colorClass maps default placeholder and palette colours across hex, rgb, and rgba formats", () => {
    const hex2 = (n: number) => n.toString(16).padStart(2, "0");
    const rgbArb = fc.oneof(
      {
        weight: 2,
        arbitrary: fc.constantFrom(
          [0, 0, 1] as [number, number, number],
          [0x8a, 0x96, 0xa3] as [number, number, number],
          [0x00, 0xaf, 0xf0] as [number, number, number],
          [0x1b, 0x98, 0xe0] as [number, number, number],
        ),
      },
      {
        weight: 3,
        arbitrary: fc.tuple(
          fc.integer({ min: 0, max: 255 }),
          fc.integer({ min: 0, max: 255 }),
          fc.integer({ min: 0, max: 255 }),
        ),
      },
    );
    fc.assert(
      fc.property(
        rgbArb,
        fc.constantFrom("hexLower", "hexUpper", "rgb", "rgba", "rgbSpaces"),
        fc.double({ min: 0, max: 1, noNaN: true }),
        ([r, g, b], fmt, alpha) => {
          const hex = `#${hex2(r)}${hex2(g)}${hex2(b)}`;
          let raw: string;
          if (fmt === "hexLower") raw = hex;
          else if (fmt === "hexUpper") raw = hex.toUpperCase();
          else if (fmt === "rgb") raw = `rgb(${r}, ${g}, ${b})`;
          else if (fmt === "rgba") raw = `rgba(${r}, ${g}, ${b}, ${alpha.toFixed(2)})`;
          else raw = `  rgb(${r},  ${g},   ${b})  `;
          const expected =
            r === 0 && g === 0 && b === 1
              ? "m-editor-fc__default"
              : (COLORS.find((c) => c.css === hex)?.cls ?? null);
          expect(colorClass(raw)).toBe(expected);
          expect(colorClass(null)).toBeNull();
        },
      ),
      FC_OPTS,
    );
  });

  it("ecb616d7c3 saleSoundFresh uses the 30 minute pop-up window covering slow purchase polls", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 10_000_000, max: 1_000_000_000 }),
        fc.integer({ min: 7 * 60_000 + 1, max: 30 * 60_000 }),
        fc.integer({ min: 1, max: 600_000 }),
        (now, inTenMin, pastTenMin) => {
          expect(SALE_SOUND_FRESH_MS).toBe(30 * 60_000);
          expect(saleSoundFresh(now - inTenMin, now)).toBe(true);
          expect(saleSoundFresh(now - SALE_SOUND_FRESH_MS - pastTenMin, now)).toBe(false);
        },
      ),
      FC_OPTS,
    );
  });

  it("72ff16f153 alertFresh rejects null undated blank invalid and stale timestamps", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 10_000_000, max: 1_000_000_000 }),
        fc.integer({ min: 0, max: ALERT_FRESH_MS }),
        fc.integer({ min: 1, max: 600_000 }),
        fc.constantFrom(null, undefined, "", "   ", "not-a-date", NaN),
        (now, inside, outside, bad) => {
          expect(alertFresh(bad, now)).toBe(false);
          expect(alertFresh(now - inside, now)).toBe(true);
          expect(alertFresh(now - ALERT_FRESH_MS - outside, now)).toBe(false);
        },
      ),
      FC_OPTS,
    );
  });

  it("a7386b71c8 fanInboxGroup returns null when unconfigured or group_count is 1 and matches groupOf above 1", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 1, max: 99_999 }),
        fc.integer({ min: 2, max: 9 }),
        (fanId, groupCount) => {
          expect(fanInboxGroup(null, { group_count: groupCount, assignments: {} })).toBeNull();
          expect(fanInboxGroup(fanId, null)).toBeNull();
          expect(fanInboxGroup(fanId, { group_count: 1, assignments: {} })).toBeNull();
          const cfg = { group_count: groupCount, assignments: {} };
          const g = fanInboxGroup(fanId, cfg);
          expect(g).toBe(groupOf(fanId, cfg));
          expect(g).toBeGreaterThanOrEqual(1);
          expect(g).toBeLessThanOrEqual(groupCount);
        },
      ),
      FC_OPTS,
    );
  });

  it("6b4ef7d50e pickEveryModel omits locked models and clears models whose groupCount rejects the pick", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 2, max: 5 }),
        fc.integer({ min: 1, max: 4 }),
        (nSmall, extra) => {
          const picked = nSmall + extra;
          const models: InboxModel[] = [
            { accountId: "locked", groupCount: picked, pick: 1, locked: true, failed: false },
            { accountId: "small", groupCount: nSmall, pick: null, locked: false, failed: false },
            { accountId: "wide", groupCount: picked, pick: null, locked: false, failed: false },
            { accountId: "unknown", groupCount: null, pick: null, locked: false, failed: true },
          ];
          const out = pickEveryModel(models, picked);
          expect("locked" in out).toBe(false);
          expect(out.small).toBeNull();
          expect(out.wide).toBe(picked);
          expect(out.unknown).toBe(picked);
        },
      ),
      FC_OPTS,
    );
  });

  it("06ef262b67 currencyOf defaults omitted currency to USD ignores zero-money parts and returns null on mixed", () => {
    fc.assert(
      fc.property(
        fc.constantFrom("BRL", "EUR", "GBP"),
        fc.integer({ min: 1, max: 100_000 }),
        (otherCur, cents) => {
          expect(codeOf({})).toBe("USD");
          expect(codeOf({ currency: otherCur })).toBe(otherCur);
          expect(codeOf({ currency: null })).toBeNull();

          const oneCur = currencyOf([
            { currency: otherCur, subtotals: [{ currency: otherCur, cents }] },
            { currency: "USD", subtotals: [{ currency: "USD", cents: 0 }] },
          ]);
          expect(oneCur).toEqual({ currency: otherCur });

          const mixed = currencyOf([
            { currency: otherCur, subtotals: [{ currency: otherCur, cents }] },
            { currency: "USD", subtotals: [{ currency: "USD", cents }] },
          ]);
          expect(mixed).toEqual({ currency: null });
        },
      ),
      FC_OPTS,
    );
  });
});
