# Phase 04 — Revenue

**Objective.** `fanvue_revenue` over the Earnings feed is the only writer of Fanvue money rows. Each kind banks only after its own Proof purchase is reconciled to a receipt, and the six money Lacks lift only where a proof stands behind them. Plan: `.scratch/fanvue-relay/map.md` "Phase order … 4. Revenue"; ticket 08 §4 + six-hats reconcile; ticket 04 §3 (Money rows), §6 (Lack lift plan), §7 (Admission P3); ticket 09 money handoff; ADR-0055, ADR-0083, ADR-0089.

## Problem Statement
After Phases 01–03, a Fanvue Creator chats, sends and shows up in the Manager. Its money reads $0, though. `/admin/stats/revenue` and every money reader sum `transactions`, and no Fanvue code writes that table. Customs watch, purchase follow-up, the expiry/expired/resubscribe messages and the smart-list money and renewal rules all refuse with `platform_lacks:<lack>`, because TIP_LEDGER, PURCHASE_LINKAGE, RENEWAL_STATE, LAPSE_DETECTION, RETURN_DETECTION and REFERRALS are still set.

Fanvue reports money as one earnings row per transaction, with three amounts and 17 sources. A refund or chargeback is its own negative row and never rewrites the sale it reverses. A sale's status moves from `pendingBalance` to `availableForPayout`. The house writers can't take that shape as is:
- OF links a PPV to its sale by price and time, and invents a tip bubble.
- Fansly inserts each row once and skips repeats.

Using either here would bank wrong numbers that are hard to unwind (ADR-0055).

## Solution
A per-Creator revenue lane reads Fanvue's Earnings feed and upserts one `transactions` row per `transactionOrderId`, so a pending sale can clear.
- **Amounts:** `amount_cents` is gross and `net_cents` is net. `total` (what the fan paid, tax and fees included) is kept raw.
- **Links:** a sale links to its exact message (or post) by Fanvue's UUID through the Alias map, and only when that message sits in the buyer's own chat. It then gets the same paid-bit, ownership and purchase announcement as an OF unlock. There is no guessing and no invented tip bubble.
- **Reversals:** a Reversal moves the original sale to refunded or chargedback and lowers the fan's lifetime spend once.
- **Banking set:** it ships empty, so before any proof the lane only counts what it saw: the Seen counter, per source and reason. A partial ledger therefore never passes for parity.
- **Proof purchases:** the owner makes them on the sandbox fan, ≤ $30 in total, card through `request_secret`. Each one runs in this order:
  1. a tick while the kind is still unproven counts it `<kind>:unproven` and logs the raw earnings row;
  2. that raw row is reconciled against the fan's receipt and the Creator's earnings line, then committed as the receipt fixture;
  3. the kind joins the Banking set in the same commit, and the receipt test shows gross, net and total differing and matching the receipt;
  4. after a Relay restart, a tick banks the row, and a replayed wake plus a second restart still leave exactly one row;
  5. the Lack that proof backs lifts in its own commit, with its Verdict rows, its Lift-table edit and app Capability rows, once the consumer it unlocks is shown working.

Two kinds of earnings screen read Fanvue money:
- The ledger screens (`/admin/stats/revenue`, `/admin/stats/sales-records` and their siblings on Phase 01's read surface) read `transactions`. They fill as each kind banks, with no change on the Manager's side.
- `/api/of/v2/payouts/stats`, `/api/of/v2/earnings/chart` and top spenders already show Fanvue's own aggregates from Phase 01. This Phase doesn't change them. They include unbanked sources, so they may read higher than the ledger until every kind banks.

## User Stories
1. As the owner, I want `fanvue_revenue` to be the only code that writes a Fanvue `transactions` row, so that a sale is never counted twice (ADR-0055, ADR-0089).
2. As the owner, I want the lane to read only `GET /v1/insights/earnings`, so that one feed with one id is the source of every Fanvue money row.
3. As the owner, I want Fanvue webhooks, poller frames and the Manager's reads to bank nothing, and a payment, refund or dispute webhook only to wake the lane with its ids, so that Live, webhook and restart never make a second writer.
4. As the owner, I want each row upserted on `(account_id, provider_transaction_id = transactionOrderId)`, so that a `pendingBalance` row moves to `availableForPayout` in place, and a re-read, a webhook wake or a restart leaves exactly one row.
5. As the owner, I want `pendingBalance` stored as `pending` and `availableForPayout` as `cleared`, with `cleared_at` set on the flip, so that pending revenue counts the way it does on OF (`TRACKED_STATUSES`).
6. As the owner, I want `amount_cents` = gross, `net_cents` = net, `currency` = "USD", and `total` plus Fanvue's informational `currency` kept raw on the row, so that stats match OF's gross basis, attribution's `net_or_80` uses Fanvue's real net, and what the fan paid can still be audited.
7. As the owner, I want a row whose gross, net or total is not an integer, whose date doesn't parse, whose `transactionOrderId` is empty or longer than 64 characters, or that has a fan-money kind but no `user`, to be counted `malformed` and skipped, so that junk never lands in revenue.
8. As the owner, I want the kind map below, so that every reader sees Fanvue sales under OF's existing kinds:
   - `subscription` → subscription
   - `message` (direct, mass or automated) → ppv_message
   - `post` → ppv_post
   - `tip` → tip_post when `tipContext` is `post`, else tip
   - `renewal` → rebill, only on a positive join to a profile subscription (story 9)
9. As the owner, I want a `renewal` with an `experienceUuid` counted `renewal:experience`, and every other renewal counted `renewal:untied` and not banked until the renewal proof names a field that joins it to the fan's profile subscription, so that checkout-link and fan-experience renewals never pass as profile rebills. Fanvue bills all three as `renewal`, and only experience renewals carry a marker (openapi `source`, `experienceUuid`). A prior banked subscription is not a join: a fan with a profile subscription can also renew a checkout link.
10. As the owner, I want `mediaLink`, `checkoutLink`, `fanExperience`, `appStore`, `referral`, `affiliate`, `giveaway`, `appRevenueShare`, `earningsDeduction` and any unknown source counted by source and never banked, so that the ledger's gaps stay visible.
11. As the owner, I want the Banking set to ship empty and to name Relay kinds, each joining only in the commit that adds its receipt fixture, so that nothing banks on docs alone. A fan-money row whose kind is not yet in the set is counted `<kind>:unproven`.
12. As the owner, I want the Seen counter logged once per change per Creator, at WARNING when a row was dropped as malformed and INFO otherwise, so that I can read how much Fanvue money the ledger is leaving out (Fansly's precedent).
13. As the owner, I want a refund or chargeback row to move the original it names (`reversedTransactionOrderId`) to refunded or chargedback, with the reversal's verbatim row recorded on the original, so that a Reversal is one transition and never a negative row.
14. As the owner, I want lifetime spend to drop by the original's gross once per Reversal id, clamped at 0, so that replaying the same reversal never lowers it twice.
15. As the owner, I want a later re-read of an original (which Fanvue never rewrites, so it still says `availableForPayout`) never to move a reversed row back to cleared, so that a refund sticks.
16. As the owner, I want a reversal whose original isn't held to trigger a by-id fetch of that original, with no date bounds. It runs in the same call, or first in the next call when this call's request cap is spent. If the fetched original's kind is in the Banking set, it is upserted like any row and the reversal then applies to it. If its kind is unbanked, the reversal is counted `reversal:of_unbanked`. If the fetch's pages are exhausted without it, the reversal is held and retried each tick, counted `reversal:orphan`. That way an out-of-order refund is never lost or banked alone. Only `refund` and `chargeback` rows are reversals. An `earningsDeduction` row also carries `reversedTransactionOrderId`, but it stays counted (story 19).
17. As the owner, I want a second, different reversal id against an already-reversed original counted `reversal:duplicate` with no lifetime change, so that one sale is never reversed twice.
18. As the owner, I want `dispute.flagged` to change nothing, so that an early warning never touches the ledger.
19. As the owner, I want `earningsDeduction` rows (net-only take-backs and releases) counted and not applied, so that the net basis is never adjusted on a source no proof has shown.
20. As a chatter, I want a PPV sale linked to its exact message through `messageUuid` → Id alias (kind `mass` for BROADCAST or GHOST_PROMOTION `messageType`, else `message`), so that an unlock shows in chat the way it does on OF. The link holds only when the `messages` row with that alias belongs to the buyer's fan alias. On link, the message is marked paid with `purchased_at`, ownership is stamped, the vault-history and purchase announcements fire, and the money caches are busted. A row whose message belongs to another fan is banked unlinked and counted `link:fan_mismatch`. A second order for the same (Creator, fan, message) is banked unlinked and counted `link:taken`, because `uq_tx_msg` allows one row per triple (`service/db/models.py` `uq_tx_msg`).
21. As a chatter, I want a tip linked to the real tip message Fanvue writes into the thread (`messageUuid`), with no paid-bit and no synthetic bubble, so that a tip appears once.
22. As a chatter, I want a post unlock resolved through `postUuid` → post alias, with ownership stamped for that post, so that resale guards know the fan owns it.
23. As the owner, I want a sale whose message or post alias doesn't exist yet banked now with `message_id` NULL, and its link retried each tick by exact UUID from its raw row (newest first, 90 days to match the backfill, at most 200 per tick), so that a sale that arrives before the poller sees the message still links later. The retry is a local lookup and costs no feed request. A row already refunded or chargedback when its link resolves gets `message_id` only, with no paid-bit, no ownership and no announcement. The same sweep re-stamps ownership for linked, unreversed rows that have none, so a crash between the ledger commit and the stamp only delays ownership.
24. As the owner, I want the lane never to allocate a message alias from an earnings row: lookup only. That way a payment date never becomes a fake send time (ADR-0088).
25. As the owner, I want the OF price/time heuristic relinker (`relink_orphan_ppvs`, including its one-shot backfill script) to skip Fanvue accounts, so that no Fanvue orphan is ever linked by guess.
26. As the owner, I want a buyer's `user.uuid` turned into the Creator's fan alias (allocating if new), and a ledger stub `fans` row created on first spend, so that a buyer who never chatted still has lifetime spend.
27. As the owner, I want lifetime spend raised by gross only when a banked row is first inserted (pending or cleared), and left alone on a pending→cleared flip, so that automations reading `lifetime_spend_cents` match the ledger.
28. As the owner, I want a `transaction_recorded` announcement on insert and on each status flip, capped at the house 48 h age, and the purchase announcement once per `transactionOrderId` while fresh, so that a cold backfill floods no one.
29. As the owner, I want the lane to keep its own window state in memory rather than rely on the supervisor's dropped `mode`, so that the 30 s fast poll, the 900 s supervisor and an admin run all get the right window. Each call works through this list in order:
    1. by-id work: woken ids, parent fetches for orphan reversals, and pending rows older than 7 d (≤100 ids per request, pages followed through `nextCursor`);
    2. the last 2 h;
    3. the trailing walk, when 900 s have passed since the last completed walk. It covers 7 d, or reaches back to the end of the last completed walk if that is older (capped at 90 d), so a Creator that failed or was Dead for over 7 d is caught up without a restart;
    4. the 90 d backfill, until it reaches its floor for this process.
30. As the owner, I want each call capped at 5 earnings requests: at most 1 for by-id work, at most 2 for the 2 h window, and the rest for the trailing walk, then the backfill. An unfinished walk or by-id query continues next call by its in-memory `(window or id set, nextCursor)`. That way one tick never holds the per-account lock for long, and a busy 2 h window can't starve older work. After a restart the walk starts over, and the upsert makes that safe. A cursor Fanvue rejects (4xx on a cursor request) restarts that window from its start.
31. As the owner, I want the backfill to walk 24 h windows from now back to 90 d before the first tick, each window finished through `nextCursor`, so that progress doesn't depend on the feed's sort order.
32. As the owner, I want the 90 d backfill to re-run once per process start, so that a kind that just joined the Banking set (always a code change, hence a restart) banks its last 90 days with no stored marker.
33. As the owner, I want every revenue call to run at Admission priority P3, so that revenue, backfill and sweeps never take the human or send shares (04 §7).
34. As the owner, I want the lane to run only under `_tick_locks[account_id]`, reached through the existing dispatch (`transaction_ingest.run_one_tick`, `purchase_poll.run_fast_tick`) and never called directly by the webhook receiver, so that two ticks never upsert the same Creator at once.
35. As the owner, I want a feed failure re-raised with a sanitised message (method, templated path, status), a missing grant answered `no_session`, and a Dead grant left to Phase 01's `reauth_required` path, so that the supervisor's existing failure count, pause and dashboard apply unchanged.
36. As the owner, I want the scan status row (`TransactionScanHistory`) stamped on each successful tick as Fansly does, so that the revenue scan dashboard shows Fanvue Creators.
37. As the owner, I want `FanvueShimClient.earnings(...)` to return the feed's rows verbatim plus `next_cursor`, debiting Admission once per request, so that the Shim stays the only door to Fanvue.
38. As the owner, I want `fanvue_revenue.note_order_ids(account_id, ids)` (bounded, in memory) to be what the webhook receiver's money branch calls before `purchase_poll.poll_now`, for `creator.payment.succeeded`, `creator.refund.created` and `creator.dispute.created`. An id stays queued until the by-id query's pages are exhausted. Only then is an id that never appeared dropped and counted `wake:miss`. That way a live mismatch with the documented `data.id == transactionOrderId` costs one read and nothing more. Wakes are latency only, the windows stay the correctness path: a woken request that fails with anything but 401/403/429 drops its batch (counted `wake:dropped`, as are ids past the 100 bound) and never stalls the windows, and while parents, suspects or pending rows are due the by-id turn alternates with woken batches.
39. As a developer, I want a docs-sample receipt case (gross 999, net 799, total 1099) to bank correctly with the Banking set patched, so that the amount basis is pinned before any purchase.
40. As the owner, I want one receipt fixture per banked kind, from a real Proof purchase: the redacted earnings row plus the fan's receipt and the Creator's earnings line. The receipt test checks that `amount_cents` equals the receipt's gross, `net_cents` its net, the raw `total` what the fan's card paid, currency USD, and the buyer the sandbox fan's alias, and that gross, net and total all differ on the chat PPV receipt. That way each banked kind matches a real receipt.
41. As the owner, I want a test to fail when a Banking-set kind has no receipt fixture whose earnings row maps to that kind, or when one of the six Lacks is absent from `FANVUE.lacks` without the proof records a fixed table in the test requires for it, so that nothing lifts on a promise or on the wrong proof. The table:
    - PURCHASE_LINKAGE needs `ppv_message.json`;
    - TIP_LEDGER needs `tip.json`;
    - RENEWAL_STATE needs the subscriber-read records before and after auto-renew off;
    - LAPSE_DETECTION needs the lapse roster record;
    - RETURN_DETECTION needs the resubscribe roster record;
    - REFERRALS needs the W-read record.

    The records live under `fanvue/fixtures/receipts/` and in the Fanvue Proofs table of `docs/platform-recipe.md` (opened by Phase 01), not in the Lift table. The Lift table holds only live refusals, and `test_platform_lift_table.py` fails a row with no refusal behind it.
42. As the owner, I want the step-10 proof run on the sandbox only, after the Manager thread releases the creator↔fan chat, with the PPV sent through the Relay's own built `send_message` (Phase 02), so that the proof also covers our send path and never touches the Manager's capture.
43. As the owner, I want the proof order and budget below, stopping before the running fan-charged `total` passes $30 and dropping the optional post items first, so that the spend cap holds:
    1. chat PPV at the $3 minimum;
    2. chat tip;
    3. paid profile subscription with auto-renew on;
    4. optional post unlock and post tip, only if the owner has made a paid post by hand in Fanvue's UI (our `create_post` stays ungrantable in Phase 02), otherwise dropped;
    5. the first renewal, once it falls due;
    6. auto-renew off;
    7. lapse;
    8. resubscribe.
44. As the owner, I want PURCHASE_LINKAGE lifted after the chat PPV proof. The proof must show:
    - the row is banked and linked to the exact message;
    - the message is paid, with its offer price (`price_cents > 0`) kept from the Echo;
    - ownership is stamped and the announcement fired;
    - `purchase_followup` selects that message (it requires `Message.price_cents > 0`, `service/automations/purchase_followup.py:95-99`);
    - `/api/of/v2/payouts/transactions` answers the sale through `FanvueShimClient.transactions` (story 56).

    Then purchase follow-up and the fan_activity Capability run on Fanvue.
45. As the owner, I want TIP_LEDGER lifted after the chat tip proof: the tip is banked and linked to Fanvue's own tip message, with no extra bubble. Then customs watch and the smart-list money rules run.
46. As the owner, I want RENEWAL_STATE lifted after the subscription proof shows the Shim's subscriber read giving the renew date and auto-renew flag that Fanvue's UI shows, before and after auto-renew is turned off. Then the expiry message and the renew/expires_at rules run.
47. As the owner, I want LAPSE_DETECTION lifted after the subscription lapses and the Relay's lifecycle roster consumer records the fan as expired, and RETURN_DETECTION after the resubscribe sets `resubscribed_at` through the same consumer, so that the expired and resubscribe messages and the status rule run only on observed state. The sandbox has one subscriber, so the lapse leaves an empty active roster, which the crawler rejects while `confirms_empty_active_roster=False` (`service/automations/lifecycle_messages.py:204-209`). The flag flips to True for Fanvue in the LAPSE commit, and only if a W read of the lapsed sandbox's active subscribers returns a clean empty page (200, no rows, no next page). Otherwise LAPSE_DETECTION and RETURN_DETECTION stay set.
48. As the owner, I want REFERRALS lifted after a W read of `GET /v1/insights/earnings?source=referral` on the sandbox Creator, with `FanvueShimClient.referrals_chart` built from it in the OF shape the referrals tile reads, so that the tile shows Fanvue referral rewards. This needs no purchase.
49. As the owner, I want each Lack lift to ship in one commit with its Verdict rows, its Lift-table edit (the reason's row drops once no Platform refuses with it, or stops naming Fanvue) and its Proofs-table row in the Fanvue section of `docs/platform-recipe.md`. The `$` kinds are customs_watch owed, smart_list_sync money rows, the renew/expires_at rules, expiry/expired/resubscribe and purchase_followup; each moves off its `gated:platform_lacks:<lack>` head to whatever its send method's gate gives. `sub_start` is not among them. It refuses `platform_lacks:subscribers:paid_start` while any Lack stays set (`service/smart_list_rules.py:262-289`), and Lacks outside the six (and Phase 02's four) stay set after this Phase, so its Verdict row is pinned as still refused. The same commit carries the app's Fanvue Capability rows (fan_activity leaves "unproven" with PURCHASE_LINKAGE), so that the relay, the Verdict table, the Lift table and the app never disagree.
50. As the owner, I want each proof's Fanvue-side subscriber or chat state checked against the Relay's view. A mismatch found there (for example a renewal field the Phase 01 subscriber mapping reads wrong) is fixed in this Phase before the Lack lifts, so that a lift never rests on a known-wrong field.
51. As the owner, I want a Creator reply to clear Fanvue unread through the shared reply-side resets, as measured on the sandbox (a reply sets `isRead`, a read never does), so that 08 §5's measured-before-on rule holds.
52. As the owner, I want free actions (follow, free DMs, free media, list edits) to bank nothing, so that only money creates money rows (recipe step 10).
53. As the owner, I want Money units, Time units and Purchase visibility trap rows written in the Fanvue section of `docs/platform-recipe.md` (Phase 01 opens it with the Id width row):
    - every amount is USD cents, and `currency` is informational;
    - gross is the price, net is the creator's cut and total is the fan's charge;
    - `date` is an ISO UTC string;
    - reversals are their own rows, the summary excludes them and top-spenders counts gross of them;
    so that the next reader doesn't relearn them.
54. As the Manager thread, I want `/admin/stats/revenue`, `/admin/stats/sales-records` and the other ledger reads on Phase 01's read surface to show banked Fanvue rows with no change on my side, so that the ledger screens fill in as each kind banks. The Fanvue-aggregate routes (payouts/stats, earnings/chart, top spenders) stay as Phase 01 built them.
55. As the owner, I want proof done locally, so that "banked" is measured on the real path and not only in a fake. On the laptop stack with the consented sandbox Creator:
    - the owner makes the purchase by hand;
    - one tick runs, and it counts as finished only when the Creator's `TransactionScanHistory` stamp has moved past the time of the request (the admin run answers 202 on queueing);
    - the `transactions` row is read back, and so is `GET /admin/stats/revenue?account_id=<creator uuid>&group_by=kind&include_net=true`, checked for the sale's exact count, gross and net. Without `account_id`, the route sums every account the caller may see (`service/stats_window.py` `scope_ids`).
56. As a chatter, I want `FanvueShimClient.transactions(...)` to serve `/api/of/v2/payouts/transactions` in OF's payouts shape from the Earnings feed (banked kinds only, Fanvue UUIDs turned into aliases), so that the fan_activity Capability (`app/hooks/useLastPurchases.ts`, `service/server.py` `of_transactions`) has a reader when PURCHASE_LINKAGE lifts. Phase 01's route table doesn't serve that route.

## Implementation Decisions
- **Owns.**
  - New: `service/fanvue_revenue.py` (the lane), `service/fanvue_revenue_decide.py` (pure row parse, kind map, upsert/reversal plan and window plan, beside the lane like `purchase_poll_decide` / `transaction_ingest_decide`), `service/tests/test_fanvue_revenue.py`, and the receipt fixtures under `fanvue/fixtures/receipts/`.
  - Modified:
    - `service/fanvue_backend.py`: `revenue_tick` → `fanvue_revenue.run_one_tick`.
    - `fanvue/fanvue_shim.py`: `earnings`, `referrals_chart` and `transactions` (story 56).
    - `fanvue/fanvue_ids.py`: a lookup-only read.
    - The Fanvue fake: an earnings route.
    - The webhook receiver's money branch (Phase 02's `fanvue_webhook`): hands ids to `note_order_ids`.
    - `service/transaction_ingest.py`: `relink_orphan_ppvs` skips Fanvue accounts.
    - `service/platforms.py`: the `FANVUE` lacks, per lift; `confirms_empty_active_roster` if the lapse W read allows it (story 47).
    - `service/tests/test_platform_kind_verdicts.py` plus the `_kind_verdicts_*` Fanvue rows.
    - The Lift table in `fansly/FANSLY_PARITY_STATUS.md` (the one table Phase 01 names and `test_platform_lift_table.py` reads), plus the Fanvue section of `docs/platform-recipe.md` with its Proofs table.
    - `app/lib/platform.ts`: the Fanvue lacks and unproven rows.
- **Interfaces.**
  - `fanvue_revenue.run_one_tick(account_id) -> TickResult(rows_inserted, error)`. This is the Backend's `revenue_tick`. It is called only by the dispatch that already holds `_tick_locks[account_id]`, and it sets Admission priority P3 on entry.
  - `fanvue_revenue.BANKING_SOURCES: frozenset[str]`, of Relay kinds. It ships `frozenset()`. Members can come only from {subscription, rebill, ppv_message, ppv_post, tip, tip_post}.
  - `fanvue_revenue.note_order_ids(account_id, ids) -> None`: a bounded in-memory set (≤100 per Creator). The by-id query drains it only once its pages are exhausted.
  - `fanvue_revenue.seen(account_id) -> dict[str, int]`: a Seen counter snapshot, keyed `<source>:unbanked`, `<kind>:unproven`, `renewal:experience`, `renewal:untied`, `malformed`, `reversal:orphan`, `reversal:of_unbanked`, `reversal:duplicate`, `wake:miss`, `wake:dropped`, `link:fan_mismatch`, `link:taken`, `link:no_message`.
  - `FanvueShimClient.earnings(*, start=None, end=None, cursor=None, size=50, order_ids=None) -> {"rows": list[dict], "next_cursor": str | None}`. Rows come back verbatim, and UUIDs are translated by the lane, not here. `order_ids` maps to `transactionOrderIds` (≤100). Each request is one Admission debit at the ambient priority.
  - `FanvueShimClient.referrals_chart(start, end)`: daily gross of `source=referral` rows, in the shape `of_stats_api` reads from OF.
  - `FanvueShimClient.transactions(*, limit, offset, type=None, start=None, end=None, **_)`: the OF payouts-transactions shape that `of_transactions` proxies, built from Earnings feed rows of Banking-set kinds, with fan UUIDs turned into aliases through lookup (allocating a fan alias as story 26 does). Each request is one Admission debit at the ambient priority.
  - `fanvue_ids.lookup(account_id, kind, uuid) -> int | None`: never allocates.
  - `fanvue_revenue_decide` (pure, no I/O):
    - `parse(raw) -> Earning | Skip(reason)`
    - `kind_of(earning, renewal_join) -> kind | Unbanked(reason)`, where `renewal_join` is None until the renewal proof names the join
    - `plan(earnings, held, banking, renewal_join) -> list[Op]`, where Op is insert, patch_status, reverse, hold_orphan, fetch_parent or count
    - `windows(state, now) -> list[Window]`
- **Schema.** None new. The lane reuses:
  - `transactions`: `uq_tx_provider_id`, `status`, `cleared_at`, `net_cents`, `raw_json`, `source="ledger"`;
  - `fans.lifetime_spend_cents`;
  - `TransactionScanHistory`: only the stamp fields Fansly writes;
  - Phase 01's `fanvue_ids`.

  `fee_cents` and `vat_cents` stay NULL. A Fanvue row's `raw_json` is `{"earning": <verbatim row>, "reversal": <verbatim reversal row, once applied>}`, capped at 32 KB.
- **Contracts.**
  - Fanvue `GET /v1/insights/earnings` (openapi v1, measured from docs):
    - query `startDate`, `endDate` (exclusive), `cursor`, `size` ≤ 50 (default 20), `transactionOrderIds` ≤ 100, which combines with the other filters and still paginates;
    - rows `{date, gross, net, total, currency, source, transactionOrderId, transactionOrderStatus ∈ {availableForPayout, pendingBalance}, reversedTransactionOrderId?, messageUuid?, messageType?, postUuid?, tipContext?, experienceUuid?, user{uuid,…}|null}`;
    - `nextCursor`.
  - Webhook receiver → lane: `note_order_ids(account, ids)` for `creator.payment.succeeded`, `creator.refund.created` and `creator.dispute.created`, then `purchase_poll.poll_now(account)`. `ids` is `data.id` (not for `creator.dispute.created`, whose `dp_…` id is never an order id) plus the original payment's id where the delivery names one (`payment_id`, `source_payment_id`, `payment.id`), so a refund or dispute also re-reads the sale it reverses. Other money deliveries poll with no ids. `creator.dispute.flagged` calls neither. The openapi earnings description says a payment's `data.id` is the invoice number, equal to `transactionOrderId`.
  - SSE: the existing `transaction_recorded`, `purchase_notified` (`notif_id` = transactionOrderId), and `vault_history_changed` frames. No new frame.
- **Upsert and transitions.** A page is planned against the held rows by provider id, then written in one ledger write transaction together with its lifetime deltas and the links it can resolve. The transitions are:

  | Held state | Incoming row | Result |
  |---|---|---|
  | none | banked kind | insert, +gross lifetime |
  | none (parent fetched by id for a held reversal) | banked kind, then its reversal | insert, then reverse in the same transaction: lifetime nets to 0 |
  | `pending` | `availableForPayout` | patch to `cleared`, set `cleared_at`, no lifetime change |
  | `refunded` / `chargedback` | any re-read | no-op |
  | not reversed | reversal row | reverse: status → `refunded` (source `refund`) or `chargedback` (source `chargeback`), −gross clamped, verbatim reversal stored |
  | reversed | a different reversal id | count `reversal:duplicate` |

  "Ties to a profile subscription" needs a positive join, which the renewal proof names (story 9). A prior banked subscription is not one, and neither is page order. A cold walk runs newest first, so a rebill would be seen before its subscription. Until the join exists, `rebill` cannot enter `BANKING_SOURCES`, and the receipt-fixture invariant checks that its fixture records the join field.
- **Link effects** reuse the house helpers by exact id:
  - `transaction_ingest._apply_link` (`stamp_paid=True` for ppv_message, False for tips);
  - `ownership.try_stamp_message` / `try_stamp_post` with `price_cents` = gross, run after the ledger commit and passed the Fanvue Shim client for post media. These helpers open their own sessions and swallow errors, so a missed stamp is re-tried by the link sweep (story 23). `ppv_post` cannot join the Banking set unless its proof shows ownership rows stamped (more than 0), which needs post media through `client.get_post` or `wall_media` (`service/ownership.py` `media_for_post`);
  - `purchase_notifications._broadcast_purchase` and `_announce_vault_history`.

  The lane never calls `_link_ppv_message`, `_synthesize_tip_message` or `relink_orphan_ppvs`.
- **Window state** is all in process memory per Creator:
  - the end of the last completed trailing walk, which sets how far the next trailing walk reaches back (story 29);
  - the backfill floor (first tick − 90 d) and its progress;
  - the open `(window, nextCursor)` and the open by-id `(id set, nextCursor)`;
  - the woken ids and held orphans;
  - the announced ids.

  The supervisor's `mode` is ignored, as it is for every Backend: dispatch drops it (`transaction_ingest.py` `run_one_tick` Backend branch).
- **Proof records.**
  - Each banked kind gets `fanvue/fixtures/receipts/<kind>.json`, holding the earning row with handle and displayName redacted, `receipt{fan_charged_cents, creator_gross_cents, creator_net_cents}`, and `proof{date, relay_sha, budget_running_total_cents}`.
  - Each lifted Lack gets a row in the Fanvue Proofs table of `docs/platform-recipe.md` naming its proof fixture or W-read record, and its Lift-table row is edited as story 49 says. Fixtures carry no token, cookie or card data.
- **Flags.** No new switch. The lane is on whenever a Fanvue grant exists. The empty Banking set and the set Lacks are evidence gates, not feature flags. The commit says so, so that `flags_off` does not report them.

## Testing Decisions
- **One seam:** the revenue dispatch tick, `transaction_ingest.run_one_tick(account_id)` (and `purchase_poll.run_fast_tick`, the same lock path into `fanvue_backend.revenue_tick`). It runs against the Fanvue fake serving `/v1/insights/earnings` from a row list on a temp SQLite DB, with `fanvue_ids` and `messages` seeded. Every case goes in as fake rows and is asserted only on external results:
  - `transactions` rows (count, kind, status, amounts, `message_id`);
  - `fans.lifetime_spend_cents`;
  - `messages.is_paid` / `purchased_at`;
  - ownership rows;
  - captured SSE frames;
  - the Seen counter log line;
  - the earnings requests the fake recorded (count, priority, `transactionOrderIds`, cursor);
  - `GET /admin/stats/revenue?account_id=…&group_by=kind&include_net=true` and `GET /admin/stats/sales-records` read back on the same DB, with sender/converter attribution left as the house triggers set it (`service/tx_rollup.py`).

  Recorded webhook deliveries enter through Phase 02's receiver (`POST /webhooks/fanvue` on the recorded payloads), never by calling `note_order_ids` directly.

  The pure decide module is an internal split, exercised through this seam, not a second seam.
- **Cases:**
  - every kind-map row, each unbanked source, and malformed rows;
  - the empty Banking set banks nothing and counts everything;
  - pending→cleared in place;
  - the same row through two ticks, a wake and a simulated restart (memory cleared) gives one row and one lifetime bump;
  - a refund and a chargeback, a replayed reversal, a re-read after the reversal, a duplicate reversal, and an orphan resolved by the by-id parent fetch / of_unbanked / still held;
  - a deferred link resolved on a later tick once the message alias appears;
  - a mass PPV linked through kind `mass`;
  - a tip linked with no extra message row;
  - post ownership;
  - no alias allocated for messages;
  - window order and the 5-request cap with continuation;
  - the 90 d backfill re-run after a restart;
  - pending by-id refresh;
  - P3 on every request;
  - a feed error raised sanitised and `no_session`;
  - the docs-sample receipt (999/799/1099);
  - one case per receipt fixture;
  - the Banking-set-needs-fixture and Lack-lift-needs-proof invariants;
  - `relink_orphan_ppvs` leaves a Fanvue orphan untouched;
  - poller frames and webhook events through Phase 02's paths leave `transactions` empty;
  - a recorded `creator.payment.succeeded`, `creator.refund.created` and `creator.dispute.created` through the receiver, with the kind in the Banking set: each makes a by-id request carrying its order id (a dispute: only the original payment id), and the row banks or reverses once;
  - a woken request failing 500 twice drops the batch, counts `wake:dropped`, and the next call still runs the windows; sustained wakes still give parents and pending a by-id turn;
  - a recorded wake whose id isn't in the feed is counted `wake:miss` only after the by-id pages run out, and normal polling still banks the row;
  - `creator.dispute.flagged` makes no request;
  - a by-id answer spread over two pages, with the woken id on page two;
  - a 2 h window with more than 2 pages still lets the trailing walk, the backfill and old pending rows advance across calls;
  - a reversal first seen on request 5 gets its parent fetched first in the next call;
  - a parent fetched by id from before the 90 d floor is inserted and reversed, with lifetime back to its start;
  - a Creator whose last completed walk ended 10 d ago gets a trailing walk reaching back 10 d;
  - a rejected cursor restarts its window;
  - a sale whose link resolves 30 d later still links;
  - a link resolving after a reversal sets `message_id` only;
  - a message alias in another fan's chat gives `link:fan_mismatch`, and a second order for one (fan, message) gives `link:taken`, with no IntegrityError;
  - ownership missing after the commit (the helper raising once) is stamped by the next tick's sweep;
  - every renewal without a join is counted `renewal:untied`, including one whose fan holds a banked subscription;
  - a linked chat PPV leaves its message with `price_cents > 0`, and `purchase_followup` selects it;
  - `/api/of/v2/payouts/transactions` on a Fanvue account answers banked kinds in OF shape through `FanvueShimClient.transactions`;
  - the lifecycle roster going active → empty → active on the fake records expired and then `resubscribed_at` once `confirms_empty_active_roster` is True for Fanvue, and records nothing while it is False;
  - the referrals tile route (`of_stats_api`) answers from `referrals_chart`;
  - `sub_start` stays refused with `platform_lacks:subscribers:paid_start` after all six lifts;
  - a follow, a free DM and a free media send bank nothing.
- **Existing seams that hold the lifts:** `test_platform_kind_verdicts.py` (the Fanvue table forced in the same change), `test_platform_lift_table.py`, `test_platform_table_drift.py`, `test_platform_registry.py`, and `app/lib/platform.test.ts` plus Phase 03's reason table tests.
- The Lack-lift invariant (story 41) reads its own Lack → proof-record table and the fixture's earnings row kind. It doesn't rely on `test_platform_lift_table.py`, which checks reasons, not proof contents.
- **Prior art:** `service/tests/test_fansly_revenue.py` (lane through dispatch, Seen counter log, stats readback), `test_purchase_notifications.py` (paid flip and announcement), `test_stats_revenue.py`, `test_platform_lift_table.py`, `fansly/test_lift_table.py`.

## Acceptance
```sh
set -e
cd "$(git rev-parse --show-toplevel)"
test -x venv/bin/python   # T3 worktree: venv symlinked from the main checkout
venv/bin/python scripts/run_tests_parallel.py service/tests fanvue_revenue -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests fansly_revenue -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests purchase_notifications -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests stats_revenue -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests platform_ -j 8
venv/bin/python scripts/comment_budget.py --check
(cd app && pnpm exec vitest run lib/platform.test.ts)
# manual: after the Manager thread releases the sandbox creator<->fan chat, the owner makes the Proof purchases in the fan Chrome (CDP :9262) in the order of story 43, card via request_secret, stopping before a $30 running fan-charged total.
# manual: first, on the local stack, a follow, a free DM and a free media send by the fan; a tick after them leaves transactions unchanged.
# manual: per purchase, on the local stack (Solution "Proof purchases" order):
#   1. POST /admin/ingest/transactions/<creator uuid>/run, wait until TransactionScanHistory.last_scan_at passes the request time; the Seen log shows <kind>:unproven and the raw row.
#   2. reconcile that raw row with the fan's receipt and the Creator's Fanvue earnings line; commit fanvue/fixtures/receipts/<kind>.json and the kind in BANKING_SOURCES together.
#   3. restart the relay, run and wait as in 1, read the transactions row and GET /admin/stats/revenue?account_id=<creator uuid>&group_by=kind&include_net=true; exact count, gross and net must match the receipt.
#   4. restart again and run once more: still exactly one row and one lifetime bump.
#   5. lift the Lack it backs (stories 44-48) once its consumer shows working, then re-run every command above.
nice -n 10 scripts/run-tests.sh
```

## Depends on
- **Phase 01 — Connection + read surface:**
  - `fanvue_client`: Admission with the P3 ContextVar, `FanvueAPIError` / `FanvueAuthDead`, the token store;
  - `fanvue_ids` (`to_alias`, `to_uuid`);
  - the `FANVUE` registry entry with all 14 Lacks, the all-Blocked Verdict table and the Fanvue fake;
  - `fanvue_backend` behind the Backend contract;
  - the consent link plus the owner's laptop dev app and sandbox consent;
  - the read surface, including `/admin/stats/revenue`, which this Phase fills and does not change;
  - the Lift table in `fansly/FANSLY_PARITY_STATUS.md` and the Fanvue section of `docs/platform-recipe.md` (Id width row, empty Proofs table), which this Phase edits;
  - the subscriber mapping behind `Shim.subscribers(type="active")` that the lifecycle roster crawl reads (`service/automations/lifecycle_messages.py:123-133`).
- **Phase 02 — Inbound + writes:**
  - the poller writing messages under 09 aliases, so links resolve;
  - its pin that frames carry no tip or purchase fields, and no `price` on inbound frames. The outbound Echo must keep the offer `price`: `echo_row` stores it with `is_paid=False`, so it never banks (`service/event_transcode_decide.py` `echo_row`), and `purchase_followup` needs it. Phase 02 story 11 and its pump test now say exactly this (plan review);
  - the webhook receiver whose money branch this Phase points at `note_order_ids`;
  - `send_message` with price (G6 `check_sendable`) live-checked on the sandbox, for the PPV proof;
  - G7: a Creator reply clears unread on Fanvue as elsewhere.
- **Phase 03 — App Capabilities:** the `CAP_MODE` and reason table whose Fanvue unproven or lacks rows (fan_activity and any money cap) a lift edits.

## Out of Scope
- Banking checkout-link, fan-experience, media-link, App Store, referral, affiliate, giveaway, app revenue share or earnings-deduction money. Each needs its own Proof purchase or isn't fan spend; it is counted, not banked (ADR-0089).
- Applying `earningsDeduction` to `net_cents`. No proof has shown the pair, and net is the only field it moves.
- A refund or chargeback Proof purchase. Our API has no creator refund call and a chargeback is a bank dispute; the transition is tested on docs-shape rows and only ever lowers banked money.
- A Seen counter UI. The log is the house surface (Fansly), and the Manager can add a read later through Phase 01's typed routes.
- Calling `on_inbound_tip` from the lane. `customs_watch` sweeps the ledger on its own schedule, and the instant nudge is an OF frame path.
- Persisted window state or orphan holds. Upsert makes a restart re-walk safe, and the by-id parent fetch resolves most orphans within one or two calls.
- Honouring the admin run's `mode`. The Backend contract has no mode (Fansly ignores it too), and a restart re-runs the 90 d backfill.
- Agency insights (`/agencies/insights/*`) and the earnings summary as a money source. They are aggregates without a transaction id, so they can't be one-row-per-sale.
- Live webhook registration and a live check of the documented payment `data.id` = `transactionOrderId` join. Both wait for AE (owner).
- AE deploy, PRs and merges. The owner said local branch only.
- New AI revenue paths. The owner's reversal #3 keeps all AI on Fanvue, and `full_ai_revenue` already reads the shared ledger by account (`service/full_ai_revenue.py`), so it picks up banked Fanvue rows with no change.

## Further Notes
- ASSUMPTION: the Banking set names Relay kinds, not Fanvue sources (rung 5: tip and tip_post share one source but need separate proofs). Overturned if a Lift-table reader wants source names.
- ASSUMPTION: a renewal without `experienceUuid` banks only on a positive join to a profile subscription, and stays `renewal:untied` until the renewal proof shows the join field (rung 4: an unbanked renewal is reversible, because the backfill re-run banks it once the join lands; a wrongly banked one isn't). A prior subscription isn't a join, since a checkout-link renewal looks the same. Overturned by a field in the renewal proof's raw row, or by the `creator.payment.succeeded` `subscription.id` once webhooks are live on AE.
- ASSUMPTION: one sale is reversed at most once, so the status is the guard and a second reversal id is counted, not applied (rung 1 in part: the docs say "a reversal is always the full amount", with no partial refunds). Overturned by a feed showing a refund and a chargeback on one sale.
- ASSUMPTION: the reversal row lives inside the original's `raw_json` and needs no new column (rung 5: no schema). Overturned if a reader must query reversals by id.
- ASSUMPTION: window state, the open cursor, orphan holds and woken ids live in process memory, and the 90 d backfill re-runs once per process start (rung 5 + rung 4: upsert makes it safe and a Banking-set change is always a restart). Overturned if a measured backfill on a busy Creator crowds P3 for over 30 min after boot; then the floor is persisted on `TransactionScanHistory.backfill_floor`.
- ASSUMPTION: 5 earnings requests per call, 50 rows each, split as ≤1 by-id, ≤2 for the 2 h window, and the rest for the trailing walk and then the backfill (rung 5: ≤5 points against P3's 30/60 s with the 30 s fast poll at ~1 page; the split stops a busy 2 h window from starving old pending rows). Overturned by the spec-auto mixed-load trace.
- ASSUMPTION: `fee_cents` and `vat_cents` stay NULL, because the plan names only gross, net and raw total (rung 5). Overturned if stats want Fanvue's fee split.
- ASSUMPTION: the step-10 budget fits under $30. The $3 PPV minimum is measured (`tutorials_working-with-messages.md:172`); the subscription and tip minimums and the fan-side tax and fee are unmeasured (evidence blocked until the sandbox UI). Overturned by the first receipt; the optional post items drop first, then resubscribe waits for a later budget.
- ASSUMPTION: REFERRALS lifts on a W read of an empty or populated `source=referral` page, since no purchase can create a referral (rung 2: the brief ties it to the proof session, 04 §6 to a W read). Overturned if the owner wants a real referral reward first.
- ASSUMPTION: the Lift table is the shared one in `fansly/FANSLY_PARITY_STATUS.md` that Phase 01 adds Fanvue rows to (rung 3: `test_platform_lift_table.py` reads only that file). Proof records go in the Fanvue Proofs table of `docs/platform-recipe.md`, not in Lift rows. Overturned if Phase 01 moves the Lift table.
- ASSUMPTION: a `ppv_post` sale mints its post alias from the earnings `postUuid` (post aliases are counters, and the Shim's own post reads mint them), while message aliases stay lookup-only. Overturned if a Fanvue post UUID can arrive that no Creator post holds.
- ASSUMPTION: post media come from the Shim's `post_media` (`GET …/posts/{uuid}` `mediaUuids`), not the OnlyFans `get_post`, which stays `NOT_BUILT` so the `s4s_check` verdict and parity rows hold; post reads at P3 spend only the tick's leftover `CALL_REQUESTS`, so a tick never exceeds 5 requests. Overturned when `get_post` is built; then `media_for_post` takes it directly.
- ASSUMPTION: `relink_orphan_ppvs` skips Fanvue accounts only. Its one-shot backfill has no platform filter today (measured, `transaction_ingest.py:488-600`, `db/backfills/backfill_relink_ppv_messages.py:137`), so Fansly orphans are exposed the same way. Fansly is flagged to the coordinator and not changed here (rung 4: narrower change).
- ADR-0089 was corrected to match: a non-USD `currency` is informational and never skips a row.
- The openapi says the payment webhook `data.id` is the earnings `transactionOrderId`. ASSUMPTION (evidence blocked): it holds live, though the docs examples differ (`FV-12345` vs `FVE-…`) and nothing is measured until webhooks run on AE. Only the wake hint depends on it, and a miss costs one by-id read (`wake:miss`).
- ASSUMPTION (evidence blocked): a by-id request with no date bounds returns rows of any age. Overturned by a W read of a by-id request for an old order; then the parent fetch adds `startDate` at the 90 d floor, and older parents stay orphans.
- ASSUMPTION: Fanvue's `confirms_empty_active_roster` flips True only after a W read shows a clean empty active-subscriber page (rung 3: Fansly sets it True, `platforms.py:77`). Overturned if the read shows the subscriber endpoint can return empty on error.
- ASSUMPTION: the outbound Echo keeps the offer `price` (rung 3: `echo_row` already stores price with `is_paid=False`; Phase 02 story 11 now pins it). Overturned if the first PPV proof shows Fanvue's Echo without a price, and then the link writes `price_cents` from the earnings gross.
- REFERRALS is owned by this Phase (the earnings Shim and the `source=referral` read live here); Phase 02 story 48 and its Out of Scope already agree.
- ASSUMPTION: the ownership re-stamp is idempotent, so the sweep may re-run it every tick (rung 3: `stamp_media_owned` flips only rows not already owned, `ownership.py:220-238`, and the VaultSend flip filters `was_purchased` not True). Overturned if a stamp turns out to append rows.
- ASSUMPTION: a link retry looks back 90 d, matching the backfill floor, and makes no feed request (rung 5). Overturned if a measured link lands later than 90 d.
- ASSUMPTION: `Shim.transactions` is served from the Earnings feed, banked kinds only (rung 3: OF's `payouts/transactions` proxies the upstream ledger). Overturned if a fan_activity reader needs unbanked kinds.
- ASSUMPTION: the Seen counter is the last tick's counts per Creator, logged when they change, not a running total (rung 3: `fansly_revenue._last_seen`). Overturned if the owner wants cumulative counts.
- ASSUMPTION: a row inserted already `cleared` keeps `cleared_at` NULL; only the pending→cleared flip (ticket 77) stamps it, because the feed carries no clear time (rung 3: Fansly inserts cleared with no `cleared_at`). Overturned if a reader needs `cleared_at` on every cleared row.
- ASSUMPTION: until ticket 76, the lane maps story 8's non-renewal sources (subscription, message, post, tip) and counts every other source, renewal included, as `<source>:unbanked` (rung 5). Ticket 76 replaces the renewal key with `renewal:experience` / `renewal:untied`.
- ASSUMPTION: the tracer's sales-records readback uses a `message` row (ppv_message), since sales-records never lists a subscription on any Platform (`sales_attribution._NEVER_REPORTED`, measured); the subscription docs sample is asserted absent there (rung 5). Overturned if the Manager wants subscriptions listed, which would be a house change, not a Fanvue one.
- ASSUMPTION: the tracer reads one 2 h page and ignores `next_cursor`; `earnings` lands without `size`/`order_ids` (always `PAGE_MAX`) until the tickets that page or look up by id need them (rung 5, YAGNI). Overturned by ticket 78 (paging) or the by-id lookup ticket.
- The scan status stamp is one shared helper, `revenue_tick.mark_scanned`, moved out of `fansly_revenue` so both Backend lanes stamp `TransactionScanHistory` the same way (rung 3, no second copy).

## Review
codex · 2026-12-01 (blind call B, then draft call D)
- B1 single writer for the ledger: reject. Already the design (story 1, `revenue.tick` is the only writer).
- B2 alternatives considered: reject. Already covered: the webhook-ledger and the poller-frame routes are named and dropped in Solution.
- B3 durable reversal record: partial. The reversal row is already kept in the original's `raw_json` (Further Notes); refund-date reporting stays out of scope.
- B4 recovery after outage / admin mode / P3 starvation: partial. Accepted the trailing walk widening to the last completed walk (90 d cap), the restart of a rejected cursor and the by-id parent fetch with no dates (stories 16, 29, 30). Rejected the admin `mode`, because the Backend contract has none (Out of Scope). Partial on starvation: the 1/2/rest request split, with the mixed-load trace assumption kept.
- B5 state transitions undefined: reject. Already stories 13-17 plus the transition table.
- B6 linkage holes: partial. Accepted the (creator, buyer, message) check, the outbound Echo price (a cross-spec dependency on Phase 02 story 11), the ownership re-stamp because helpers commit separately, and the late link after a reversal (stories 20, 23, 44). Rejected the customs wake: `customs_watch` reads the ledger (`service/automations/customs_watch.py:9`).
- B7 accounting basis: partial. Accepted the positive renewal join (merged with D5, story 9). Rejected the amount basis, which is already specified; the tip origin, since `tipContext` is already used; and "an initial sub can't prove a renewal", since each kind has its own proof step.
- B8 webhook join undocumented: accept. The openapi documents `data.id` = `transactionOrderId`; the line is rewritten as documented but unmeasured live (Further Notes, Out of Scope).
- B9 seam too narrow: partial. Accepted the stats revenue `include_net` and sales-records readback with sender/converter attribution (Testing seam). Its other seam additions duplicate existing cases.
- B10 `uq_tx_msg` collision: accept. Merged with B6: `link:taken`, no IntegrityError (story 20).
- B11 no falsifiers: partial. Overturn conditions were added to every new ASSUMPTION line; the existing lines already had them.
- D1 circular proof (banking a kind before its fixture exists): accept. The 5-step proof order is: unproven tick, fixture plus kind in one commit, restart and replay, then the lift (Solution, Acceptance).
- D2 stats scoped by header, and run endpoint 202: accept. Stats read via `?account_id=<uuid>&group_by=kind&include_net=true`; a finished tick is read from the TransactionScanHistory stamp (story 55, Acceptance).
- D3 dead webhook wake path in tests: accept. Recorded events go through the receiver, and a free-action sequence banks nothing (Testing, Acceptance).
- D4 invariant checks the wrong proof; consumer seams missing: accept. Fixed Lack→proof table (story 41); each consumer asserted (stories 44, 47).
- D5 renewal tie on a prior subscription is wrong: accept. A positive join only, otherwise `renewal:untied` (story 9, Further Notes).
- D6 by-id pagination, and dispute.created missing from the wake list: accept (stories 16, 38).
- D7 limits (`transactionOrderIds` ≤100 paginates, size default 20): accept (contract in Implementation Decisions).
- D8 ownership for post media and its retry: accept. `media_for_post` path plus the sweep re-stamp (story 23, Implementation Decisions).
- D9 fan_activity reader unserved, and earnings-screen overclaim: accept. Story 56 `Shim.transactions`; the Solution splits ledger screens from Phase 01's aggregate routes.
- D10 `sub_start` and the roster consumer: accept. `sub_start` stays refused; lapse and return go through the lifecycle roster with the `confirms_empty_active_roster` flip (stories 47, 49).
- D11 REFERRALS ownership and post-creation dependency: partial. REFERRALS stays here because the earnings Shim is owned here, and Phase 02 story 48 must drop it (ASSUMPTION). Accepted removing post creation as a dependency (story 43.4, Depends on).
- D12 wrong Lift-table path: accept. `fansly/FANSLY_PARITY_STATUS.md`; the fallback was dropped (Depends on, Further Notes).
- D13 "Fanvue is CRM only" contradicts owner reversal #3: accept. Out of Scope now says there is no new AI revenue path, and `full_ai_revenue` reads the shared ledger with no change.

Six-hats (plan review, 2026-12-01):
- White: price pin open between Phase 02 story 11 and this Phase. **accept**: Phase 02 narrowed story 11 and its pump test to inbound frames with the Echo keeping its offer `price`; Depends on and the ASSUMPTION now cite it as settled.
- White: REFERRALS already Phase 02-free; the request here was stale. **accept**: the "Phase 02 story 48 must drop it" ASSUMPTION is now a plain ownership note (codex D11's dependency is met).
- White: "Fanvue's recipes doc" and its Proofs table do not exist. **accept**: every pointer now names the Fanvue section of `docs/platform-recipe.md`, which Phase 01's recipe commit opens with the Id width row and an empty Proofs table; story 53 adds money, time and purchase rows there.
- Black: Phase 02 story 11 built literally breaks PURCHASE_LINKAGE. **accept**: resolved by the Phase 02 narrowing above.
- Yellow: money has one writer (the Earnings feed). **accept, no change**: webhook money deliveries only wake the tick (Phase 02 story 46).
