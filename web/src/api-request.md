---
layout: page.njk
title: "API request for Subs"
description: "What a chatting CRM and an AI chatter need from the Subs creator API, in priority order: events, fetch, sending, mass PPV, analytics."
permalink: /api-request/
noindex: true
eleventyExcludeFromCollections: true
---

We build a team inbox and AI chatter for agencies: live on OnlyFans and Fansly, Fanvue and Privacy in build. This page is what we need from the Subs API to do the same on Subs, most important first. Fanvue's public API (`api.fanvue.com/docs`) is the closest existing model.

> **For coding agents:** the same page as plain Markdown is at [/api-request.md](/api-request.md). Feed that file to your agent; every endpoint and event below is one line in it.

**Priorities**

- **P0**: go-live. Without it we can't chat on Subs at all.
- **P1**: full CRM. We can start without it, but agencies need it.
- **P2**: nice to have.
- **No**: please don't expose to agency tokens.

**On this page**

1. [Go-live set](#go-live-set)
2. [Access and auth](#access-and-auth)
3. [Conventions](#conventions)
4. [Events and webhooks](#events-and-webhooks)
5. [Reading chats and messages](#reading-chats-and-messages)
6. [Sending](#sending)
7. [Mass messages and PPV](#mass-messages-and-ppv)
8. [Fans](#fans)
9. [Vault](#vault)
10. [Earnings and analytics](#earnings-and-analytics)
11. [Less important](#less-important)
12. [Don't expose to agency tokens](#don-t-expose-to-agency-tokens)
13. [Questions for you](#questions-for-you)
14. [Example shapes](#example-shapes)
15. Full list: [reads](#full-list-reads) · [events](#full-list-events) · [writes](#full-list-writes)

## Go-live set

The P0 set. Build these and we can go live on Subs:

1. Agency OAuth: creator consents once, our servers call the API, no per-call 2FA.
2. One ordered events feed per creator, with webhooks pushing the same events.
3. Chat list + full message history with cursors, **without marking chats as read**.
4. Send message: text + vault media + price (PPV) + free preview, with an idempotency key and clear error codes.
5. Every message shows its PPV price and whether the fan bought it.
6. Fan profile: subscription status, auto-renew on/off, period end, total spent split by type.
7. Vault: list media with folders and thumbnails.

Everything else (mass messages, unsend, upload, analytics) is P1.

## Access and auth

**P0.**

- **OAuth2 with creator consent**, an agency-level app, refresh tokens that live for months.
- **Refresh that survives several workers**: non-rotating refresh tokens, or rotation with a grace window where the old token still works for a minute. Single-use rotation breaks when two of our processes refresh at once.
- **Server-to-server from fixed IPs**: no per-call 2FA, device fingerprint or bot challenge on API hosts. Allowlist our IPs if you like.
- **Scopes**, so a creator can grant chat + fans + vault + earnings-read without payouts.
- **Sandbox**: one test creator + one test fan account, and a way to make test purchases.
- **Rate limits documented per creator**, high enough for live chat on creators with thousands of fans. 429 with `Retry-After`, never a silent block.
- **Revoke event** when a creator removes our access, so we stop cleanly.

## Conventions

**P0.** Cheap to do now, expensive to change later.

- **IDs are strings.** Numeric ids above 2^53 lose digits in JavaScript.
- **One time format**: ISO 8601 UTC everywhere.
- **One money format**: integer cents + currency code. On every sale: `gross` = the creator's price (no fan-side tax or fee), `fee`, and `net` = what the creator keeps.
- **Cursor pagination** on every list, stable under new inserts.
- **`Idempotency-Key`** on every write. A retried send must never double-send to a fan.
- **Stable error codes**, not just text: `fan_cannot_be_messaged` (expired, blocked, deleted), `content_rejected` (with reason), `price_out_of_range`, `rate_limited`.
- **Limits endpoint**: min / max PPV price, max text length, max media per message, max mass audience.
- **API version header**, and a changelog.

## Events and webhooks

**P0.** The events feed is the source of truth; webhooks are the fast path.

- `GET /events?after={cursor}`: every event for one creator, in order, with a per-creator sequence number. We catch up from here after any downtime.
- Webhooks push the same events: signed (HMAC of timestamp + body), unique event id, at-least-once, retried with backoff for at least 24 h.
- **Full object in the payload** (the whole message, the whole sale), not just an id we must fetch.
- Delivery target: a new fan message reaches us in under 2 s (p95). Chat speed is the product.

The events that matter most:

- **P0** `message.received`, `message.sent` (from **any** app, incl. the creator's phone), `message.purchased`
- **P0** `tip.received`, `transaction.created`
- **P0** `subscription.created`, `renewed`, `expired`, `auto_renew_changed`
- **P0** `access.granted`, `access.revoked`
- **P1** read state, deletes, edits, refunds, chargebacks, mass sends, fan status, lists, vault

Every event with its payload: [full list of events](#full-list-events).

## Reading chats and messages

**P0.**

**List chats**

- Sorted by last message, cursor paged.
- Filters: unread, unanswered, by list, has unbought PPV, search by fan name or username.
- Each row: chat id, fan, last message, unread count, `can_message`, creator's nickname and note for the fan, subscription status, total spent.
- Total unread count for the creator, in one call.

**Say exactly what "unread" means.** Does `unread_count` count fan messages since the creator's last read? Does sending a reply mark the chat read? Does the fan reading anything change it? This was the most expensive trap on another platform: most of our later fixes there were about read / unread meaning.

**Messages in a chat**

- Cursor both ways (`before` / `after` a message id), **all the way back to the first message**. The AI reads the whole history.
- **Fetching must never mark the chat read.** Marking read is its own call. On another platform a plain fetch flipped chats to read and chatters lost track of who was waiting.
- Each message carries: sender, `source` (`app` / `api` / `mass` / `automation`), text, media with preview flags, `price`, `is_purchased`, tip, `read_by_fan_at`, `mass_message_id`, `external_ref`, deleted flag. Full field list: [messages](#messages).
- **Media already sent to this fan**, bought or not. The AI must never sell a fan something they already own.

`source = automation` matters: if the creator has a welcome message in Subs, our AI must see it was automatic and not repeat it.

## Sending

**P0 send, P1 the rest.**

- **Send a message** (P0): text, vault media ids, price (0 = free), which media are free preview, optional locked teaser text. Returns the message, or a stable error code.
- **`external_ref` on a send** (P0): an opaque string, max 64 characters, never shown to the fan, echoed back in events, the message object and the sale row. We put our chatter id there, so an agency can pay chatters by the sales they made. We don't know of a platform that offers this.
- **Mark read / unread** on a chat (P0).
- **Unsend** (P1): delete a sent message, and pull back an unbought PPV.
- **Scheduled send** on your side (P1). If missing, we schedule ourselves.
- **Typing indicator** while a reply is being prepared (P2).

## Mass messages and PPV

**P1.**

- Audience: all active subscribers, followers, expired fans, one or more lists, or **an explicit array of fan ids** (please support tens of thousands per call, and state the max).
- **Exclude** lists or fan ids (for example: already bought, or messaged today).
- **Snapshot the audience when we call send.** On another platform a list was resolved at delivery time, so fans added in between got the message too.
- Same content options as a single send, plus an optional schedule time.
- Manage: list sent and scheduled masses, cancel a scheduled one, unsend a sent one.
- **Stats per mass**: sent, read, bought, gross / net revenue, and who read it and who bought it. Agencies judge their mass-message writers by these.

## Fans

**P0 profile, P1 the rest.**

- **Fan profile** (P0): status, current period end, **auto-renew on or off**, price and offer type (full, trial, discount, promo), renewal count, **total spent split into subs / messages / tips / posts**, `can_message`.
- Subscriber list with filters, top spenders, per-fan transactions (P1).
- **Creator note and nickname per fan**, read and write (P1). Chatters live in these.
- **Lists**: create, rename, delete, add / remove members in bulk (P1).
- Online now, block / restrict (P2).

## Vault

**P0 read, P1 write.**

- List media with type, thumbnail, duration, folders, processing state.
- Full media on demand: a short-lived signed URL per item.
- Folders: list, create, rename, add / remove media.
- Upload: large files, resumable or presigned multipart, with a processing state.

## Earnings and analytics

**P1.**

- **Transaction ledger**, one row per sale, linked to **the message / post / mass it came from** and to our `external_ref`. Full history back to the account's start.
- **Refunds and chargebacks as their own negative rows** pointing at the original sale. Never rewrite the original.
- Charts: earnings by type, subscribers (new, renewed, expired), retention, messages.
- Tracking links: clicks, subs, revenue per link, and which fans came from which link.

## Less important

**P2.**

- Posts and stories: create, schedule, delete, per-post stats.
- Promotions, free-trial links, bundles.
- Profile edit (bio, avatar, price).
- Notification feed.

## Don't expose to agency tokens

We don't need these, and creators trust a CRM more when the API can't do them:

- Payouts and withdrawals, balances, payout methods, bank details, invoices.
- KYC documents, tax forms, legal name.
- Fan email, fan legal name, fan payment details, fan IP.
- Password, email, 2FA, active sessions, logout, account deletion.
- Live streaming and stream keys.

## Questions for you

- What are your rules on automated and AI-written messages, and do they need a disclosure to the fan? We'd rather build it right than learn it from a ban.
- Rate limits per creator and per agency?
- Is there a sandbox we can get keys for now?

Send a draft spec when you have one; we'll test it against a sandbox account within days.

## Example shapes

A message, as we'd like it in both reads and events:

```json
{
  "id": "msg_8f2c",
  "chat_id": "chat_51e0",
  "fan_id": "fan_19ab",
  "from": "creator",
  "source": "api",
  "reply_to_id": null,
  "text": "hey you 💕",
  "created_at": "2026-12-11T09:14:03Z",
  "media": [
    {"id": "med_44", "type": "photo", "thumb_url": "https://…", "preview": true},
    {"id": "med_45", "type": "video", "duration_s": 42, "thumb_url": "https://…", "preview": false}
  ],
  "price_cents": 1500,
  "currency": "USD",
  "is_purchased": true,
  "purchased_at": "2026-12-11T09:20:41Z",
  "read_by_fan_at": "2026-12-11T09:15:10Z",
  "mass_message_id": null,
  "external_ref": "chatter_7"
}
```

An event (same body in the feed and the webhook):

```json
{
  "event_id": "evt_01J…",
  "seq": 48213,
  "type": "message.purchased",
  "schema_version": 1,
  "creator_id": "cr_77",
  "created_at": "2026-12-11T09:20:41Z",
  "sent_at": "2026-12-11T09:20:42Z",
  "attempt": 1,
  "data": {
    "message": {"id": "msg_8f2c", "...": "the full message, as above"},
    "sale": {"id": "tx_9d1", "gross_cents": 1500, "fee_cents": 300, "net_cents": 1200, "currency": "USD", "external_ref": "chatter_7"}
  }
}
```

Webhook header: `X-Subs-Signature: t=<unix>,v1=<hmac-sha256(secret, t + "." + body)>`.

## Full list: reads

Every list takes `limit` + `cursor` and returns `next_cursor`. Lists we sync also take `updated_since`. No read ever changes read state. Names are suggestions; shape is yours.

### Account

- P0 `GET /creators` (agency token): every creator who granted our app: id, username, avatar, scopes, granted_at
- P0 `GET /me`: creator id, username, display name, avatar, bio, timezone, currency, sub price, joined_at, status (active / restricted / suspended)
- P0 `GET /me/access`: scopes granted, granted_at, token expiry, which other API clients are connected
- P1 `GET /me/stats`: active subscribers, expired, followers, auto-renew on / off, unread chats, vault media count
- P1 `GET /me/plans`: sub price, free or paid, bundles, running promotion

### Limits

- P0 `GET /limits`: PPV min / max, tip min / max, text length, media per message, previews per message, mass audience max, explicit id array max, upload size and types, how far ahead we can schedule
- P0 rate-limit headers on every response: limit, remaining, reset, per creator
- P1 `GET /content-rules`: restricted words and link rules + version, so we check a message before sending it

### Chats

- P0 `GET /chats` (sort=recent|unread_first|spend; filter=unread|unanswered|has_unbought_ppv|active|expired|follower|online|muted|pinned; list_id; q; updated_since): chat id, fan (id, username, display name, avatar, nickname), last message (id, from, preview, has_media, price, created_at), unread_count, creator's last read message id, fan's last read message id, last fan message at, last creator message at, muted, pinned, hidden, `can_message` + reason, subscription (status, period end, auto-renew), total spent, list ids, updated_at
- P0 `GET /chats/{chat_id}`: the same row
- P0 `GET /chats?fan_ids=` (≤100): the same rows in one call
- P0 `GET /chats/unread-count`: unread chats and unread messages for the creator
- P1 `GET /chats/counts`: count per filter (unread, unanswered, online, expired, has unbought PPV) for inbox tabs
- P2 `GET /chats/hidden`: chats the creator hid

### Messages

- P0 `GET /chats/{chat_id}/messages` (`before`, `after`, `around` a message id; limit ≤100; back to the first message): the message object below
- P0 message object: id, chat_id, fan_id, from (fan / creator), `source` (app / api / mass / automation), api_client_id, `external_ref`, text, formatted text, created_at, updated_at, edited_at, deleted_at + deleted_by, reply_to_id, media[], price, currency, is_purchased, purchased_at, sale_id, locked teaser text, tip (amount, sale_id), read_by_fan_at, mass_message_id, pinned, reactions
- P0 message media item: id, vault_media_id, type (photo / video / audio / gif), thumb_url, duration, width, height, is_preview, status (processing / ready / rejected)
- P0 `GET /messages/{id}`: one message
- P0 `GET /messages?ids=` (≤100): batch
- P0 `GET /messages` (`after` cursor, direction=in|out, from, to): all of a creator's messages across chats in time order, for first backfill and as a poll fallback
- P1 `GET /messages/scheduled` (chat_id, from, to): scheduled single sends: id, chat, content, price, send_at, status, `external_ref`
- P1 `GET /messages/scheduled/{id}`: one scheduled send
- P1 `GET /chats/{chat_id}/messages/search?q=`: matching messages with ids, to jump into history
- P1 `GET /chats/{chat_id}/pinned`: pinned messages
- P2 `GET /messages/search?q=`: search across all chats
- P2 `GET /messages/{id}/reactions`: who reacted, with what
- P2 `GET /message-templates`: saved replies the creator keeps in Subs: id, text, media, price

### Media in chats

- P0 `GET /chats/{chat_id}/media` (type, from=creator|fan, purchased=true|false): media id, vault_media_id, message_id, type, thumb, sent_at, price, is_purchased, purchased_at, is_preview
- P0 `GET /fans/{fan_id}/owned-media` (`vault_media_ids=` to check a set): every vault media this fan was sent or owns, and how (bought / free / sent unbought / via post), so we never sell it twice
- P0 `GET /media/{id}/url` (variant=thumb|preview|full): short-lived signed URL + expires_at
- P1 `GET /media/{id}`: type, size, duration, status, variants

### Mass messages

- P1 `GET /mass-messages` (status=scheduled|sending|sent|canceled|failed; from; to): id, text, media, price, audience (lists, explicit id count, exclusions), audience_snapshot_at, recipient_count, send_at, sent_at, status, `external_ref`, api_client_id
- P1 `GET /mass-messages/{id}`: the same + sent, delivered, read, purchased, unsent counts, gross / fee / net
- P1 `GET /mass-messages/{id}/recipients` (state=delivered|read|purchased|skipped|failed): fan id, the message id in that chat, delivered_at, read_at, purchased_at, skip reason
- P1 `GET /mass-messages/{id}/buyers`: fan id, sale id, gross / net, purchased_at
- P1 `GET /mass-messages/{id}/viewers`: fan id, read_at
- P1 `GET /mass-messages/chart` (from, to, group=day): sends, recipients, purchases, revenue
- P1 `POST /mass-messages/audience-preview` (lists, fan ids, exclusions; read-only): how many fans would get it, before we send
- P2 `GET /mass-messages/drafts`: saved-for-later masses

### Fans

- P0 `GET /fans/{fan_id}`: id, username, display name, avatar, nickname, note, status (active / expired / follower / deleted / banned), first_subscribed_at, subscription (plan, price, period start + end, auto-renew, renewal count, offer type: trial / discount / promo / bundle / full, offer id, tracking_link_id, expired_at), spend (total, subs, messages, tips, posts), last_purchase_at, last_message_at, last_seen_at, online, `can_message` + reason, blocked, restricted, list ids
- P0 `GET /fans?ids=` (≤100): batch profiles
- P1 `GET /fans` (status; auto_renew; spend min / max; joined, expired, last-active ranges; period_end_before; list_id; online; sort=spend|joined|expires|last_active; q): the same row
- P1 `GET /fans/counts`: active, expired, followers, auto-renew on / off, online now
- P1 `GET /fans/online`: ids online now
- P1 `GET /fans/latest` (kind=new|renewed|returned; from; to): recent subscribers
- P1 `GET /fans/top-spenders` (from, to, type): fan id, gross, net, sale count, split by type; say whether refunds are taken out
- P1 `GET /fans/{fan_id}/transactions` (type): everything this fan paid, as ledger rows
- P1 `GET /fans/{fan_id}/subscription-history`: one row per period: start, end, price, offer, renewed or lapsed, source link
- P2 `GET /fans/{fan_id}/activity`: likes, comments, post unlocks, story views
- P2 `GET /fans/search?q=`: by username or display name
- P2 `GET /fans/blocked`, `GET /fans/restricted`: ids + since when
- P2 `GET /fans/{fan_id}/offer`: personal discount or free time the creator gave this fan

### Lists

- P1 `GET /lists` (kind=custom|system): id, name, kind, fan_count, pinned, order, created_at, updated_at
- P1 `GET /lists/{id}`: one list
- P1 `GET /lists/{id}/fans` (`ids_only=true` for big lists): fan id, added_at
- P1 `GET /fans/{fan_id}/lists`: lists this fan is in
- P1 system lists as read-only lists: active, expired, followers, auto-renew off, top spenders, recent, never bought, muted, blocked
- P2 `GET /labels`: tags the creator put on chats or fans, if separate from lists

### Vault

- P0 `GET /vault/media` (type, folder_id, q, created range, sort, updated_since): id, type, thumb_url, duration, width, height, size, created_at, folder ids, status (processing / ready / rejected + reason), caption / tags, origin (upload / post / message)
- P0 `GET /vault/media/{id}`, `GET /vault/media?ids=`: one or a batch
- P0 `GET /vault/media/{id}/url`: short-lived signed full-size URL
- P0 `GET /vault/folders`: id, name, media_count, cover thumb, updated_at
- P0 `GET /vault/folders/{id}`, `GET /vault/folders/{id}/media`: one folder and its media
- P1 `GET /vault/uploads/{id}`: state, parts done, media id when ready, rejection reason
- P1 `GET /vault/counts`: totals by type and folder
- P2 `GET /vault/media/{id}/stats`: times sent, times bought, revenue, last sent at
- P2 `GET /vault/media/{id}/owners`: fans who own it
- P2 `GET /vault/media/{id}/usage`: the messages, masses and posts that used it
- P2 `GET /vault/media/{id}/releases`: whether co-performer consent is on file, so we don't send blocked media

### Earnings and ledger

- P1 `GET /transactions` (from, to, type, status, fan_id, message_id, mass_message_id, post_id, external_ref, tracking_link_id, updated_since): id, type (new sub / renewal / chat PPV / mass PPV / post PPV / tip / referral / other), gross, fee, net, currency, fan_id, message_id / post_id / mass_message_id, `external_ref`, api_client_id, tracking_link_id, created_at, status (pending / cleared / reversed), clears_at
- P1 `GET /transactions/{id}`: one row
- P1 `GET /refunds`, `GET /chargebacks` (from, to): id, original sale id, amounts, reason, state, fan_id, created_at; each also shows in the ledger as its own negative row
- P1 `GET /earnings/summary` (from, to): gross / fee / net in total and by type; say whether reversals are in or out
- P2 `GET /chargebacks/ratio`: chargeback rate for a range
- P2 `GET /transactions/export` (from, to): CSV for accountants

### Analytics and charts

- P1 `GET /earnings/chart` (from, to, group=hour|day|week|month, type, tz): gross / net per bucket by type
- P1 `GET /subscribers/chart` (from, to, group): new, renewed, returned, expired, net change, active total per bucket
- P1 `GET /retention` (periods): share of each monthly cohort still subscribed after 1..n months
- P1 `GET /analytics/messages` (from, to, group, by=external_ref|source): messages sent and received, PPVs sent, PPVs bought, revenue
- P2 `GET /analytics/auto-renew` (from, to): turned on, turned off, current split
- P2 `GET /analytics/spending` (from, to): spend per fan for the range
- P2 `GET /analytics/profile-visits` (from, to): visits and visitors, by source
- P2 `GET /analytics/top-content` (from, to): top posts and media by revenue

### Tracking links and referrals

- P1 `GET /tracking-links`: id, name, url, created_at, active, clicks, subs, gross / net revenue
- P1 `GET /tracking-links/{id}`: one link
- P1 `GET /tracking-links/{id}/stats` (from, to, group): clicks, subs, revenue per bucket
- P1 `GET /tracking-links/{id}/fans`: fan id, subscribed_at, spend since
- P2 `GET /tracking-links/chart` (from, to): all links together
- P2 `GET /referrals`, `GET /referrals/chart`: creators referred and what they earned

### Automations

- P1 `GET /automations`: welcome, renewal, expiry and auto-reply messages set up in Subs: id, trigger, content, price, enabled, so our AI doesn't double up
- P2 `GET /automations/{id}/runs`: which fans got it and when

### Settings (read)

- P1 `GET /settings/messaging`: who may message the creator, paid-message rules, tip minimum, read receipts on / off, online status shown or hidden
- P2 `GET /settings/subscription`: price, free or paid, bundles
- P2 `GET /settings/privacy`: blocked countries, watermark on / off
- P2 `GET /settings/notifications`: what the creator has switched on

### Posts, stories, promotions, trials, bundles

- P1 `GET /schedule` (from, to, tz): everything scheduled in one calendar: posts, masses, single sends
- P2 `GET /posts` (status=published|scheduled|draft|archived; pinned; from; to): id, text, media, price, created_at, publish_at, expires_at, likes, comments, tips, purchases, revenue
- P2 `GET /posts/{id}`, `GET /posts/{id}/stats`: one post and its numbers
- P2 `GET /posts/{id}/buyers`, `/tips`, `/likes`, `/comments`: fan id, amount or text, created_at
- P2 `GET /posts/chart`, `GET /posts/top` (from, to): post performance over time
- P2 `GET /stories`, `GET /stories/{id}/viewers`, `GET /stories/highlights`: stories, who watched, highlights
- P2 `GET /promotions` (state=active|finished): id, type, discount, length, claim limit, claims, starts, ends
- P2 `GET /promotions/{id}/claims`: fan id, claimed_at
- P2 `GET /free-trials`: id, name, url, days, claim limit, claims, expires
- P2 `GET /free-trials/{id}/claims`: fan id, claimed_at, converted to paid or not
- P2 `GET /bundles`: months, discount, price

### Notifications

- P2 `GET /notifications` (type, fan_id, unread): id, type, fan id, text, linked object id, created_at, read
- P2 `GET /notifications/count`: unread per type

## Full list: events

### How subscribing works

- P0 `GET /events` (`after` cursor, types, limit): the ordered feed per creator, with a gap-free `seq`; kept at least 7 days, ideally 30
- P0 `GET /events/{id}`: one event
- P0 `GET /event-types`: the catalog, with a schema version per type
- P0 `POST /webhooks` (url, types[], creators = all or ids): returns id + signing secret, shown once
- P0 `GET /webhooks`, `GET /webhooks/{id}`, `PATCH /webhooks/{id}` (url, types, paused), `DELETE /webhooks/{id}`
- P0 `PUT /webhooks/{id}/creators/{creator_id}` (types[]) and `DELETE` of the same: subscribe / unsubscribe one creator by type
- P0 `POST /webhooks/{id}/test` (type): a sample event marked `test: true`
- P0 envelope: event_id, seq, type, schema version, creator_id, created_at (when it happened), sent_at, attempt, test flag, data = the full object
- P0 delivery: at-least-once, any 2xx within 5 s = delivered, backoff retries for 24 h, then still in the feed
- P1 filters: wildcards (`message.*`), and "skip echoes of sends made by this API client"
- P1 `GET /webhooks/{id}/deliveries` (status=ok|failed; from; to): event id, attempts, response code, latency, next retry at
- P1 `POST /webhooks/{id}/deliveries/{delivery_id}/redeliver`: resend one event
- P1 `POST /webhooks/{id}/redeliver` (`after` cursor): resend everything since a point
- P1 `POST /webhooks/{id}/secret/rotate`: old and new secret both valid for 24 h
- P1 a failing endpoint is never dropped silently: `webhook.disabled` + an email first

### Messages

- P0 `message.received` (fan → creator): the full message
- P0 `message.sent` (creator → fan, from any app): the full message, with source, api_client_id, external_ref, mass_message_id
- P0 `message.purchased`: the full message + sale (id, gross, fee, net), fan id, external_ref
- P1 `message.updated` (edited, price changed, media finished processing): the full message + changed fields
- P1 `message.deleted`: message id, chat id, deleted_by (creator / fan / platform), was_purchased
- P1 `message.read_by_fan`: chat id, last read message id, read_at
- P1 `message.send_failed` (rejected after we got a 2xx): message id, idempotency key, reason code
- P1 `scheduled_message.created` / `updated` / `canceled` / `sent` / `failed`: scheduled id, chat id, send_at, message id once sent, reason
- P2 `message.reaction_added` / `reaction_removed`: message id, fan id, reaction
- P2 `message.pinned` / `unpinned`: message id, chat id

### Chat state

- P1 `chat.created` (first contact): the full chat row
- P1 `chat.read_changed` (creator read / unread it in any app): chat id, state, unread_count, last read message id, source
- P1 `chat.can_message_changed`: chat id, can_message, reason (expired / blocked / fan deleted)
- P2 `chat.muted` / `unmuted`, `chat.pinned` / `unpinned`, `chat.hidden` / `unhidden`: chat id

### Money

- P0 `tip.received`: sale (id, gross, fee, net), fan id, context (chat message / post / profile) + its id
- P0 `transaction.created` (every ledger row, any type): the full transaction, same shape as `GET /transactions`
- P1 `transaction.cleared` (pending → cleared): transaction id, cleared_at
- P1 `refund.created`: refund id, original sale id, amounts, reason, fan id
- P1 `chargeback.created`: chargeback id, original sale id, amounts, fan id
- P2 `chargeback.resolved`: chargeback id, won or lost
- P2 `referral.earned`: referred creator id, amount

### Subscriptions

- P0 `subscription.created`: fan id, plan, price, period start + end, auto-renew, offer type + id, tracking_link_id, sale id
- P0 `subscription.renewed`: fan id, price, new period end, renewal count, sale id
- P0 `subscription.expired`: fan id, expired_at, reason (canceled / payment failed / removed / refunded)
- P0 `subscription.auto_renew_changed`: fan id, new state, period end
- P1 `subscription.resubscribed` (expired fan came back): fan id, price, days away, offer type
- P1 `subscription.renewal_failed` (payment failed, still retrying): fan id, next retry at, grace period end
- P1 `subscription.trial_started` / `trial_converted` / `trial_ended`: fan id, trial link id, days, price after
- P1 `subscription.offer_applied` (discount, promo or bundle claimed): fan id, offer type + id, price, months
- P2 `follow.created` / `follow.removed` (free follower): fan id

### Fans

- P1 `fan.status_changed`: fan id, new status (deleted / banned / restored / blocked the creator)
- P1 `fan.profile_updated` (username, display name or avatar changed; the id stays): the fan's public fields
- P1 `fan.blocked` / `unblocked` / `restricted` / `unrestricted` (by the creator, from any app): fan id, source
- P1 `fan.note_changed` / `fan.nickname_changed` (from any app): fan id, new value, source
- P1 `list.created` / `renamed` / `deleted`: list id, name
- P1 `list.fans_added` / `list.fans_removed`: list id, fan ids (batched), source

### Mass messages

- P1 `mass_message.scheduled`: the full mass object
- P1 `mass_message.updated` (a scheduled one was edited): the full mass object
- P1 `mass_message.sent`: one event per mass, not one per fan: mass id, recipient_count, skipped count, audience_snapshot_at
- P1 `mass_message.canceled` / `unsent`: mass id, how many messages were pulled back
- P1 `mass_message.failed`: mass id, reason code
- P1 purchases of a mass arrive as `message.purchased` carrying `mass_message_id`

### Content

- P1 `vault.media_ready` (upload processed): the full media object
- P1 `vault.media_rejected`: media id, reason code
- P1 `vault.media_added` (creator uploaded in the Subs app) / `vault.media_deleted`: media object or id
- P1 `vault.folder_created` / `renamed` / `deleted` / `media_changed`: folder id, name, media ids added / removed
- P2 `post.published` / `scheduled` / `updated` / `deleted` / `expired`: the full post
- P2 `post.purchased`: post id, fan id, sale
- P2 `post.liked` / `post.commented`: post id, fan id, comment text
- P2 `story.published` / `story.expired`: story id
- P2 `promotion.created` / `ended` / `claimed`, `free_trial.created` / `expired` / `claimed`: id, fan id on a claim
- P2 `automation.changed` (creator edited a welcome or auto message): the automation

### Presence

Best-effort, opt-in, not in the replay feed.

- P2 `fan.online` / `fan.offline`: fan id, at
- P2 `fan.typing`: chat id, fan id, expires in n seconds

### Account and access

- P0 `access.granted` (creator connected our app): creator id, scopes
- P0 `access.revoked`: creator id, revoked_at, by whom
- P1 `access.scopes_changed`: creator id, scopes
- P1 `creator.status_changed` (suspended, messaging restricted, deactivated): creator id, status, reason, so we stop sending at once
- P1 `creator.profile_updated` (username, sub price, plans): the changed fields
- P1 `webhook.disabled`: webhook id, reason, failing since
- P2 `settings.changed`, `limits.changed`: what changed, so we re-read it

## Full list: writes

- P0 `POST /chats/{chat_id}/messages` (text, vault media ids, price, preview ids, teaser, reply_to_id, `external_ref`, `Idempotency-Key`): returns the full message
- P0 `POST /chats/{chat_id}/read`, `DELETE /chats/{chat_id}/read`: mark read / unread
- P0 OAuth: authorize, token, refresh, revoke
- P1 `POST /chats/read-all`; `PATCH /chats/{chat_id}` (mute, pin, hide)
- P1 `DELETE /messages/{id}`: unsend, incl. pulling back an unbought PPV
- P1 `POST /messages/scheduled`, `PATCH /messages/scheduled/{id}`, `DELETE /messages/scheduled/{id}`
- P1 `POST /mass-messages`, `PATCH /mass-messages/{id}` (scheduled only), `DELETE /mass-messages/{id}` (cancel or unsend)
- P1 `PUT /fans/{fan_id}/note`, `PUT /fans/{fan_id}/nickname`
- P1 `POST /lists`, `PATCH /lists/{id}`, `DELETE /lists/{id}`, `POST /lists/{id}/fans` (bulk), `DELETE /lists/{id}/fans` (bulk)
- P1 `POST /vault/uploads` (multipart / presigned); folders: `POST`, `PATCH`, `DELETE /vault/folders/{id}`, `POST` / `DELETE /vault/folders/{id}/media`
- P2 `POST /chats/{chat_id}/typing`; `POST /messages/{id}/pin`; `POST /messages/{id}/reactions`
- P2 `POST` / `DELETE /fans/{fan_id}/block`, `/restrict`; `PUT /fans/{fan_id}/offer`
- P2 `POST /tracking-links`, `DELETE /tracking-links/{id}`; `DELETE /vault/media/{id}`
- P2 posts, stories, promotions, free trials, bundles: create, edit, delete, schedule; `POST /posts/{id}/comments`; `PATCH /me`, `PATCH /settings/notifications`

Not needed at all: see [Don't expose to agency tokens](#don-t-expose-to-agency-tokens).
