# MYM uuid ids map to surrogate integers in the Shim; the all-Platform key migration is the last resort

**Status: accepted** (2026-11-30, MYM Fable plan gate F1; `.scratch/mym/issues/49`).

MYM's creator id from `GET api.mym.fans/creators/me` is a 36-char uuid (measured, `.scratch/mym-relay/issues/08-first-logged-in-sitting.md`), and fan, chat and message ids are likely uuids too (inferred, unmeasured until a certified chat exists). Every house `fan_id` / `message_id` column is `BigInteger` (`service/db/models.py`). We decided the MYM Shim owns a per-account id map: each MYM uuid gets a stable surrogate integer on first sight, persisted in a MYM-only table, and every id leaving the Shim toward shared code is that integer (as a string where the Shim contract already stringifies). Inbound writes translate the integer back before calling MYM. Shared schema stays as it is. We chose it because a primary-key type change touches every Platform's tables and live data, while a map is additive and confined to one Platform (rung 4). The cost: one extra lookup per id, a table that must never lose rows (a lost row re-keys a fan), and logs that show surrogates, not MYM ids.

ASSUMPTION: MYM fan/chat/message ids are non-integer (rung 4 default); if ticket 42's id-width row measures them as integers that fit `BigInteger`, the map is not built and ticket 49 closes as not needed.

## Considered Options

- **Widen shared id columns to strings for every Platform.** Rejected as the default: a cross-Platform migration on live tables for one Platform's id shape; kept as the last resort if a surrogate cannot round-trip (e.g. MYM needs its own id in a shared payload).
- **Hash the uuid into 63 bits.** Rejected: collisions are rare but silent and unrecoverable.
