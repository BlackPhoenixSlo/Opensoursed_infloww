---
layout: page.njk
title: "API request for Subs"
description: "What a chatting CRM and an AI chatter need from the Subs creator API, in priority order: fetch, webhooks, sending, mass PPV, analytics."
permalink: /api-request/
noindex: true
eleventyExcludeFromCollections: true
---

We run a team inbox and AI chatter for agencies on OnlyFans, Fansly, Fanvue and Privacy. This is the list of what we need from the Subs API to do the same on Subs, ordered by how much it matters. Fanvue's public API (`api.fanvue.com/docs`) is the closest existing model; where we ask for something it lacks, we say why.

Priorities: **P0** = without it we can't run AI chatting. **P1** = needed for a full CRM. **P2** = nice to have. **No** = please don't expose to agency tokens at all.

## Top 10, if you build nothing else

1. Agency OAuth: creator consents once, agency token works server-to-server, no 2FA or IP lock per call.
2. Webhooks for every new fan message, purchase, tip and subscription change, signed, with retries.
3. Chat list + full message history with cursors, **without marking chats as read**.
4. Send message: text + vault media + price (PPV) + free preview, with an idempotency key.
5. Every message shows PPV price and whether the fan bought it.
6. Fan profile: subscription status, auto-renew on/off, period end, total spent split by type.
7. Vault: list media with folders and thumbnails, upload.
8. Mass message to an explicit list of fan ids (or a list snapshotted at send time), with price and exclusions.
9. Earnings ledger: one row per sale, linked to the message or post it unlocked.
10. Typing indicator and mark read / unread.

## 1. Access and auth (P0)

- **OAuth2 with creator consent**, an agency-level app, refresh tokens that live for months. One agency token (or one per creator) used from our servers.
- **No per-call 2FA, device fingerprint, IP binding or bot challenge** on API hosts. Today we pay for residential proxies only to keep web sessions alive; an API removes that.
- **Scopes**, so a creator can grant chat + fans + vault + earnings-read without payouts (see "Don't expose").
- **Sandbox**: one test creator + one test fan account, and a way to make test purchases.
- **Rate limits documented per creator**, high enough for live chat (we burst on busy creators with thousands of fans). 429 with `Retry-After`, never a silent block.
- **Revoke + webhook** when a creator removes our access, so we stop cleanly.

## 2. Conventions (P0, cheap to do now, expensive later)

- **IDs are strings.** Numeric ids above 2^53 lose digits in JavaScript; we've been bitten by this.
- **One time format**: ISO 8601 UTC everywhere. Not a mix of seconds and milliseconds.
- **One money format**: integer cents + currency code, and on every sale the gross, the fee and the creator's net.
- **Cursor pagination** on every list, stable under new inserts.
- **`Idempotency-Key`** on every write. A retried send must never double-send to a fan.
- **API version header**, and a changelog.

## 3. Webhooks (P0)

Delivery rules:

- Signed (HMAC of timestamp + body), with a unique event id we can dedupe on.
- At-least-once, retried with backoff for at least 24 h.
- **Full object in the payload** (the whole message, the whole sale), not just an id we must fetch.
- A **replay endpoint**: "all events for this creator since cursor X", so we can catch up after downtime.

Events, most important first:

- **P0** `message.received` (fan → creator): message id, fan id, chat id, text, media, created_at
- **P0** `message.sent` (creator → fan, from **any** app, incl. the creator's phone): same, plus which API client sent it (null if sent in the Subs app)
- **P0** `message.purchased` (PPV unlocked): message id, fan id, gross / net cents
- **P0** `tip.received`: fan id, amount, context (chat message, post, profile)
- **P0** `subscription.created` / `renewed` / `expired`: fan id, price, period end
- **P0** `subscription.auto_renew_changed` (fan turned rebill off or on): fan id, new state, period end
- **P1** `subscription.resubscribed` (expired fan came back): fan id, price, days away
- **P1** `message.read_by_fan`: message id, read_at
- **P1** `message.deleted` / unsent: message id, who deleted
- **P1** `chat.read_changed` (creator read/unread it in another app): chat id, state
- **P1** `mass_message.sent`: mass id, recipient count
- **P1** `refund.created` / `chargeback.created`: the original sale id, amount
- **P2** `follow.created` (free follower): fan id
- **P2** `post.purchased` / post tip / like / comment: post id, fan id, amount
- **P2** `fan.typing`, `fan.online`: fan id

## 4. Fetching chats and messages (P0)

**List chats**

- Sorted by last message, cursor paged.
- Filters: unread, by list, by "has unbought PPV", search by fan name or username.
- Each row: fan id, username, display name, avatar URL, last message preview + time + who sent it, unread count, creator's nickname and note for this fan, subscription status, total spent.
- Total unread count for the creator, in one call.

**Messages in a chat**

- Cursor both ways (`before` / `after` a message id), **all the way back to the first message**. The AI reads the whole history.
- **Fetching must never mark the chat read.** Marking read is its own call. Lesson from another platform: a plain read flipped every chat to read and chatters lost track of who was waiting.
- Each message:
  - id, sender (fan or creator), text (raw, plus formatted if you have it), created_at
  - media: id, type, thumbnail URL, full URL, duration, and which items are the free preview
  - `price`, `is_purchased`, `purchased_at`
  - tip amount, if a tip
  - `read_by_fan` + read_at
  - `mass_message_id` if it came from a mass send
  - deleted / unsent flag
- **Get one message by id.**
- **Media already sent to this fan**, with bought or not. The AI must never sell a fan something they already own.

## 5. Sending (P0)

- **Send a message**: text, vault media ids, price (0 = free), which media are free preview, optional locked teaser text. Returns the message id.
- **`external_ref` on a send, echoed back** in the webhook, the message object and the earnings row. We put our chatter id there: that's how an agency pays chatters by the sales they made. We haven't seen a platform do this; it would be a reason for agencies to pick Subs.
- **Typing indicator** (we show the fan "typing…" while the AI writes).
- **Mark read / unread** on a chat.
- **Unsend**: delete a sent message, and pull back an unbought PPV.
- **Scheduled send** on your side (P1). If missing, we schedule ourselves.

## 6. Mass messages and PPV (P0 send, P1 stats)

**Send**

- Audience: all active subscribers, followers, expired fans, one or more lists, or **an explicit array of fan ids**.
- **Exclude** lists or fan ids (for example: already bought, or messaged today).
- Lesson from another platform: when a list is resolved at delivery time instead of at send, fans added in between get the message. Snapshot the audience when we call send, or take an explicit id list.
- Same content options as a single send: text, media, price, preview. Optional schedule time.

**Manage**: list sent and scheduled masses, cancel a scheduled one, unsend a sent one.

**Stats per mass message** (P1): sent count, read count, purchase count, gross / net revenue, and the lists of fans who read it and who bought it. Agencies judge their mass-message writers by these.

## 7. Fans (P0 profile, P1 the rest)

- **Fan profile** (P0): id, username, display name, avatar, first subscribed at, current status (active / expired / follower), current period end, **auto-renew on or off**, price they pay, renewal count, last purchase at, **total spent split into subs / messages / tips / posts**.
- **Subscriber list** (P1): active, expired, followers; filters by spend, by last active, by joined date.
- **Top spenders** for a date range (P1).
- **Creator note and nickname per fan**, read and write (P1). Chatters live in these.
- **Lists / collections**: create, rename, delete, add / remove members in bulk (P1).
- Last seen / online now (P2).
- Block / restrict (P2).

## 8. Vault (P0 read, P1 write)

- List media: id, type, thumbnail, duration, created_at, folder(s), cursor paged.
- Folders: list, create, rename, add / remove media.
- Upload: large files, resumable or presigned multipart.
- Media URLs we can fetch server-side, valid long enough to load (hours, not seconds).
- Per media (P2): times sent, times bought, revenue, which fans own it.

## 9. Earnings and analytics (P1)

- **Transaction ledger**, one row per sale: id, type (new sub, renewal, chat PPV, post PPV, tip, other), gross, fee, net, currency, fan id, **the message id / post id / mass id it came from**, created_at, status (pending / cleared). Full history back to the account's start.
- **Refunds and chargebacks as their own negative rows** pointing at the original sale. Never rewrite the original.
- Daily totals by type, for charts.
- Subscriber chart: new, renewed, expired per day.
- Tracking / referral links: clicks, subs, revenue per link, and which fans came from which link.

## 10. Less important (P2)

- Posts and stories: create, schedule, delete, per-post stats.
- Promotions and free-trial links.
- Welcome message and other automations the creator set up in Subs (read is enough: so our AI doesn't double up).
- Profile edit (bio, avatar, price).
- Notification feed.

## Don't expose to agency tokens

We don't need these, and creators trust a CRM more when the API can't do them:

- Payouts and withdrawals, payout methods, bank details.
- KYC documents, tax forms, legal identity.
- Password, email, 2FA, active sessions, account deletion.
- Live streaming keys.

## Example shapes

A message, as we'd like it in both fetch and webhook:

```json
{
  "id": "msg_8f2c",
  "chat_id": "fan_19ab",
  "from": "creator",
  "text": "hey you 💕",
  "created_at": "2026-12-11T09:14:03Z",
  "media": [
    {"id": "med_44", "type": "photo", "thumb_url": "https://…", "url": "https://…", "preview": true},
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

A webhook envelope:

```json
{
  "event_id": "evt_01J…",
  "type": "message.purchased",
  "creator_id": "cr_77",
  "created_at": "2026-12-11T09:20:41Z",
  "data": {
    "message": {"id": "msg_8f2c", "...": "the full message, as above"},
    "sale": {"id": "tx_9d1", "gross_cents": 1500, "fee_cents": 300, "net_cents": 1200, "currency": "USD"}
  }
}
```

Headers: `X-Subs-Signature: t=<unix>,v1=<hmac-sha256(secret, t + "." + body)>`.

Questions or a draft spec to review: send it over and we'll test against a sandbox account the same day.
