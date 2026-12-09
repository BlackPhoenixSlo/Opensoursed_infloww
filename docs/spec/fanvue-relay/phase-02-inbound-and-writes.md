# Phase 02 — Inbound + writes

**Objective.** A linked Fanvue Creator's chats arrive live through the Fanvue poller (and, from recorded payloads, the webhook receiver), and every Fanvue write the plan keeps runs through `FanvueShimClient` behind the 04 G1–G7 gates. Each Fan-facing write is a Live-check method that lifts per Shim method in two commits, and every automation kind, AI ones included, reaches Fanvue the same way it reaches OnlyFans and Fansly, or answers a named `platform_lacks:` refusal.

## Problem Statement
Once Phase 01 is done, a chatter can see a Fanvue Creator's inbox, but nothing new shows up on its own and nothing can be sent. A Fan's message shows only after a manual refresh. The composer, mass sends, vault upload, posts, lists, notes and mark-read all refuse, and every automation reads Blocked, AI chat included. Some code paths still assume a numeric Creator id. Our own message comes back from the echo with no sender, so it never shows in the open thread. "Go live" answers a confusing 400. If Fanvue's own automated messages are switched on (welcome, expiry, resubscribe, purchase thank-you), turning ours on would message the Fan twice. Fanvue also delivers webhooks that we cannot receive or verify yet.

## Solution
- **Live inbox.** The Fanvue poller runs as the Creator's Live connection. New Fan messages, our own sends and the Creator's own sends land in the inbox and the open thread within one poll tick, and the poller never marks a chat read. A chat's Chat cursor moves only past messages already committed to the DB, and each message fires its automation hooks once, however many times poll and webhook deliver it. The typing indicator is real.
- **Writes, tested on the fake.** Every write the plan keeps is built on the Fanvue API and tested on the Fanvue fake: single DMs, unsend, mass messages, vault upload and folders, posts, custom lists and their members, notes and nickname, mark read and unread.
- **Fan-facing writes need a grant.** Every write that reaches a Fan refuses `platform_lacks:<method>` until a default-off Live-check grant names one Fan or one list. The owner runs the live check on the sandbox Creator↔Fan chat once the Manager thread releases it, and a second commit then lifts that method.
- **Automations.** AI automations (Full AI, autoreply, welcome chatter, follow-ups, reply funnels, Copilot and the rest) run exactly as on OnlyFans, through the shared reply chain, and lift with `send_message`.
- **Native automations.** A templated welcome, expiry, resubscribe or purchase message whose Fanvue native trigger is on skips with `native_automation:<trigger>` instead of double-messaging.
- **Webhooks.** A webhook receiver verifies signatures, stores each delivery before answering, applies it and replays it after a restart. It is proven on recorded payloads. The poller keeps its own cadence whatever the webhooks deliver; the Webhook handoff waits for live traffic on AE, as do live registration and delivery.

## User Stories
1. As a chatter, I want a Fan's new Fanvue message to appear in the inbox and the open thread within one poll tick (10 s), so that I can answer without refreshing.
2. As a chatter, I want messages the Creator sent from Fanvue itself, and messages our app sent, to appear as outbound in the thread, so that the conversation is complete.
3. As a chatter, I want an outbound echo for a UUID Creator to resolve to the right chat in the browser (`resolveChatTarget`) and in the Relay's inbox cache (`fromUser.id` is the Creator's account id, not null), so that my own send shows up where I sent it.
4. As a chatter, I want background reads to never mark a Fan's chat read on Fanvue, so that the Fan's side and the Creator's unread state stay true.
5. As a chatter, I want the unread badge to follow Fanvue's `unreadChatsCount`, and each chat's own `isRead`, including a chat marked unread with no new message, so that unread matches Fanvue.
6. As a chatter, I want messages dated before the poller connected to be stored as history (no automation hooks, no unread patch), so that a reconnect does not fire automations on old messages.
7. As a chatter, I want the typing indicator to show on Fanvue while a reply is really being prepared, so that Fans see the same cues as on OnlyFans.
8. As an owner, I want the poller to spend only its P2 Admission share (40 points per 60 s, plus unused P3), batch only the chats that changed, read `/v1/chats/unread` every 60 s, sweep quiet and off-page chats on a rotation, retry a chat on its own on `hasMore` or a batch error, slow to 30 s after 5 idle minutes and spread a cold catch-up across ticks, deferring continuations and sweeps to the next window once the share is spent, so that live reads never starve human or automation sends.
9. As an owner, I want each chat's Chat cursor to move only past messages whose `messages` row is committed, with time overlap and UUID dedupe, so that a broadcast, a delete, a dropped persist-queue item or a crash never skips a message.
10. As an owner, I want every per-chat message read to send `markAsRead=false` explicitly on the pinned API version (the batch route has no such field), so that a default change on Fanvue's side cannot mark chats read.
11. As an owner, I want inbound Fanvue frames never to carry `price`, `tipAmount` or purchase fields, and our outbound Echo to keep the offer `price` (stored by `echo_row` with `is_paid=False`, no `transactions` row) while never carrying tip or purchase fields, so that the DM writer never banks money (money is Phase 04's Earnings feed) and `purchase_followup` still finds the paid offer (`price_cents > 0`).
12. As an owner, I want "Go live" on a Fanvue account to answer `platform_lacks:live_window` instead of `400 X-Account-Id required`, so that the refusal is honest.
13. As an owner, I want `events.py` to keep a UUID account id as a string (pinned by a test), so that live event fan-out carries the right Creator.
14. (Moved: the chat-media `from_user` filter is Phase 01's, "Chat media"; this Phase adds fan-sent media to it only if the Manager thread asks.)
15. As an owner, I want the `of_upload` "message id + 1" read and the `scrape_chats` gap detection to be skipped on Fanvue, so that time-ordered Id aliases are never treated as adjacent.
16. As a chatter, I want to send a single DM (text, vault media, PPV, a GIF from a known GIF id) to one Fan from the composer, so that I can chat on Fanvue as I do on OnlyFans.
17. As a chatter, I want a paid Fanvue send refused before it leaves when it is under $3, has a price but no media, has more than one free preview or has media still processing, so that the Fan never gets a broken or free PPV.
18. As a chatter, I want a message over 5000 characters, or one with tagged users or locked text, refused with a named reason before any claim, so that Fanvue never rejects it half-sent.
19. As a chatter, I want to unsend a message I sent, so that a mistake can be taken back.
20. As a chatter, I want to send a mass message to one list (custom, system smart or dynamic smart), with media, a price and excluded lists of any of those kinds, and to unsend it, so that mass messaging works on Fanvue.
21. As an owner, I want each mass send to take the send-ops ledger path (as Fansly's does, also off Cells) and carry Idempotency-Key = its send-op id, with the body byte-identical for that op id and a 409 recorded as uncertain, not refused, so that a retry never sends twice.
22. As an owner, I want a scheduled mass message refused with `platform_lacks:schedule_mass_message` (Fanvue picks the recipients again at send time), so that a scheduled send cannot reach a different audience from the one checked.
23. As a chatter, I want to upload media into the Fanvue vault and file it into vault folders, so that I can attach it to sends.
24. As a chatter, I want to see `platform_lacks:create_post` / `platform_lacks:delete_post` on Fanvue until an audience-proof ADR exists, so that a wall post never goes out unchecked.
25. As a chatter, I want to create, rename and delete custom lists, and add or remove Fans from them, so that lists and smart-list sync work on Fanvue.
26. As a chatter, I want to set a Fan's note (read first, because Fanvue replaces the whole note) and nickname (30 characters at most), so that the fan drawer's profile push works.
27. As a chatter, I want to mark a chat read when I open it and mark it unread on demand, and have mark-all-read work through in background batches of 50, so that unread is mine to control. Mark-read is RW unless the W read shows the Fan a seen receipt; then it becomes a Live-check method like `send_message`.
28. As an owner, I want a Creator reply on Fanvue to clear unread at every reply-side reset (the Echo writer, `read_flip.after_reply`, the attribution preview update, the badge Echo, Full AI's after-burst read and the app's first-send read) exactly as on OnlyFans and Fansly, because a Creator send reads the chat on Fanvue while a read never does (measured on the sandbox), so that the local unread matches Fanvue's own.
29. As an owner, I want every Fan-facing Fanvue write (`send_message`, `unsend_message`, `send_mass_message`, `unsend_mass_message`, `delete_list`) to refuse unless a `PLATFORM_LIVE_CHECK` grant names its one Fan or one list, checked per target at every caller (the composer route, both single-DM schedule routes at enqueue, the scheduled-send executor at fire, the direct unsend route, the mass routes and every automation) before any typing, claim, group or enqueue, so that nothing reaches a real Fan before a live check, and a grant for one Fan never lets a send reach another.
30. As an owner, I want each lift to land as two commits per Shim method and Branch (commit 1: code plus the caller check; commit 2: `Live check <date>, Relay <sha>`, the requirement dropped), each after a W read on the sandbox chat, and each Live check seen Fan side and in the persisted Creator-side row (a list grant also needs a Complete read holding only the sandbox Fan, re-read just before the POST), so that every lift has a recorded proof.
31. As an owner, I want the W sessions to start only after the Manager thread releases the Creator↔Fan chat, so that the two threads never read or mark the same chat at once.
32. As an owner, I want Fanvue mass sends allowed on exactly the branches its Shim lists (media, exclude_lists, unsend), with the excluded lists actually passed to Fanvue and to the audience proof, while Fansly's rows stay unchanged (G1), so that per-Platform broadcast scope is data, not code.
33. As an owner, I want the mass unsend callers to treat a `live_check` marker as "needs a grant", not as a hard refusal (G2), so that a granted live check can actually run.
34. As an owner, I want Fanvue's API error, ListGone and marker classes shared with Fansly's in every catch tuple (G3), so that a Fanvue 404 or 5xx is handled like any Platform error and never 500s.
35. As an owner, I want auto_follow refused at kind level (`platform_lacks:follow_user`) before its preview and its run, with a dry-run row (G4), so that no per-fan `get_user` reads are spent on a kind that cannot run.
36. As a chatter, I want every AI automation (Full AI chat and live, autoreply, welcome chatter for info, send_followup, reply_mass_funnel, AI-written steps, Copilot, vault AI, onboarding profiling, Ultra / assistant) to run on Fanvue exactly as on OnlyFans, through `finalize_draft` → `shape_parts` → `apply_typo_throttle` → `hold_with_typing`, so that Fanvue is a full Platform.
37. As an owner, I want AI kinds to get Verdict rows like any other kind and lift with the `send_message` live check, with no `platform_lacks:ai_messaging` anywhere, so that the owner's reversal holds.
38. As an owner, I want AI automation sends to always find room in the P1 share: typing pings are try-admit only and give way to sends, so that a busy poller or a mass send never stalls AI replies.
39. As an owner, I want our subscriber, follower and free-trial welcomes, expiry messages, resubscribe messages and purchase follow-ups to skip with `native_automation:<trigger>` and a warning when the matching Fanvue native trigger is enabled, so that a Fan is never messaged twice.
40. As an owner, I want an unreadable native-trigger list to skip the templated send (`native_automation:unknown`), so that a read failure never causes a double message.
41. As an owner, I want `POST /webhooks/fanvue` to answer Fanvue's unsigned verification probe with 200, so that registration on AE can succeed later.
42. As an owner, I want each delivery's signature checked on the raw bytes: read `t` and every `v0` MAC (rotation included), reject skew over 300 s, compare with `compare_digest`, and accept any configured secret, so that forged deliveries are rejected.
43. As an owner, I want each verified delivery stored in `fanvue_webhook_events` and committed before the 200, marked applied only after its write commits, and replayed at boot if unapplied, so that no delivery is lost or applied twice.
44. As an owner, I want a delivery whose signed `data.creator.uuid` matches no linked Creator, an unknown type or a legacy flat name to get a 2xx and be logged and dropped, so that Fanvue never retries noise.
45. As a chatter, I want a `message.deleted` delivery to tombstone the message (even when it arrives before its create), and read or mark-unread deliveries to reconcile that chat's row, so that deletes and read state match Fanvue.
46. As an owner, I want payment, refund and dispute deliveries only to wake the revenue tick, never to bank money, so that the Earnings feed stays the one money writer.
47. As an owner, I want the poller to keep its own cadence (10 s, 30 s when idle) whatever the webhooks deliver, so that a webhook takeover can never silently lose messages before a Webhook handoff is specified on live AE traffic.
48. As an owner, I want the UNREAD_TOTAL, WALL_MEDIA and PROMOTION_TYPE Lacks each lifted only by a commit that cites a W read of that Lack's own route from the sandbox session, so that a Lack lifts on evidence.
49. As an owner, I want every kind whose Verdict row this Phase moves added to Fanvue's `open_kinds`, so that Phase 01's `not_built:unproven_kind` executor hold no longer stops a kind the Verdict table says runs.
50. As an owner, I want scrape_chats / scrape_fan, s4s_check and autoreply folder / gone_folder to run as reads (R), so that ticket 04's read rows are live too.

## Implementation Decisions

- **Owns.**
  - `fanvue/fanvue_poll.py` (`FanvuePoller`, new).
  - `fanvue/fanvue_webhook.py`: a pure verifier and translator, new.
  - `service/fanvue_webhook_api.py`: the receiver route plus boot replay, new.
  - The write half of `fanvue/fanvue_shim.py`.
  - `service/fanvue_backend.py`: `ws`, `check_sendable` and the native-trigger read.
  - The Fanvue fake's write endpoints and effect classes.
  - `service/side_effect_gate.py` (G1, G2, native skip).
  - `service/platforms.py`: two new fields, the Fanvue flag values, and the moved kinds in Fanvue's `open_kinds`.
  - The G3 catch sites in `service/of_paging.py`, `service/server.py` and `service/side_effect_gate.py`.
  - `service/automations/auto_follow.py` (G4).
  - `service/automations/unsend_messages.py` (G2).
  - The native-skip call sites in `service/automations/send_welcome.py`, `service/automations/lifecycle_messages.py` and `service/automations/purchase_followup.py`.
  - The adjacency sites in `service/of_upload.py` and `service/automations/scrape_chats.py`.
  - `service/event_transcoder.py`: the echo `fromUser.id` and the unread zeroing (G7).
  - The `read_flip.after_reply` call in `service/server.py` and the preview unread reset in `service/attribution.py` (G7).
  - The per-target caller checks in `service/send_ops.py` (`_capable`) and the composer, single-DM schedule, scheduled-send executor and direct unsend routes in `service/server.py`.
  - `service/send_tripwire.py`: a 409 from a Shim's uncertain error records `uncertain`, not `4xx`.
  - The `SENDS_EXCLUDED_LISTS` sites in `service/automations/send_mass_message.py` and `service/mass_queue_api.py`.
  - `try_admit` in `fanvue/fanvue_client.py`.
  - The strict mode of `event_transcoder.transcode`.
  - `service/of_live_window.py`.
  - `app/hooks/useInboxRealtime.ts`.
  - The Fanvue rows of the Verdict table (`service/tests/test_platform_kind_verdicts.py` and `_kind_verdicts_*.py`).
  - The Fanvue Lift table.
  - `docs/fanvue-read-surface.md` gains the write routes.
- **Interfaces.**
  - **`FanvuePoller(client, *, clock)`.** It meets the pump surface `service/server.py` already uses:
    - `events()` is an async iterator of OF-shaped dicts. Inbound is `{"api2_chat_message": {…fromUser: {id: fan alias}…}}`. Outbound (the Creator's own sends, our app's and native sends) is the Echo shape: `chatUserId` = fan alias and no `fromUser`.
    - `connected_at`.
    - `send_typing(fan_alias) -> bool`: `POST /v1/chats/{uuid}/typing`, at most one per fan per 10 s, try-admit (never waits). It answers False when P1 has under 20 points left in the window. Try-admit is a non-blocking `try_admit(priority, points) -> bool` this Phase adds to `fanvue_client` (an atomic check-and-reserve), because Phase 01's client exposes only the blocking `request`.
    - `stop()`.
    - `backend.ws(client)` returns it. No other pump change.
  - **Write methods on `FanvueShimClient`** (OFClient names; every id in and out goes through the Alias map; every text field passes the shared `_guard_outbound` floor as Fansly's does):

    | Method | Fanvue call | Marker | Grade path |
    |---|---|---|---|
    | `send_message` (text, mediaUuids, price in cents, one `mediaPreviewUuid`, gif) → `{id: alias, createdAt}` | `POST /v1/chats/{u}/message` (answers only `messageUuid`; the Shim mints the alias from the Relay send start and returns it as `id`, so attribution, Echo, poll and webhook agree on one alias) | `platform_live_check` | FW (two commits) |
    | `unsend_message` | `DELETE /v1/chats/{u}/messages/{m}`, then alias tombstone | `platform_live_check` | FW |
    | `send_mass_message` | `POST /v1/chats/mass-messages` with Idempotency-Key = the send-ops claim's op id (read from the `send_tripwire` claim ContextVar); a 409 raises an uncertain error, not a refusal | `platform_live_check` | FW per Branch |
    | `unsend_mass_message` | `DELETE /v1/chats/mass-messages/{m}` | `platform_live_check` | FW |
    | `schedule_mass_message`, `cancel_scheduled_mass_message` | none | `platform_unsupported` / `platform_blocked` | Lack |
    | `upload_media`; vault folder create / rename / delete / add / remove | `/v1/creators/{own}/media/uploads…`; `/v1/creators/{own}/vault/folders…` | built | RW |
    | `create_post`, `delete_post` | `/v1/creators/{own}/posts…` (built and fake-tested only) | `platform_blocked` until an audience-proof ADR (ADR-0069) | Blocked |
    | `create_list`, `rename_list`, `add_user_to_list`, `add_users_to_lists`, `remove_user_from_list` | `/v1/chats/lists/custom…` | built | RW |
    | `delete_list` | `DELETE /v1/chats/lists/custom/{l}` | `platform_live_check` (list target) | FW |
    | `set_fan_note` (GET then full PUT), `set_fan_custom_name` (≤30) | `/v1/chats/{u}/notes`, `PATCH /v1/chats/{u}` `nickname` | built | RW |
    | `mark_chat_read`, `mark_chat_unread`, `mark_all_chats_read` (P3, batches of 50) | `PATCH /v1/chats/{u}` `isRead` | built; `platform_live_check` instead if the W read shows the Fan a seen receipt | RW (FW if seen) |
    | `mute_chat`, `unmute_chat` | `PATCH /v1/chats/{u}` `isMuted` (Creator-side only) | built | RW |
    | `native_triggers() -> frozenset[str]` | `GET /v1/creators/{own}/chats/automated-messages` (enabled rows) | built (read) | R |

  - **Platform fields.**
    - **`Shim.BROADCAST_BRANCHES_ALLOWED: frozenset[str]` (G1).** Fanvue allows `media`, `exclude_lists` and `unsend`; Fansly's is empty. `_broadcast_branch` skips any allowed branch, and an allowed `unsend` lets `unsend_after_hours` through to `unsend_mass_message`'s own check. The plain broadcast (no extra Branch) lifts with the first mass Live check.
    - **`Shim.SENDS_EXCLUDED_LISTS: bool`.** It replaces the `fansly` test in `send_mass_message.py` and `mass_queue_api.py`: Fanvue keeps `excluded_user_lists` on the gated path (ledger + `_before_broadcast`) and passes it to the Shim and to the audience proof; Fansly keeps stripping it.
    - **`Shim.SEND_REFUSALS` and `send_refusal` (G5).** `tagged_users` and `locked_text` refuse, and so does text over 5000 characters (`platform_lacks:text_length`). Send callers already pass the part to `side_effect_gate.send_refusal`; they now include `text`.
    - **`check_sendable` (G6).** Rules for a paid send:
      - the price is converted from dollars to cents, and anything under 300 is refused with `platform_lacks:message_price`;
      - a price with no media is refused with the same reason;
      - more than one preview is refused with `platform_lacks:multiple_previews`;
      - media still processing raises a plain `FanvueAPIError`, which is retryable and not a Lack. The media read runs at the caller's priority.
    - **No reply-unread field (G7).** A Creator send reads the chat on Fanvue, so every reply-side reset (`event_transcoder._write_echo`, `read_flip.after_reply`, `attribution._advance_chat_preview`, `badge_reads._on_echo`, Full AI's after-burst read, the app's first-send read) clears unread on every Platform; `unread_follows_api` keeps Fanvue's own count authoritative.
    - **`Platform.send_reads_chat` (Fanvue only, app mirror `sendReadsChat`).** Full AI's after-burst read makes no mark-read there, upstream or local (the send already read the chat; a read could clear a Fan DM not yet polled or committed after the newest-inbound check): reply attribution owns the chat-row clear behind its forward-only stamp, and the badge stores get `read_flip.after_reply` at the reply's send-start stamp; the app's first send posts no mark-read at all (the Relay's reply reset and the send's own chat-list bump, which skips a row newer than the send, own the badge). `read_flip.after_reply` registers a flip on the fence, so a poll snapshot taken before the reply cannot bring its unread back through a same-head row. The Shim stamps the reply at its send start, so a Fan DM that Fanvue stamps while the POST is in flight stays newer than the reply and keeps its unread and preview; when the local head is our own reply and the API head is already stored, the poll takes the API count (Relay clock ahead of Fanvue); every poll count write is a compare-and-set on the local head and the local count it read, so an ingest landing in between keeps its increment. Head, time and preview are never taken from the poll.
    - **New field `Platform.adjacent_message_ids: bool = True`.** Fanvue sets False. The `of_upload` vault-fan-send read and the `scrape_chats` gap detection skip when it is False.
    - **Fanvue's flag values are as 04 §5.** `free_follow` False, `list_page` None, `retry_unconfirmed_list_adds` True, `mass_walk_flags_need_walk` True, `manual_mass_fan_hold` True. Phase 01 sets them; this Phase relies on them.
  - **`side_effect_gate.native_automation_skip(account_id, client, kind, audience=None) -> str | None`.** Returns `native_automation:<trigger>`, or None. It returns None when the Shim has no `native_triggers`, so OnlyFans and Fansly are untouched. The mapping lives in the Fanvue backend as data:
    - `send_welcome` subscribed → `new_subscriber`;
    - `send_welcome` followed → `new_follower`;
    - `send_welcome` free-trial fans → `new_free_trial`;
    - `resubscribe_message` → `re_subscribed`;
    - `expiry_message` → `subscription_canceled` or `free_trial_ending`;
    - `purchase_followup` → `new_purchase`.

    It is read once per run, at P1. It runs after the kind's Lack and refusal checks and before any claim.
  - **G2.** `unsend_messages` calls `classify`. A `live_check` verdict routes to the per-target `live_check_fan` / list check, never the targetless `live_check_ungranted`; only `missing`, `unsupported` and `blocked` hard-refuse.
  - **Per-target caller checks.** `send_ops._capable` takes the target and uses the per-target check. A per-target check runs before any typing, claim, group or enqueue at: the composer route (both the `send_ops.dispatch` and the `check_permit` branches), both single-DM schedule routes at enqueue, the scheduled-send executor at fire (the grant may have gone), the direct unsend route, the mass routes and every automation (`burst_refusal` already does it for its users). The Shim's marker wrapper only calls through, so these caller checks are the gate.
  - **G3.** `ListGone` and the marker factory move to one shared Relay module that both Shims import. `platforms.API_ERRORS` is the tuple of every Backend's `APIError`, and it replaces the `(OFAPIError, FanslyAPIError, …)` tuples at the cited catch sites.
  - **G4.** `auto_follow` checks `classify(Shim, "follow_user")` at kind level before preview and before run.
  - **`of_live_window` refuses any account whose Platform has a Backend with `platform_lacks:live_window`.** The check runs before the digits check.
- **Schema.** None. `fanvue_ids` and `fanvue_webhook_events(event_id PK, account_id, type, raw, received_at, applied_at)` ship in Phase 01's single Fanvue migration. Chat cursors live in the account dir as `fanvue_poll_cursors.json` (atomic write). Losing the file costs only a capped cold catch-up, because UUID dedupe makes the re-read harmless.
- **Poll commit rule.** The pump is unchanged, and its persist queue is lossy, so the poller never trusts its own emit. Each tick it looks up the `messages` rows of the uuids it emitted last tick. A chat's cursor advances to its newest message with every older emitted message committed; a uuid still missing is re-emitted once, then left to the rotating sweep. Each uuid is emitted at most once per Creator: the poller keeps the set of uuids emitted or applied by webhook (seeded from `fanvue_ids` at start) and drops any it holds, so overlap reads and webhook deliveries never fire automation hooks twice.
- **Paging contract.** One batch shares one `sinceMessageUuid`: the oldest cursor among the chats in it, with uuid dedupe dropping what each chat already has. A chat with `hasMore`, a batch error, or a mass message (the batch route omits mass messages) is re-read on its own through the thread GET with `sentBefore` and `markAsRead=false`. Equal `sentAt` values take the alias `sentAt_ms*1000+k` in uuid order (ADR-0088), so a page boundary inside one millisecond keeps stable aliases. `/v1/chats/unread` is read every 60 s, and a rotating sweep re-reads quiet and off-page chats. Continuations and sweeps defer to the next window once P2 and unused P3 are spent; worst case per minute is 6 batch ticks × (1 + 5) + 1 unread read = 37 points, leaving 3 for continuations inside P2's 40.
- **Contracts.**
  - **`POST /webhooks/fanvue`.**
    - It is an exact path in `_UNAUTHENTICATED_PATHS` and exempt from the isolation middleware.
    - It reads `X-Fanvue-Signature: t=<ts>,v0=<mac>[,<mac>]` over `<t>.<raw body>`. It never trusts `X-Fanvue-Topic`; the type comes from the signed body.
    - Answers:
      - the unsigned `fanvue.webhook.verification` probe → 200;
      - a bad or missing signature, or skew over 300 s → 401;
      - a duplicate `event_id` → 200, nothing re-applied;
      - an unknown Creator, a type outside `creator.*` or a legacy flat name → 200, logged and dropped (no row);
      - anything else → 200 after the row commits.
    - Secrets: the Fanvue app's signing secret from the Developer Area **Events** tab, in host env `FANVUE_WEBHOOK_SECRET` (comma list during rotation). Per-subscription `whsec_…` secrets wait for API registration (AE).
    - Handled `creator.*` types and what each does:
      - `message.received`, `message.sent` → a frame; direction comes from the type, never from the body's `sender`;
      - `message.mass_sent` (no `fan`, one event per send) → no frame: stored, marked applied, and a nudge that pulls the next rotating sweep forward;
      - `message.deleted` → a tombstone plus `mark_unsent`;
      - `message.read`, `chat.marked_unread` → chat row reconcile;
      - `payment.*`, `refund.created`, `dispute.created`, `reward.*` → wake `revenue_tick` only (`dispute.flagged` wakes nothing, Phase 04 story 38).

      Every other `creator.*` type is stored and marked applied with no effect. `message.deleted` covers single unsends only; mass unsends and takedowns reconcile through the sweep.
  - **The frame contract is the one the transcoder already consumes.** Write routes are the existing `/api/of/v2/*` routes with `X-Account-Id = <creator uuid>` and are listed in `docs/fanvue-read-surface.md`.
- **Priority (Admission share).** Write routes enter at P0, automation lanes run at P1 (the ContextVar default), the poller at P2 (borrowing only unused P3), and mark-all-read, media-ready backfill and the webhook-woken revenue wake at P3. Upload parts are debited to the upload-parts counter only.
- **P1 room for AI sends.** AI replies send more parts per reply than templated sends, and each part may ping typing. Typing is the only P1 caller that is try-admit, so sends always queue ahead of typing. P1 may borrow unused P2 and P3 points within the window, under 04's borrow rule (a higher priority borrows a lower one's unused share). A mixed-load trace test pins it: the poller at its worst case (37 points plus continuations and sweeps, which defer once P2 and unused P3 are spent), one mass send, 12 AI replies a minute at 3 parts each, and human P0 clicks. Every send is admitted within its window, and typing drops first.
- **Webhook apply path.** The frame goes through `event_transcoder.transcode(frame, strict=True)`, awaited, not through the lossy queue. Strict mode re-raises write errors instead of logging `transcode_exception`, writes the Echo row even while a send is in flight (attribution then updates it), and reports whether the row is new. Only a new row fires `relay_hooks.fire_inbound_message` and the transcoder hooks, and the frame then goes to `events.broadcast` for SSE fan-out. `applied_at` is set in a second commit only after strict mode returns. At boot the replay re-applies rows with a null `applied_at`, oldest first. Delivery dedupe (`event_id`) is separate from message dedupe (uuid→alias, plus the poller's emitted set). A create that arrives after its tombstone stays unsent.
- **No Webhook handoff here.** Webhook deliveries apply beside the poll (uuid dedupe keeps hooks to one per message) and never change the poller's tick. The handoff state machine is Out of Scope until live AE traffic can exercise it.
- **Two-commit lifts (ADR-0070 → commits, owner: no PRs).**
  - **Commit 1** ships the method as `platform_live_check` with the caller checks.
  - **The live check:**
    - the owner runs a local Relay with `PLATFORM_LIVE_CHECK=<creator uuid>:<method>:fan=<sandbox fan alias>` (or `:list=` for mass and `delete_list`);
    - a list grant needs a Complete read of that custom list holding only the sandbox Fan, re-read just before the POST (ADR-0070); excluded lists are part of that audience;
    - it runs after a W read on the sandbox chat;
    - it runs only once the Manager thread has released that chat;
    - the record is a Fan-side screenshot plus the persisted Creator-side row, and the settled inbox and thread.
  - **Commit 2** records `Live check <date>, Relay <sha>` in the Lift table and drops the marker for that method and Branch.
  - **Order:** `send_message` (lifts every single-fan DM kind, AI ones included), `unsend_message`, `send_media_message` (ticket 42; owner stand-in 2026-12-05, rung 2: the Fan-grant DM methods before the list-grant ones), `send_mass_message` plain broadcast, then media, then exclude_lists, `unsend_mass_message` (and the `unsend` Branch), `delete_list`, and `mark_chat_read` only if the W read made it a Live-check method.
  - **The live-check grants are evidence gates, not feature flags,** so the `flags_off` sweep must not flag them; commit 1's message says so.
- **AI kinds.**
  - No Fanvue branch in any writer or prompt. No new or changed prompt, so `docs/prompts/README.md` is untouched.
  - Every kind whose row moves below joins `FANVUE.open_kinds`, which lifts Phase 01's `not_built:unproven_kind` executor hold for it; the AI kinds take the 04 FW rows.
- **Verdict rows this Phase moves** (04 §3 is the source; anything not listed stays as Phase 01 left it):
  - **FW single-fan DM kinds:**
    - welcome_chatter_for_info, birthday, send_followup, nudge_online_fire, reply_mass_funnel (landed + walk), promo_reactivate;
    - full_ai_chat and full_ai_live, preview_ppv (one preview), autoreply run and leak;
    - unsend chat, priority_mass list / fans / following, send_welcome (subscribed / followed);
    - scheduled_send text.

    Each reads `gated:platform_lacks:send_message` ungranted and `same` granted on one Fan.
  - **send_mass_message:** broadcast, media, exclude_lists and unsend move to FW. Recipients, filters, funnel, extras and autofence stay as on Fansly.
  - **RW:**
    - smart_list_sync stale / chat / tombstone;
    - apply_profiles push;
    - mark-read (FW instead if the W read shows a seen receipt).
  - **R:** scrape_chats / scrape_fan, s4s_check, autoreply folder / gone_folder (04 §3).
  - **Lack:**
    - schedule_mass_message;
    - auto_follow at kind level;
    - nudge_online incomplete.
  - **Stays Blocked:** auto_stories, auto_posts, s4s_post, the send_welcome toggle, mass_premade to smart lists.
  - **$ rows stay refused by their Lacks:** they lift in Phase 04. The native skip sits behind those Lacks.
  - **Blacklist kinds match per Creator** (ADR-0088).
- **Pre-connect messages** are written by the history path `scrape_chats` already uses, not by the live transcoder, so no automation hooks fire and the unread count is untouched.
- **Fixtures** use synthetic UUIDs only. Any real sandbox UUID goes into the public-sync id map (07 site 7).

## Testing Decisions
Seams, highest first:
1. **The Verdict harness, the main seam.** It is `service/tests/test_platform_kind_verdicts.py` driving each automation kind through the job runner against Phase 01's Fanvue fake, extended with write endpoints and effect classes. It proves:
   - every Fanvue row, and the inventory staying complete;
   - G1, G2, G4, G5 and G6 as zero-effect refusals;
   - the granted single-fan case per lifted method;
   - the AI kinds' rows;
   - the native-trigger skip, which is zero effects with the trigger on and the normal send with it off, and `native_automation:unknown` with zero effects when the trigger read fails (40). Lack-held $ kinds are driven with the Platform's lacks narrowed in the test;
   - the falsifiers: every ungranted entry point (composer, both single-DM schedule routes, executor at fire after the grant is removed, direct unsend, mass routes, each automation) leaves zero fake writes **and** zero local claims or enqueues (send_ops rows, scheduled jobs, mass runs, DM groups, typing pings); a one-Fan grant never reaches a second Fan;
   - G4 as zero `get_user` reads, not only zero writes;
   - story 21 as two attempts of one mass op: same Idempotency-Key, byte-identical body, and a 409 recorded `uncertain` in the ledger;
   - the gated mass path passing `excluded_user_lists` to the fake on Fanvue and not on Fansly.

   The checks are on effects (the fake's write log and local rows), never on calls.
2. **The pump.** `_ws_pump_for_account` runs over `FanvuePoller` on the fake, through `event_transcoder`, to the DB rows and the `relay_cache` inbox patch. It covers inbound and Echo rows, `fromUser.id` equal to the UUID, no unread patch for pre-connect history, a partial-page crash with no gap, a dropped persist-queue item that holds the cursor and is re-emitted, exactly one `on_inbound_message` per message across poll overlap plus a webhook delivery of the same uuid, `hasMore` and batch-error per-chat retries, the 60 s unread read and the rotating sweep, `markAsRead=false` on every per-chat read, no money fields on inbound frames, our Echo keeping its offer `price` with `is_paid` False and no `transactions` row (11), the UUID account id published as a string by `events.py` (13), and both adjacency sites skipping (15).
3. **The ASGI app.**
   - `POST /webhooks/fanvue` with recorded payloads: the documented examples, signed in-test with a test secret. It covers the probe, a rotation pair, skew, a replayed `event_id`, an unknown Creator, a tombstone arriving before its create, a `received` event with `sender:"creator"` staying inbound, `mass_sent` writing no frame, read and mark-unread reconciling the chat row (45), a payment delivery calling the revenue wake with its ids and banking nothing (46), and commit-before-200 (a strict-mode write failure leaves the row unapplied, and boot replay applies it).
   - Webhook deliveries never change the poller's tick (47).
   - The `/api/of/v2/*` write routes with a UUID `X-Account-Id` against the fake (send, mass, upload, lists, notes, read and unread), plus the live-window refusal, a Fanvue 404 and 5xx through the G3 tuples answering a handled error, not 500 (34), mark-all-read in P3 batches of 50 (27), a reply leaving unread untouched at all three reset sites (28), and the send response carrying the alias that the later Echo resolves to.
4. **Admission trace.** One pure test feeds a timed mixed load (stated above) into the Phase 01 Admission and asserts that every send is admitted in its window and that typing is shed first.
5. **App.** `app/hooks/useInboxRealtime.test.ts` gets a table case: a UUID account with an Echo frame resolves to the target.

Every new file under `service/tests` and `fanvue/` ends with `_harness.run()` (or is run with `--pytest`), so a bare-script run cannot pass without its assertions.

Prior art:
- `service/tests/test_fansly_ws_pump.py` (pump);
- `test_fansly_mass_writes.py`, `test_fansly_list_routes.py`, `test_fansly_unsupported_writes.py` (routes);
- `test_live_check.py`, `test_unsend_messages.py`, `test_auto_follow.py` (gates);
- `test_event_transcoder_echo.py`, `test_of_live_window.py` (sites);
- `fansly/test_lift_table.py` + `service/tests/test_platform_lift_table.py` (Lift table);
- `fansly/test_ws_translate.py` (frame translation).

## Acceptance
```sh
set -e
cd "$(git rev-parse --show-toplevel)"
venv/bin/python scripts/run_tests_parallel.py service/tests platform_kind_verdicts -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests platform_lift_table -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests fanvue -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests live_check -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests unsend -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests auto_follow -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests event_transcoder -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests of_live_window -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests fansly -j 8
venv/bin/python scripts/run_tests_parallel.py fansly -j 8
(cd app && pnpm exec vitest run hooks/useInboxRealtime.test.ts hooks/useInboxRealtime.reply.test.tsx)
if git grep -n "ai_messaging" -- service fanvue app/lib; then exit 1; fi
for f in $(git ls-files -c -o --exclude-standard -- 'service/tests/test_*fanvue*.py' 'fanvue/test_*.py'); do grep -q "_harness.run()" "$f" || { echo "no _harness.run(): $f"; exit 1; }; done
heads="$(PYTHONPATH=. venv/bin/python -m alembic -c service/db/migrations/alembic.ini heads)" || exit 1
test "$(printf '%s\n' "$heads" | grep -c .)" = 1
venv/bin/python scripts/comment_budget.py --check
nice -n 10 scripts/run-tests.sh
# manual: owner waits for the Manager thread to release the sandbox Creator<->Fan chat, then runs one W read session on a local Relay
# manual: per method and Branch in lift order, owner runs the local Relay with PLATFORM_LIVE_CHECK=<creator uuid>:<method>:fan=<sandbox fan alias> (mass, delete_list: :list=<alias>, Complete read holding only the sandbox Fan, re-read just before the POST), sends once, records a Fan-side screenshot + the persisted Creator-side row + the settled inbox/thread, then the lift commit records "Live check <date>, Relay <sha>"
# manual: after the W read, one commit each lifts UNREAD_TOTAL / WALL_MEDIA / PROMOTION_TYPE citing a W read of that Lack's own route
# manual: live webhook delivery is proven on AE only (registration waits for AE)
```

## Depends on
- **Phase 01 — Connection + read surface.** It provides:
  - `fanvue_client` (the Fanvue grant, refresh, Admission with Admission shares and the priority ContextVar, `FanvueAPIError` and its classification);
  - `fanvue/fanvue_ids.py` and the Alias map;
  - the single Fanvue migration (`fanvue_ids`, `fanvue_webhook_events`);
  - the `FANVUE` registry entry with all Lacks set, the all-Blocked Verdict rows and the Fanvue fake;
  - `service/fanvue_backend.py` and the read Shim;
  - the 07 isolation-middleware fix (site 1);
  - a linked sandbox Creator through the Consent link;
  - `docs/fanvue-read-surface.md`;
  - the chat-media `from_user` filter (creator UUID only);
  - `own_data.TABLES` rows for `fanvue_ids` and `fanvue_webhook_events`;
  - `open_kinds` and `kind_refusal` (this Phase fills Fanvue's set).
- **Not from Phase 01:** non-blocking try-admit is added here, because Phase 01's client exposes only the blocking `request`. The revenue wake is proven at a seam (called with the delivery's ids); the by-id banking handoff is Phase 04's (ADR-0089).
- **For the manual lifts only (owner):** a sandbox Fan following the sandbox Creator, a custom list holding only that Fan, and the Manager thread's release of that chat. Every automated check above runs without them.

## Out of Scope
- **Revenue.** `fanvue_revenue`, banking and the $ Lack lifts (TIP_LEDGER, PURCHASE_LINKAGE, RENEWAL_STATE, LAPSE_DETECTION, RETURN_DETECTION) are Phase 04. This Phase only wakes the revenue tick.
- **App Capabilities.** `CAP_MODE`, grey or hide, refusal text and the native-automation warning in the UI are Phase 03. This Phase only returns the reasons.
- **The native skip for `first_message_reply`** (Fanvue's native first reply against wcfi, autoreply and the Full AI first turn). The brief and the coordinator name only the templated welcome, expiry, resubscribe and purchase. A Fan can get both Fanvue's first reply and ours until it is added.
- **Every Fanvue-specific AI wording, disclosure, provider restriction, creator link, `ai_honest` route, `*fix`-off branch and "end turn on newer outbound" item from ticket 10** (owner reversal 2026-11-30: no Fanvue-specific AI).
- **Explicit mass recipients (temp list), mass buyers, scheduled mass, tagged users, locked text, follow and unfollow.** They stay Lacks per 04. Each lift is its own ADR or W session.
- **The audience-proof ADR that would let `create_post`, `delete_post`, auto_posts, auto_stories and s4s_post lift.** 04 needs an ADR first.
- **Stories write methods.** They are not in the plan's write list and stay Blocked.
- **NEAR_SCHEDULE_MEDIA, HISTORY_UNREAD_GATE and SHARED_REFRESH lifts.** 04 names no lift plan beyond "a W read first".
- **The REFERRALS lift and `referrals_chart`.** Phase 04 owns the referral read.
- **A hold on a single DM whose response was lost.** OnlyFans and Fansly have none outside Cells; Fanvue matches them.
- **Live webhook registration, per-subscription secrets and the Webhook handoff** (verified overlap, reconcile, 5 min tick and the state machine). These wait for AE (owner); the handoff cannot be exercised on real traffic before registration, so building it now is speculative.
- **Cell and fleet UUID routing (07 site 2) and Fanvue Cell admission.** Release 1 refuses Fanvue in Cells.
- **Tagging native messages as `fanvue_native:<type>` rows.** It only served the dropped AI turn-ending item, and native sends already arrive as Echo outbound rows.
- **PRs, merges, deploys and AE steps.** The owner wants this local only.

## Further Notes
ASSUMPTION: "Recorded payloads" are the documented event-catalog examples, rewritten with synthetic UUIDs and signed in the test (rung 5). Overturned when a scrubbed real delivery from AE exists; it then joins the fixtures.
ASSUMPTION: `FANVUE_WEBHOOK_SECRET` takes a comma list so a rotation verifies against both secrets (rung 5; the secret's home in the Events tab and host env is rung 1, from the captured signature doc). Overturned if Fanvue's rotation sends both MACs in one header, which the `v0=<mac>[,<mac>]` parse already covers and makes the list unneeded. With no secret, signed deliveries answer 401 and the probe still answers 200, so the route turns itself on once the secret exists (CLAUDE.md flag rule).
ASSUMPTION: Chat cursors live in `fanvue_poll_cursors.json` in the account dir, not a table, because Phase 01 owns the single migration (rung 4: additive file, no second migration). Overturned if Phase 01's migration adds a cursor column.
ASSUMPTION: An unreadable native-trigger list skips the templated send instead of sending ours (rung 4 over rung 3: OnlyFans's `_of_welcome_on` sends ours on failure, but a sent DM cannot be undone and a skipped one retries next run). Overturned by the owner preferring the OnlyFans behaviour.
ASSUMPTION: When a Fanvue subscriber row has no free-trial marker, `new_free_trial` on skips every subscriber welcome (rung 4, same reason). Overturned when the fake or a W read shows a trial marker, which then makes the skip per Fan.
ASSUMPTION: Typing is try-admit with a 20-point P1 floor for sends, one ping per fan per 10 s, and P1 borrows unused P2 and P3 points (rung 5). Overturned by the mixed-load trace failing, which then tunes the numbers, not the rule.
ASSUMPTION: The Webhook handoff is deferred until live registration on AE, and the poller keeps 10 s / 30 s idle meanwhile (rung 5, YAGNI: nothing real can exercise it locally; six-hats Red/Green). Overturned when AE live registration lands; then the handoff (30 min verified overlap, at least 3 matched messages, silence never counts) is specified against real delivery lag.
ASSUMPTION: Vault folder writes are built with the vault upload (rung 3: Fansly's VaultMixin builds them, and the owner kept "vault"). Overturned if the owner wants upload only.
ASSUMPTION: `cancel_scheduled_mass_message` stays Blocked because no scheduled mass of ours can exist (rung 5). Overturned when schedule_mass_message lifts.
ASSUMPTION: Pinning `events.py`'s string fallback (07 site 5) and lifting UNREAD_TOTAL, WALL_MEDIA and PROMOTION_TYPE belong here (REFERRALS is Phase 04's), because this Phase runs the W session and owns the inbound path (rung 5; the plan assigns them to no Phase). Overturned if another Phase claims them.
ASSUMPTION: The send callers can pass `text` into `send_refusal` for the 5000-character check (rung 5; 04 G6 says the check sits at the callers). Overturned if a caller sends parts without text, which then gets its own length check.
ASSUMPTION: The poller proves commit by looking up last tick's emitted uuids in `messages`, re-emits a missing one once, then leaves it to the sweep (rung 4 over a pump change: no change to the OnlyFans/Fansly pump, and a re-emit is harmless under uuid dedupe). Overturned if the lookup costs too much per tick, which then moves Fanvue onto a commit-acknowledged pump path.
ASSUMPTION: Hooks fire once per uuid by a per-Creator emitted set seeded from `fanvue_ids`, not by changing the transcoder's OnlyFans hook rule (rung 4: OnlyFans behaviour untouched). Overturned if the pump test still sees a second `on_inbound_message`, which then gates the hooks on a new row for every Platform.
ASSUMPTION: A batch uses the oldest cursor among its chats (rung 5: the route takes one `sinceMessageUuid`). Overturned if that re-reads so much that P2 overflows, which then groups chats by cursor age.
ASSUMPTION: `try_admit(priority, points) -> bool` is the shape added to `fanvue_client` (rung 5). Overturned if Phase 01's Admission already exposes a non-blocking reserve, which this Phase then uses.
ASSUMPTION: `send_message` returns an alias minted from the Relay's send time, since Fanvue answers only `messageUuid` (rung 5; ADR-0088's `sentAt_ms*1000+k`). Overturned if the first poll shows a `sentAt` that maps to a different alias, which then makes the poller adopt the send's alias by uuid.
ASSUMPTION: A 409 on a mass send is classified uncertain via a Shim error the tripwire maps, not by changing the tripwire's 4xx rule for every Platform (rung 4). Overturned if another Platform's 409 also means in-progress.
ASSUMPTION: Strict mode writes the Echo row even while a send is in flight, and attribution updates that row afterwards (rung 5). Overturned if attribution cannot update an existing Echo row, which then makes the webhook apply wait for the send to settle.
Message media (ticket 95): only `POST /v1/chats/messages/batch` rows carry `hasMedia` / `mediaUuids` (openapi-v1: `/v1` thread rows have neither). The poller filters each chat to rows above its cursor first, then resolves each such row's `mediaUuids` with the per-message `GET /v1/chats/{u}/messages/{m}/media` (`mediaUuids` deduped, ≤ 20 per call, `variants=main,thumbnail,thumbnail_gallery`), one call per photo message at P2; rows the batch re-reads below their chat's cursor and text-only rows read nothing. A thread page has no media flag, so `get_messages` makes one bounded `GET /v1/chats/{u}/media` walk per page (`_walk`: stops on a null cursor, a repeated cursor, 200 pages, or an item sent before the page's oldest message; null `sentAt` items still join) joined on `messageUuid`. Either way only items owned by the message's sender attach, each once, and only attached items get a `media` alias (`_media_item`, OnlyFans shape). The poller frame carries `media` + `mediaCount`, so `event_transcoder`'s unchanged rule fires `on_inbound_image` for a Fan's photo and not `on_inbound_message`. A failed or malformed media read logs and keeps the message (its `mediaCount` from `mediaUuids`, else 1 for `hasMedia`) with no media ids, so the words hook fires and the tick goes on; a dead grant (`FanvueAuthDead`) still flags the Creator.
ASSUMPTION: `GET /v1/chats/{u}/media` returns variant URLs without a `variants` parameter (rung 3: `chat_media` relies on it; openapi-v1 defines no `variants` on that route, and the media guide's "list endpoints need `variants`" names only `/media` routes). Overturned by a W read showing null URLs, which then sends `variants` there too.
ASSUMPTION: a thread page's items of one message keep the chat-media list's order (rung 6: thread rows carry no `mediaUuids` order). Overturned by a W read showing a display order field.
ASSUMPTION: a thread page deep in history may walk up to 200 media pages to reach its send time (rung 2: one bounded read per page, coordinator 2026-12-03). Overturned if P1 thread reads overflow, which then caps the walk lower or skips media on old pages.
ASSUMPTION: The thread-page media walk stops at the first chat-media page holding an item sent before the page's oldest message; an item with no `sentAt` never stops it and never attaches out of order (rung 5; thread GET is display-only, automations read the per-message resolver). Overturned by a W read showing chat media out of send order, which then walks to the page cap.
ASSUMPTION: The per-message resolver attaches every declared `mediaUuids` item it returns, with no owner check, because the documented resolver item carries no `ownerUuid` and the message itself is already scoped to the Fan's chat (rung 1: docs shape). Overturned if the W read shows the resolver returning another chat's media.
ASSUMPTION: The batch route returns `pricing` on our own priced messages, so the poller's Echo keeps its offer `price` (rung 5; the docs say `/v1` thread list rows carry no `pricing`, and are silent on the batch route). Overturned by the W read of `POST /v1/chats/messages/batch`; if it lacks `pricing`, the Echo price comes from the send's own record instead.
ASSUMPTION: The batch route accepts a `sinceMessageUuid` whose message was since unsent (rung 5; the fake answers 400, which would stall that batch every tick). Overturned by the W read.

## Review
codex · 2026-12-01 (blind call B, draft call D)
- B1 durable unit of work — partial: commit-before-advance, positive-commit `applied_at` and hook-once accepted (Poll commit rule, Webhook apply path); a reply to DMs received during downtime rejected as a new rule, because pre-connect history matches OnlyFans and `full_ai_catchup` already sweeps missed messages.
- B2 paging contract — accept: one shared `sinceMessageUuid` per batch, per-chat thread GET for `hasMore`/errors/mass messages, same-millisecond aliases, sweep for mass unsends (Paging contract).
- B3 outbound identity and unread — partial: the send response now returns the alias the Echo resolves to (write table) and all reply-side unread resets are gated (G7); Full AI's explicit mark-read after a burst rejected as a change, because it is OnlyFans parity under the owner reversal (rung 2).
- B4 gate at each entry point — partial: per-target checks at composer, both schedule enqueues, executor at fire, direct unsend and `_capable` accepted (Per-target caller checks); publishing app send capabilities rejected, because the app has no send capability, mass lights already exist and capability UI is Phase 03.
- B5 retries and audience proof — partial: mass on the ledger path, op id as Idempotency-Key and 409 uncertain accepted; singleton-list proof accepted as a Complete read re-read just before the POST, sandbox only; a lost-response hold for single DMs rejected as OnlyFans/Fansly parity (Out of Scope).
- B6 native overlap and replay normalization — partial: direction by event type, wake-only money and receiver checks accepted; "end the turn on a newer native or manual reply" rejected: owner reversal 2026-11-30, no Fanvue-specific AI (rung 2, already Out of Scope).
- B7 test seam — partial: pump test now asserts one `on_inbound_message` per uuid across poll overlap and webhook; a full browser-driven Relay seam rejected for this Phase's automated checks (rung 5), and covered by the manual lift record of the settled inbox and thread.
- B8 budget arithmetic (37 + continuations > 40) — accept: continuations and sweeps defer once P2 and unused P3 are spent, and the trace test uses the worst case.
- B9 falsifiers — accept: ungranted entry points with zero effects and zero local claims, and a one-Fan grant never reaching a second Fan, are Verdict-harness cases.
- D1 cursor before commit — accept (Poll commit rule; same as B1).
- D2 transcoder gives no commit guarantee, Echo deferral, SSE bypass — accept: strict transcode, Echo written in flight, `events.broadcast` for fan-out (Webhook apply path).
- D3 third unread reset in `attribution._advance_chat_preview` — accept: G7 gates it (Platform fields, story 28).
- D4 live-check audience proof — accept: Complete single-Fan list re-read before the POST, Fan-side plus persisted-row record, G2 per-target only.
- D5 mass branches — accept: `unsend` in the allowed set, plain broadcast in the lift order, `SENDS_EXCLUDED_LISTS` keeps excluded lists on the gated path.
- D6 scheduler and direct-write bypass — accept (same as B4).
- D7 poll contract drops recovery reads — accept: 60 s unread read, rotating sweep, per-chat retries; `markAsRead=false` scoped to per-chat reads (story 10).
- D8 webhook contract — accept: `mass_sent` writes no frame, unknown vs unhandled `creator.*` types split, secret from the Events tab in `FANVUE_WEBHOOK_SECRET` (rung 1, captured doc).
- D9 handoff passes on silence — accept: ≥3 matched messages required, state machine tested locally with a fake clock.
- D10 Phase 01 hold, absent AI Lack, missing R rows — accept: moved kinds join `open_kinds`, moot `ai_messaging` assumption dropped, 04's R rows added.
- D11 dependencies — accept: sandbox Fan, single-Fan list and Manager release listed for manual lifts; try-admit owned here; revenue wake proven at a seam.
- D12 scope — partial: REFERRALS moved to Phase 04 and each Lack lift cites its own route's W read; vault-folder writes rejected as scope creep, because map decision 2 keeps "vault" and Fansly's VaultMixin builds folders (rung 3, flagged ASSUMPTION).
- D13 write grades — accept: mark-read RW only without a Fan-side seen receipt, else Live-check; posts `platform_blocked` (ADR-0069).
- D14 shell checks — accept: `if git grep …; then exit 1; fi`, alembic heads captured with an exit check.
- D15 bare-script tests — accept: new test files end with `_harness.run()` and Acceptance greps for it.
- D16 write log misses regressions — accept: zero local claims/enqueues on refusal, zero `get_user` reads for G4, two-attempt idempotency case for story 21.
- D17 stories without a seam — accept: stories 13, 15, 27, 34, 40, 45–47 mapped to named seam cases; lift record adds the settled UI and persisted row.

Six-hats (plan review, 2026-12-01):
- White/Black: story 11 and the pump test said "no price on frames", which breaks Phase 04's PURCHASE_LINKAGE proof (`purchase_followup` needs `price_cents > 0`). **accept**: story 11 and test 2 narrowed to inbound frames; our Echo keeps the offer `price` with `is_paid` False and no `transactions` row.
- White: REFERRALS is already Phase 04's here (story 48, Out of Scope). **accept**: no change in this spec; Phase 04's stale request deleted.
- White/Black: `fanvue_ids` prune/export/Cell move unowned. **partial**: not added here; export moved into Phase 01 with the migration (its `test_own_data` goes red otherwise), prune rejected (no Creator-table prune exists), Cell move out with Cell admission. Depends on lists the export rows.
- Black: chat-media `from_user` owned twice. **accept**: removed here (story 14, Owns, the interface line and test 3); Phase 01 owns it.
- Red/Green: webhook receiver and 5-min handoff unshippable; defer receiver, handoff and `fanvue_webhook_events`. **partial**: receiver and table kept (owner rung 2: build it, test on recorded payloads); handoff deferred to Out of Scope (rung 5 YAGNI: it cannot be exercised before AE registration). Story 47 now pins "webhooks never change the tick". Codex D9's accepted handoff test is superseded by this.
- Green: vault-folder writes optional. **reject**: kept (rung 3, Fansly's VaultMixin builds them; existing ASSUMPTION).
- Black: every lift waits on the Manager releasing the sandbox chat; until then AI kinds read `gated:platform_lacks:send_message`. **accept as fact, no change**: story 31 already orders it; listed under Needs the human in plan-review.
- Blue 1: one reconcile commit (story 11 inbound, `fanvue_ids`, `from_user`). **accept**: done above, with the `fanvue_ids` export placed in Phase 01.
