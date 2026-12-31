# LoyalFans wire recipes (captured, not inferred)

Real fans are off limits (coordinator, 2026-12-25): "Your creator has real fans. Every send stays sandbox creator ↔ sandbox fan only. Never message, react to or mark-read a real fan's chat, and keep real fans' names out of anything you commit or link."

LoyalFans' own recipes doc, laid out like `fansly/capture/RECIPES.md` and `mym/RECIPES.md`. Every row comes off a live request or frame unless it says *inferred* or *bundle* (read in the site's JS, not seen on the wire). Action numbers are the Platform recipe's owner action order (`docs/platform-recipe.md`).

Status keys: ✅ proven, ⛔ ruled out, 🟡 waiting on a paid step, ⬜ not captured. Runs: **s13** login (2026-12-25), **s14** this sitting (2026-12-25, 02:46–03:15 UTC), **s20** refresh (2026-12-25). Raw answers stay in `fansly/capture/out/loyalfans-relay-14/` (ignored, never committed); shapes with made-up values are in `loyalfans/fixtures/`. Never a token, id, name or signed link in this file.

Everything in s14 ran between one creator and one fan account of our own, over plain Python through a datacenter proxy. One sitting, one account of each kind, a creator with three chats: a rule that depends on settings, account size or time may differ elsewhere.

## Transport

- Base `https://www.loyalfans.com/api/`. Every call needs `Authorization: Bearer` **and** `Referer: https://www.loyalfans.com/`. No Referer → 404 `Requested URL not found!`; no Bearer → 403. Neither means a dead session.
- Dead token: 401 `invalid_token`. Past its `exp`: 401 `token_expired`, for reads and sends alike; nothing sent is stored (s16). It still refreshes: two fan logins, 29 and 33 minutes past `exp`, each gave a new 24 h token for the same person (s16). How much later that still works is not measured.
- Token is a JWT, 24 h. `POST v1/auth/refresh-token {}` gives a new one; the old one stays good. `iat` never moves. The site's page refreshes on 401 `token_expired`; if that is refused, or on nearly any other 401, it wipes its own login cookie (*bundle*, read by the Manager lane, not run). So a refused refresh is tried by API on a fan Browserbase token only, never in a signed-in Chrome.
- Identity `GET v1/auth/user/me` → `response.user.{uid,slug,user_type}`. The same answer carries `response.adt` (storage upload keys) and `response.balance`: drop both at the transport.

## Capture rows

| # | Action | Status | Run | Answer |
|---|---|---|---|---|
| 1 | tier + payment method | 🟡 | s14 | Prices read; one of them written. Global price per message: `GET v2/settings/message-prices`, rules `…/message-pricing/rules`, per-fan list `…/message-pricing/individual/list`. What one fan pays: `POST v2/messages/message-pricing {uid}`. One fan's price: `POST v2/settings/message-pricing/individual` (used once, on our own fan, set to free; body under Left on the live accounts). Tiers and cards need a paid step. |
| 2 | follow | ✅ | s14 | Fan: `GET v2/friendship/follow/{uid}` (a **GET that writes**), free, sets `is_follow` and `is_friend`. `POST v1/friends/unfollow {uid}` leaves `is_friend` true; `POST v1/friends/remove {uid}` clears both. State: `GET v2/friendship/status/{uid}`. The creator's inbox answered both true and false for the same chat within seconds: don't trust its `friendship_status`. |
| 3 | DMs, typing, read both ways | ✅ | s14 | See Send, Reads and Socket below. |
| 4 | free media | ✅ | s14 | Both ways, as the page does it: file to storage with the `adt` keys, `POST v2/upload/image/preview {filename}` → `thumbs{sm,original}`, then the normal send with `media:[{media_type:'image',index,isLcm:false,file:{value,type:'UPL'},image_cover,asset}]`. Our Relay sends no media in this Phase. |
| 5 | list create / add / members / rename / delete | ✅ | s14 | All `POST v2/user-lists/…`: `create {name}`, `users/add {user_list_id,user_uids[]}`, `users {id,page,limit}`, `update {id,name}`, `users/remove {user_list_id,user_uid}`, `delete {id}`; all lists `POST v2/user-lists {}`. Test list deleted. |
| 6 | block + unblock | ⛔ | s14 | Ruled out: the owner keeps blocking closed, and no ticket here needs it. Refused in the Shim. |
| 7 | username search | ✅ | s14 | `POST v2/followers {limit,dir,subscription_status:'',sort:'name',page,search}` finds a follower by slug, display name or first letters. Inbox `search_term` finds a chat by slug or name **only while the fan follows or is a friend**; otherwise 0 rows though the chat exists. Message text is not searched. The public search did not return a fan. |

## Reads: what each one marks

Each measured alone on a fresh unread DM (s14). "Row" is the creator's own unread flag in the inbox, "counter" the unread total, "receipt" the seen time on the fan's own messages in the **fan's thread answer**; the fan's inbox row alone is not proof (it missed one, see below).

How the "none" rows are proved (s14 + s17, saved answers): a seen time is written once and never moves, not by a later mark-read or mark-unread either. All 13 fan messages on record carry the second of a mark-read or mark-unread call. Each call marked "none" ran at least once while such a message was still without one, so it wrote none: inbox 25×, counter 22×, unread list 2×, `get-message` 2×, gallery 2×, thread 4×. Then the direct look (2026-12-25, own two accounts, no mark call): a creator thread read, and the fan's thread answer after 0, 1, 5 and 15 minutes: no seen time.

Other reads in the site's code (*bundle*): only the thread and the gallery take a `mid` (older than); nothing takes an "after" id or a preview flag; the site itself sends only `mid` and `timezone`. The newest page asked for with the highest possible `mid` (24 × `f`) brings the same rows, writes the fan no seen time either (same four looks) and marks the creator's row just the same, so it gains nothing. `get-message` marks nothing but needs a `uid` we already know.

| Call | Row | Counter | Fan's receipt | Background use |
|---|---|---|---|---|
| `POST v2/messages` (inbox) | same | same | none | ✅ yes |
| `GET v1/messages/unread/counter` | same | same | none | ✅ yes |
| `GET v1/messages/unread` (one row per chat, newest message only) | same | same | none | ✅ yes |
| `GET v2/messages/get-message/{fan}/{uid}` | same | same | none | ✅ yes |
| `GET v1/messages/with/{fan}` (thread), newest or older page | **read, `seen_at` set** | same | none, also in the fan's own thread 15 minutes later | ✅ yes, at the cost of the creator's unread mark: the site then calls the chat read, so its flag no longer says whether a chatter saw it |
| `GET v2/messages/gallery/{fan}` | **read, `seen_at` set** | same | none | ⛔ no |
| `GET v1/messages/mark-conversation/read/{fan}` | read | −1 | **shown** | ⛔ fan-facing |
| `GET v1/messages/mark-conversation/unread/{fan}` | unread, `seen_at` cleared | +1 if it was marked read, same after a bare thread read | **shown**: every fan message still without a "seen" gets one, dated this call, in the fan's thread answer; older ones keep theirs. The fan's inbox row says none | ⛔ fan-facing |
| the same mark-read GET with both sockets open | read | −1 | **shown** | ⛔ fan-facing |
| socket `private-message-seen {to_user_id}` alone | read | −1 | **shown** | ⛔ never emitted |
| opening the socket | same | same | none | see Socket |

**One order only:** these rows are the creator reading the fan's message. The fan reading the creator's was not split call by call: no Relay call does it.

**No put-back.** Marking a chat unread again after our thread read tells the fan "seen" (measured twice, s14 and s17, own two accounts). s14 looked only at the fan's inbox row, which stays empty; the time sits on each message in the fan's thread answer. Not checked: whether the site draws it for the fan; treated as visible.

s17, one read and one put-back, UTC: the fan wrote m1; the creator marked it read (m1 seen 05:28:55); the fan wrote m2 and m3; creator thread read 05:29:37 → m2, m3 without a "seen"; put-back 05:29:49 → m2, m3 seen 05:29:49, m1 unchanged.

**The counter counts chats, not messages:** a fan whose chat is already unread writes again and it stays (measured, s17). It can't tell how many messages came.

**A moved chat always gets a thread read, back to the last stored message.** The poller keeps five things per Creator: `floor` (everything sent before it is settled), `next` (what `floor` becomes when the next complete inbox walk ends: 5 minutes before the newest message its predecessor saw, because a chat can jump a page while a walk runs), `handed` (messages on their way to the pump, with their time; written to the file just before they go out), `owed` (chats that need a thread read, and from when) and `first` (the newest message at the first poll: in `handed`, but never handed on). Moved = the inbox `last_message` is not from an older second than `floor` and its `uid` is not in `handed` → the chat is owed from `floor`. It stays owed until a walk that reached back has handed on every row not in `handed` and all of them are saved (a message the database keeps refusing is tried again as history, 1 to 15 min apart, for as long as it takes); a walk that broke off, a send check or a chatter opening the chat settles nothing. An inbox walk the pace cuts short is kept in memory and goes on where it stopped; page one is still looked at every 10 s meanwhile, but `floor` and `next` move only when that walk ends, and `next` comes from its own first page. An error other than "busy", or a repeated `page_token`, drops it and the next one starts at page one. After 8 tries in a row that answer 404 or do not show the inbox message the chat is let go: no more reads until it moves (or the Relay restarts), but it stays in `owed`, so it is then read from the old time. A pump restarted inside the running Relay takes these five things from memory, not from the file, together with the messages not seen in the database yet. The walk has reached back when it meets a row from an **older second** than where the debt starts, or the end of the thread. Seconds, not `uid`s: a later message of the same second can have a lower `uid` and sit on the next page, and a stored message can be deleted. A send check reads back to an older second than the inbox row's last message, looked up just before the send. Inbox and unread list show only the newest message, so neither can say that just one came. `get-message` is for one message whose `uid` is already known (a milliseconds lookup), never proof that nothing else arrived. It also still answers for a message deleted for both: it never brings back a deleted row.

## Send

`POST v2/messages/send-message {request_id, lcm:false, message, media:[], to_uid}`; `to_uid` is the thread's `partner.uid`.

- Answer is only `{success, httpCode}`: **no message id**.
- `request_id` comes back on every read of the message, on the socket, **and on the fan's side**: use a random uuid with no meaning.
- The same `request_id` sent twice makes **two messages**. Never retry.
- **200 does not mean delivered.** A creator's text to a fan with no chat and no follow answered 200 and never appeared on either side.
- **Confirming:** a thread read back past the second of the inbox row's last message, looked up just before the send (same reach-back rule; no message in the row = the whole thread), which also covers a fan who answered first or a text the creator sent from the site. Sent texts showed up on the first read, 1–2 s after the send; look at 1, 3 and 8 s after the answer (*our choice*, no slow case was seen).
- Confirmed = exactly **one** distinct own `uid` with our `request_id` in the bound chat. None, more than one, or a read that did not reach back → uncertain, a person decides. Nothing confirms it later by itself.
- Match by `request_id`, never by text: the stored text is HTML (`&` → `&amp;`, tags padded with spaces, links turned into `<a … class="inner-link">`). Newlines, emoji and accents survive.
- No captcha on 29 sends from the creator and 9 from the fan in half an hour, one more later.
- Fans pay this creator per message. Check `POST v2/messages/message-pricing` reads 0 before any test text from the fan side.

## Thread and inbox paging

- Thread: newest first by `created_at.timestamp`, 20 a page; next page is `?mid=<uid>`. Every full page carried `mid_token` = its lowest `uid`; every shorter page (1 to 15 rows) had none.
- `mid` returns rows with a **lower `uid`** than the anchor. Any `uid` works, a **deleted** one too. An **unknown** one returns the newest page again, a malformed one 502.
- **Inside one second `uid` order is not time order** (one of two same-second pairs was reversed). So sort by milliseconds, then `uid`. Whether a page edge cuts such a pair by `uid` or by time was not caught live, so a walk overlaps: anchor on the lowest `uid` of the page's rows that are newer than its oldest second, and drop rows already met **in this walk**. If the whole page is one second, use `mid_token`. Paging back from a message keeps only rows whose (milliseconds, `uid`) is below that message's: a lower `uid` alone can be a same-second row already shown.
- The walk ends, checked in this order: `mid_token` missing (also when the overlap leaves only rows already met in this walk, as in a thread of exactly 20), or 404 after at least one page. A page **with** `mid_token` that brings no `uid` new to this walk, or a 404 on the first page of a chat we have rows for → incomplete, say so and try again; never an empty chat.
- Past the end is **404 `{success:false}`, the same body as "no chat with this fan"**.
- Inbox: `{limit, page_token, search_term, user_list_id, user_uid}`. Pages go from newest chats to older ones, but **rows inside a page come oldest first** (seen on three chats). A short or empty page is not the end; only a null or missing `page_token` is. A poll may stop early after a page whose rows are all from an older second than `floor`; else it goes to the end. `user_uid` reads one chat. `{unread:true}` did not filter.

**Pace:** 375 calls in 31 minutes, at most 31 in one minute and 10 thread reads in one minute, about 0.6 s each: no 429. The limit itself is **unknown**; we chose 30. Without clicks the poller makes at most 30 a minute, except when a single long thread walk runs over; clicks are never delayed and count too. One inbox walk every 10 s (two pages or more once the inbox has two), and a moved chat costs its thread pages, mostly one call. A thread read starts only with 9 calls left, so beside the inbox walks about 10 a minute, the pace we measured. Inbox pages after the first keep to the same 9 and wait while a chat waits for its thread read; a waiting walk still gets one page a minute, with a thread read between two such tries. When clicks fill the minute, one look at page one, one page of an open walk and one thread read a minute still go. No answer, 408, 429 or 5xx: 20 s pause, doubling to 5 minutes.

## Ids: one decision per kind

| Kind | Wire | Decision |
|---|---|---|
| fan | `uid`: a string, 43 to 51 characters on the accounts seen, case-sensitive, letters, digits, `-`, `_`; same in inbox, thread, send body and socket on every read | Not an integer → ADR-0088 Alias map, kind `fan`. No length rule: refuse only an empty one, one over 128 or one with other characters |
| message | `uid`: 24 hex; first 8 are the send second (0 s off on all 37 checked); same on both sides and on every read | Alias map, kind `message`, ADR-0088's `sentAt_ms × 1000 + k` |
| creator | the same kind of `uid`; the only id in `auth/user/me` | Account id is a string column: bare `uid`, as ADR-0087. Case matters: no lower-casing, no file name that differs only by case |
| list | its own id | not used in this Phase |

- 2026-12-25: built in `loyalfans_ids.py` on the existing Alias map (`fanvue/fanvue_ids.py`, ADR-0088), no second map.
- **Message alias:** milliseconds are real in the thread, `get-message` and the unread list (same value for the same `uid`), missing in the inbox row. An inbox row whose last message has no alias takes its milliseconds from the unread list or `get-message`, never from the seconds. Rows are sorted by (milliseconds, `uid`) before minting; `k` is the next free one, 0 to 999, and a 1000th is refused. A late row with the same millisecond gets a higher `k`: harmless, both show the same time. "How far have we read" is a stored `uid`, never the highest alias.
- **The bare creator `uid` is a new account-id shape.** The Agency check (`service/server.py:637`) finds account ids in a path only as digits or `UUID_SHAPE`, so it would not see this one. Ticket 22 teaches it the shape before the platform is registered.
- **Integers:** a user number exists (inside `mid`, `sent_by`, follower `id`, socket `user_id`), but not in the inbox row, and no message carries a numeric `id`. Range and stability not checked, not used.
- **Slug change:** not run (it edits a public profile). No call we use takes a slug, so a rename changes a label only (*inferred*). A send checks the stored `uid`, never the slug.
- Reads carry `mid` = conversation id (`<int>_<int>`). On the **socket** `mid` is the message `uid`.

## Trap list

| Trap | Action | Status | Run | Answer |
|---|---|---|---|---|
| **Unread source** | 3 | ✅ | s14, s17 | Inbox `read` and `last_message.seen_at`. The counter can disagree with the rows after a thread read. The creator opening a thread marks the row, not the counter, and tells the fan nothing; the mark-read GET, the mark-**unread** GET and the socket's seen event each do. |
| **Purchase visibility** | 8–12 | ✅ | paid test 2026-12-27 | Tip: fan message with empty text, `has_tips`, `tips_value` = creator net, `tips_gross_value` = what the fan paid. Unlock: our `is_lcm` message goes `is_locked: false` and its `created_at` moves to the unlock; the `uid` stays, and its first 8 hex are the second it was sent. Not seen live: whether an old unlocked message moves up in the inbox and in the thread pages (our one unlock was already the newest message; another costs $1). Tests cover both: no message lost, doubled or out of order. Paid text: no mark on the message. |
| **Receipts** | 8–12 | ✅ | paid test 2026-12-27 | Creator `POST v2/funds/transactions-history/list` `{page, limit, date_from, date_to, timezone}`: `id`, `type`, `charge`, `fee`, `payout`, `member.uid`, `created_at` (UTC). Newest first, both dates inclusive, `limit: 100` works. The id is not the message `uid`; no currency or status, and for chat sales no item. The v1 list puts the gross in `fee`: never use it. A paid text gets its receipt when the creator answers (seen once). A top-up has none. Types seen: `subscription`, `message`, `offline_tip`, `lcm`, `clip_store` (store video), `bundle` (picture set), `audio_store` (store audio), `post_photo`, `post_video`, `post_audio` (photo, video and audio post unlock). A tip on a post (`POST v1/funds/offline-tip` with the post's `uid`) is `offline_tip` too, but with the post in `attached_to`; a chat tip has none. Store and post receipts carry the item in `attached_to`, with signed media links; once the item is taken down only its `title` is left, id, time and money stay. |
| **Id width** | 3 | ✅ | s14 | Ids we use are strings, so no digits get lost; integers exist and are ignored. See Ids. |
| **Time units** | 3 | ✅ | s14 | `*.date` is UTC to the second. `created_at.timestamp` is a **string of milliseconds**. Inbox `sent_at` has no `timestamp`, the unread list's has. |
| **Money units** | 1 | ✅ | s14, paid test | Decimal dollars (0.5 = $0.50), site keeps 20%. USD by the site's terms: "All Fan Payments and Creator Earnings are transacted in US dollars." Refunds and holds not seen. |
| **`updated_at`** | 3 | ✅ | s14 | Set whenever a message is read. Not an "edited" sign: compare the text. |
| **Delete for me** | 3 | ✅ | s14 | Gone for the sender only. Delete for both: gone from both threads, but `get-message` still answers 200 with it. |
| **GETs that write** | 2, 3 | ✅ | s14 | follow, mark read, mark unread, and the thread and gallery reads. The method alone never tells. |

## Socket

`wss://interact.loyalfans.com/socket.io/?token=…&EIO=4&transport=websocket`, `Origin: https://www.loyalfans.com`, first frame `40{"clientId": uuid}`, ping every 25 s. The token is the Bearer itself, in the address: never log it.

- Opening it **shows the creator online to the fan** (`friend-connected`). The owner said yes to that on 2026-12-27: the Relay holds one per active Creator, listen only, and it only wakes the poller (`loyalfans/loyalfans_socket.py`, ticket 27). REST calls did not: `online_activity_at` stood still through 16 minutes of them. Measured again from the fan's side at the poller's pace (240 inbox, counter and unread-list calls in 15 minutes, all 200): offline before, during and after, `online_activity_at` unmoved.
- Events for us: `private-message` (came **twice** each time here; any count must work. It echoes our own sends with `request_id`), `private-message-seen`, `private-edit-message`, `private-delete-message`, `private-message-reaction` (receiver only), `private-live-typing`.
- `notifications` is public noise about strangers, plus a `balance` type with the account's money: never log.

## Image hosts

| Host | What | Link |
|---|---|---|
| `public-cdn2.loyalfans.com` | avatars | plain, open |
| `lcm-cdn2.loyalfans.com` | chat images | signed, good for 6 h, opens for anyone who has it (no login, no Referer); unsigned → 403 |

The path was the same on every read, the signature new. Cache by **account + host + path**, as `_img_cache_key` in `service/img_api.py` already does: never one account's picture for another. Six hours is the link's own `Expires`; an expired link was not tried. No CORS header. `cdn2.loyalfans.com` holds profile covers (`cover_photo.url`, signed with `Expires`) and the answer of an upload route we don't use; `/img` refuses it, and no cover link was ever opened (ticket 24, 2026-12-26, measured: our creator has no cover, `cover_photo` is `null` in search and the live `auth/user/me` gave none, so there was nothing of ours to open). The app shows its plain cover.

## No-go list (Relay map 04.9)

| No-go | Verdict |
|---|---|
| token or refresh refused from the Relay's proxy | Not hit (s13, s20) |
| reading new messages always marks chats read | Not hit for the fan: no read tells them "seen" (s14, s17). For the creator the thread read takes the unread mark off the chat on the site, and nothing can put it back unseen; accepted by the lead, the owner may overturn it |
| captcha on sends | Not hit: 29 creator sends, 9 fan sends (s14) |
| no stable fan or creator id | Not hit: `uid`, mapped (s14). That it survives a rename is *inferred* |
| linking logs the creator out | Not hit within minutes (s13). A relink left the app's chat working (ticket 24) |
| captcha and codes do not fit the login window | Not hit: no captcha or code in six logins, the relink through the app included (s13, ticket 24); the driver keeps both prompts |
| no refresh of an expired token and no working refresh ahead of expiry | Not hit: refresh ahead works (s20). Expired token: refresh works too, about half an hour past `exp` (s16). A login may still end after 14 days (*inferred*, check 2027-01-08) |

## Writes made in s14

Each ran from a script outside the capture gate, one named call at a time, target `uid` compared in code with our two accounts first.

| Write | Read back | Undone |
|---|---|---|
| fan follows creator | friendship status | yes, both flags false |
| 29 creator and 10 fan texts, two black pictures, free | both threads; one text never arrived | no: harmless, needed by 17, 18 and 24. Deleting works |
| edit, delete for one, delete for both, reaction | both threads | on our own test messages |
| mark read, mark unread | inbox, counter, fan's side | chat left read |
| test list: create, add, rename, remove, delete | all lists | yes |
| our fan's message price → free | global price, rules and per-fan list: only our fan's row differs; the fan's side reads 0 | **no, open until 24** |

## Left on the live accounts

- Our own fan's message price. Set with `POST v2/settings/message-pricing/individual {uid, message_pricing: 1, message_text_price: 0, message_image_price: 0, message_video_price: 0, message_audio_price: 0, message_gif_price: 0}`. Undo when ticket 24 ends: same route, `{uid, message_pricing: 0}` (*bundle*: the page's own delete button, not run). Then read back: our row is gone, the fan's price is the global one again, nothing else moved.
- About 40 "relay probe" messages and two black pictures in our own chat, one unattached black upload.
