# Money rows keep their Native currency; nothing converts, and totals group by currency

**Status: accepted** (2026-11-30, `.scratch/mym/plan.md` D-currency; `.scratch/mym-relay/issues/06`; the same rule as the privacy.com.br thread's proposed ADR-0080, which lands it for that Platform: whichever merges second folds into the first).

`Transaction.currency` defaults to `"USD"` (`service/db/models.py:494`) and about 21 `SUM(amount_cents)` readers and the app's `$` formatting (`app/lib/format.ts`) assume one currency, which held while OnlyFans and Fansly were dollar-only. MYM prices each creator in their own currency (bundle: EUR, USD, GBP, CAD, AUD; fallback EUR) and shows amounts with and without VAT. We decided every MYM money row stores its Native currency, the ISO code from MYM's own row, with `amount_cents` in that currency's minor units as the fan's gross including VAT, proven against a receipt; a row with a missing or unsupported currency or a malformed amount is counted and skipped, never given USD or EUR. Nothing converts: cross-account totals group by currency ("$1,200 · €340"), per-account views label the account's currency, automation thresholds stay in native minor units and the PPV-to-sale linker also matches currency. The read path is made currency-safe, or a reader excludes MYM explicitly, before MYM banks a single row: a merge-order rule, not a flag. We chose it because conversion needs a rate source and a date rule, and a converted number banked once cannot be unwound, while a grouped total is exact; under-reporting beats guessing (ADR-0055). The cost: agency views show one total per currency instead of one number, and a €10 and a $10 threshold act alike.

ASSUMPTION: thresholds in native minor units are close enough across EUR and USD (rung 5); overturned if the owner wants per-currency thresholds or a currency without two decimals appears.
ASSUMPTION: a creator's currency switch leaves old rows in the old currency and never mixes one fan's lifetime counter (rung 4); overturned by the step-3 currency-switch Trap row.

## Considered Options

- **Convert to USD at ingest.** Rejected: needs an FX source and date rule, and the original amount is lost.
- **Convert at read time.** Rejected: a new dependency for a number that is still an estimate (rung 5).
- **Keep MYM out of every total.** Rejected as the end state: it is only the fallback for a reader not yet made currency-safe.
