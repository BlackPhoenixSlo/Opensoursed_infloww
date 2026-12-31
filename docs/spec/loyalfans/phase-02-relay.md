# Phase 02 — LoyalFans Relay (Platform recipe steps 2–10)

**Objective.** An agency links a LoyalFans Creator from the real modal, reads and answers existing chats, and no unproved action, read mark, send or sale ever leaves or enters the Relay.

## Problem Statement
LoyalFans has no creator API. Its web API reads by POST and marks read by GET, so the verb says nothing about safety. The login has a silent captcha and up to two codes in a window of about four minutes. What an expired token does, whether a read marks a chat, and what a price or an id is are unknown. Guessing any of these shows a fan a read mark, sends twice, or books money that never came.

## Solution
Prove first that a Browserbase login works in time and that its token works through a Creator-type proxy. Capture every free action. Then one whole Shim with an explicit list of reads, everything else closed, one poller per Creator, registered in the same change as the login that links it. Text DM opens only after a Live check. The socket comes later and only makes the poller faster. Money opens only after a receipt.

## User Stories
1. As the owner, I want a go/no-go before any Shim code: a timed manual Browserbase login whose token reads identity and inbox through a Creator-type proxy, while the creator's own login stays alive. (post-login)
2. As a developer, I want every free action (recipe 1–7) recorded and each row proved or ruled out in `loyalfans/RECIPES.md`, with the Trap list filled. (post-login)
3. As a chatter, I want the Relay's background reading to never mark a fan's chat read; each read is measured alone against both sides. (post-login)
4. As an agency, I want a fan to stay the same fan after a rename and a message to keep its place. (post-login)
5. As an agency, I want the session kept in one private file, refreshed by one owner, and a refresh from before a relink thrown away. (post-login)
6. As an agency, I want a Creator paused only when LoyalFans truly ended the session, never for a challenge, throttle or network fault. (post-login)
7. As the owner, I want proof that a saved token left idle past its expiry comes back by refresh, before launch. (post-login)
8. As a chatter, I want chat list, thread and fan in the house's shapes, ids as strings, times in UTC. (post-login)
9. As the owner, I want every call that is not a listed read refused with a reason before anything leaves. (post-login)
10. As a chatter, I want a new fan message to appear once and reach automations at most once (none while no kind is open), through bursts, equal times, second pages and restarts. (post-login)
11. As a chatter, I want my reply sent exactly once to exactly that person, or marked uncertain for me to check, never resent by itself. (post-login)
12. As a manager, I want to link and relink a LoyalFans Creator from a phone or desktop, with captcha and both codes handled in the window, and a fan-only or wrong account refused before anything is saved. (post-login)
13. As a chatter, I want avatars and chat images to load, and only from LoyalFans' proved image hosts. (post-login)
14. As the owner, I want a read-only pilot on the sandbox Creator proved in the app before any send. (post-login)
15. As the owner, I want text DM to open for everyone only after one Live check to the sandbox fan. (post-login, owner's merge word)
16. As a chatter, I want marking a chat read to clear my own badge without telling the fan. (post-login)
17. As a chatter, I want new messages within seconds once the socket wakes the poller, and no loss when it is refused. (post-login; on since 2026-12-27 by the owner's word, told that the socket shows the creator online to fans)
18. As the owner, I want a sale kind booked only after a receipt I approved proves its unit, currency, fee and buyer, once. (post-login, owner's OK per amount)
19. As the owner, I want codes typed only on the linked site's own page, as passwords are today. (pre-login)

## Implementation Decisions
- **Owns.** The `loyalfans` package (transport, session, poller, Shim), its Backend module, login driver, recipes and parity docs, the LoyalFans rows in registry, metadata, Verdict table, app Platform table and image hosts.
- **Interfaces.** The Backend module contract, Live poller contract and `LoginDriver` protocol as they are.
- **Schema.** None. Only if `uid` or message ids fail the fit test: one per-Creator alias table like ADR-0088.
- **Contracts.** Session file: token, user agent, proved uid, slug, minted-at, generation. Read table: method + exact path; the transport refuses anything else unless a proved write method calls it. The Relay's read table and the gate's list are separate (different risks), both fed by the same recipes rows.
- The no-go list in `loyalfans/RECIPES.md` ("No-go list") stops the Phase.
- `lacks` starts as every Lack and `open_kinds` as empty; `dm_send_ledger` on; `heals_sends_by_time` off; `free_follow` and `adjacent_message_ids` off. `usd_ledger` on and `dm_tip_books_sale` off since ticket 28.
- Sales (28, `service/loyalfans_revenue.py`): the only source is the creator's receipts list, `POST v2/funds/transactions-history/list`. The booked kinds are listed in `docs/spec/loyalfans/notes/28-sale-kinds.md`; any other type books nothing and is counted. Chat messages book nothing and no receipt is tied to a message. Amounts are USD by the site's own terms. Only receipts from the Creator's first link (`meta.json` `created_at`) on are booked.
- Backend module, registration, login driver, app row, Verdict row and Lift table land in one change after the Shim reads are proved. Before that the Shim runs from the rig capture through a bootstrap script.
- Send: ownership and grant → recipient bound to the stored thread → durable claim holding operation, recipient, body and our `request_id` → tripwire → one POST with our own `request_id` → confirmed by the server's message id, or by exactly one own row carrying our `request_id`; else uncertain. A body with a price, media or paid field is refused; no 401, redirect or retry repeats the POST.
- Background thread reads stay, with no mark-unread after them: mark-unread tells the fan "seen" (measured, `loyalfans/RECIPES.md`). The cost, the creator's own unread mark on the site, is accepted; the owner may overturn it, so the poller reads threads in one function only.
- The upload keys in the identity answer are dropped at the transport boundary: never returned, saved or logged.

## Testing Decisions
- Transport and read table: every known write path refused, GET writes included.
- Shim shapes on scrubbed fixtures, and the Capability test (prior art: `privacy/test_shim_shapes.py`).
- Session store and dead-session classifier tables, with a relink racing a refresh.
- Bootstrap from a capture, on made-up capture files (prior art: `privacy/test_bootstrap.py`).
- Poller against a fake API: burst, equal times, second page, restart.
- Send against a fake API: lost answer, crash after post, repeated echo.
- Registry, Verdict, Lift, dispatch and image-host tests already in the repo.
- Login driver on fake pages (prior art: the Privacy driver's tests), then the real modal.
- Running app on the sandbox accounts: screenshots plus the stored row.

## Acceptance
```sh
venv/bin/python scripts/run_tests_parallel.py --pytest loyalfans -j 4
python3 service/tests/test_platform_registry.py
python3 service/tests/test_platform_kind_verdicts.py
# manual: sandbox link, inbox, live inbound, image: screenshots + DB rows
# manual: owner merges; Live check of one text DM; owner-approved proof purchases
```

## Depends on
Phase 01's sitting: both accounts proved. Nothing else: a stalled Mirror does not hold the Relay.

## Out of Scope
- Delegated access as a lane, extension, paste: only if story 1 fails.
- PPV, vault, mass, groups, edit, unsend, online state: each needs its own proof later.
- A Socket.IO library shared with Privacy.
- FX: ADR-0083.

## Further Notes
- ASSUMPTION: the poller is fast enough for chatters until the socket lands. If not, story 17 moves before the pilot.
- ASSUMPTION: `request_id` comes back on the stored message (bundle shows the field, no answer seen). If not, a lost send answer always ends uncertain.

## Review
Reviewer: codex (blind call, then draft call) + six-hats, 2026-12-25. Numbers in brackets are build tickets, all done except 28 (`docs/spec/loyalfans/notes/28-sale-kinds.md`); notes removed 2026-12-30.

- accept: free actions had no fixed target → sandbox fan's uid only, one named call at a time, never paid, mass or broadcast (14).
- accept: a send could repeat on 401, redirect or a second submit → durable claim with the operation, no repeat (19).
- accept: a send body can carry a price or media → refused (19).
- accept: refresh belongs last in the sitting → its own ticket (20); the session store waits for it (15).
- accept: the idle check could pass without expiry, or use the token 20 refreshes → own spare token, expiry shown first (16); the pilot waits for it (24).
- partial: delegation measured only if the direct login is refused (13); the map's "measured once" was meant for that case.
- accept: Backend module folded into registration, not behind send code (22).
- accept: second code told apart from a refused first code (22).
- accept: Dockerfile copies and image import proof (22).
- accept: "automations once" clashed with "no automation" → handed on once, none runs (18).
- accept: money row too thin → per-row currency and amount, gross and net, holds, reversals, history, owner's OK per amount (28).
- partial: lift needs a merged main sha, so branch work cannot finish it: 25, 26 and 28 are merged; 28 stays open only for the kinds waiting for a first real receipt (`docs/spec/loyalfans/notes/28-sale-kinds.md`).
