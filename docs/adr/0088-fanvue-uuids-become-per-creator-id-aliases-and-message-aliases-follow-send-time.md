# Fanvue UUIDs become per-Creator Id aliases, and a message's alias follows its send time

**Status: accepted** (2026-11-30, `.scratch/fanvue-relay/map.md` Phase 1; ticket 09; verified implemented 2026-12-12).

Fanvue fans, chats, messages, media, posts, lists and mass messages are UUIDs, while about 70 Relay id columns are BigInteger, 96+ files call `int(` on them and the app checks `^\d+$` (`app/lib/fanId.ts:23`); readers also take a higher message id as newer, and the app's thread paging needs ids that fall as it pages back (`app/hooks/useChatMessages.ts:240-251`). ADR-0084 settled the same gap for MYM with a per-account surrogate map. We decided the Fanvue Shim owns an Alias map, `fanvue_ids(account_id, kind, uuid, alias)`, unique on (account, kind, uuid) and (account, kind, alias), declared in `service/db/models.py` plus one alembic migration, and translates every id out and back; an unknown alias raises and is never guessed. Aliases are assigned explicitly (in-memory SQLite gives an omitted BIGINT key NULL, measured). A message alias is `sentAt_ms × 1000 + k` inside [1.5e15, 5e15), each page sorted oldest first before allocating, our own sends using the Relay's send time and delete-first webhooks the envelope timestamp; other kinds count up inside [1e14, 1e15), clear of OnlyFans ids, Fansly snowflakes in the global `Blacklist.fan_id`, the synthetic bands (`service/attribution.py:96-100`) and 2^53. Paging never does arithmetic on aliases: "before alias X" becomes Fanvue's date cursor from X's send time, and code that assumes adjacent ids (`service/of_upload.py:503-516` `message_id + 1`, the `scrape_chats` gap detection) refuses or skips on Fanvue. The map is per Creator, so it moves, prunes and exports with the Creator's data (ADR-0058). The Creator's own UUID is not aliased: it is the account id (ADR-0087). We chose time-ordered message aliases because they keep every "higher id is newer" reader right without touching it, where plain counting would give a backfilled old message a higher id than today's. The cost: a Fan blacklisted on one Fanvue Creator is not matched on another, switching Fanvue off is possible but dropping the table is not (message, attachment and transaction rows keep their aliases), and a lost row re-keys a Fan.

ASSUMPTION: `sentAt` has millisecond precision (rung 5); if it has only seconds the alias is `sec × 1e6 + k` in the same band.

2026-12-25: LoyalFans uses this map too (`loyalfans/loyalfans_ids.py`): kinds `fan` and `message`, same bands, the wire's own `uid` strings in place of UUIDs, the Creator's bare `uid` as account id.

## Considered Options

- **String id columns.** Rejected: about 70 columns, 96+ files and the app's id check, for one Platform.
- **Hash the UUID to 63 bits.** Rejected: it cannot be reversed, so it needs the table anyway, and it can land in the synthetic bands.
- **One map shared by every Creator.** Rejected: Cells would allocate divergent aliases for the same UUID; the cost is the per-Creator blacklist above.
- **Counting message aliases.** Rejected: backfill order would make older messages look newer.
