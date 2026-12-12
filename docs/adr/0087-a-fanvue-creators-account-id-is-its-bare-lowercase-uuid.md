# A Fanvue Creator's account id is its bare lowercase UUID, and the Platform comes from meta, never the id's shape

**Status: accepted** (2026-11-30, `.scratch/fanvue-relay/map.md` Phase 1; ticket 07; verified implemented 2026-12-12).

OnlyFans and Fansly ids are decimal and serve raw as the Relay account id, which names the account dir, every `account_id` column, `OI_ACCOUNTS` (`platform:account_id`, `service/cell_mode.py:134-143`) and the Cell route; Fanvue Creators are UUIDs. We decided the account id is the Fanvue user UUID in canonical lowercase 8-4-4-4-12, no prefix, checked once at link (`str(uuid.UUID(x)) == x`), with the Platform read from `meta.json`. A UUID holds `-`, so it can never equal a decimal OnlyFans or Fansly id. Every place that today takes an account id as digits learns UUIDs: the isolation middleware first (it treats only 5–12-digit path segments as account ids, so a UUID path would skip the Agency check; `service/server.py:527-529`), then Cell routing, the fleet scripts and the app's sender paths. We chose it because the account layer and every DB column already take strings (`service/accounts.py:39-49`), ids stay bare on the wire (ADR-0061), `fanvue:<uuid>` breaks fleet validation, `PLATFORM_LIVE_CHECK` parsing (`service/side_effect_gate.py:70`) and the Cell partial-result parser, and `fv_<uuid>` needs a strip at every place a wire sender id is compared with the account id. The cost: seven build sites that assume digits, one of them a security hole until fixed, so the Consent link cannot merge before the middleware fix; and an id renamed later means renaming dirs, rows and Cell maps.

ASSUMPTION: one Creator keeps one UUID across creator consent, agency consent, relink and webhooks (rung 5); a scrubbed fixture showing otherwise overturns it.

## Considered Options

- **`fanvue:<uuid>`.** Rejected: the colon is already the `OI_ACCOUNTS` and live-check separator.
- **`fv_<uuid>`.** Rejected: strip and add at every wire comparison.
