# 28: A sale kind is booked only after an approved receipt proves it

Spec: docs/spec/loyalfans/phase-02-relay.md
Covers: user stories 18
Seams: Banking tests on scrubbed receipts
Status: merged to main (#3423, #3436); the kinds below wait for a first real receipt

- Kinds booked: `subscription`, `message`, `offline_tip`, `lcm`, and since the wallet buys `clip_store` (store video), `bundle` (picture set), `audio_store` (store audio), `post_photo`, `post_video` and `post_audio` (unlocked photo, video and audio post), all six as `ppv_post`. A tip on a post is also `offline_tip`; only its receipt has `attached_to`, so with an item it books as `tip_post`, without as `tip`. Charge, fee, payout, buyer, id and time must be there and charge - fee = payout to the cent, or the row books nothing and is counted.
- [ ] Not proved: the kinds under "Waiting for a first real receipt".

## Waiting for a first real receipt

A kind is booked only after one real receipt of it was read. Until then it books nothing. We do not know how the site lists any of these; none was ever seen. We never cause a refund or a dispute to find out.

| Kind | Real event it waits for | What the app shows until then |
|---|---|---|
| Refund | the site gives a fan's money back for a booked sale | The sale stays in the earnings. If its receipt changes, gets a field we never saw (`status`, `refunded`, ...), is listed again under the same id, or is gone: "1 counted sale changed or gone on the site, earnings may be too high by up to $X". If the refund is a new receipt with a new type, a minus amount or a field we never saw: "1 more receipt not counted: <type> <amount>" |
| Dispute | a fan's bank takes a payment back | same as a refund |
| Hold | the site lists a sale it has not released yet | with any field we never saw, or a flag that is not `False`: "1 more receipt not counted: message $X", booked by itself once that field is gone. A sale already booked: the "changed" line |
| Gift card | a fan pays with, or sends, a gift card | "1 more receipt not counted: gift_card $5.00" (the type name here is a guess) |
| Live show | a fan pays for a ticket or tips in a live show | "not counted" with the site's type and amount. If the site calls it `offline_tip`, it books as a tip |
| Call | a fan pays for a voice or video call | "not counted" with the site's type and amount |
| Tip on a store item | a fan tips on a store video, picture set or audio | If it is an `offline_tip` with `attached_to`, it books as "Tip on post": the money is right, the word may be wrong. Any other type is "not counted" |
| Paid text the creator never answers | a fan pays to write and the creator lets it run out | The `message` receipt books when it appears. If the money goes back, the same signs as a refund |
| Any other type | the first receipt with that type | "not counted" with its type and amount. A type that is not plain a-z and `_` is shown as "other" |

Check on that first receipt before booking it (read only, and write no names down):

1. Its `type`, and every field name. Booked receipts carry only `anonymous, attached_to, charge, created_at, custom_name, fee, id, is_affiliate, is_referral, is_referred, member, nice_time, payout, payout_base, rate, type, version`. A new field may be the one that marks a hold or a refund.
2. `charge`, `fee` and `payout`: the sign, and charge - fee = payout to the cent.
3. `id`: new, or the id of the sale it belongs to. For a refund or dispute, also find the first sale: is it still listed, and did its amounts, `created_at` or `status` change?
4. `member`: the buyer, or the creator.
5. `created_at`: the time of the sale, or of the refund.
6. A day later: same id and same amounts. For a hold: what changed when it was released.
7. The site's own earnings total moves by the same `payout`.

Then scrub it into `loyalfans/fixtures/`, add the kind with a test, and only then add it to `KINDS`.

What "not proved" means on a receipt whose type we know:

- Every field must be on the list in check 1, and the four flags (`anonymous`, `is_affiliate`, `is_referral`, `is_referred`) must be `False`, as on all eleven real receipts. Any other field that is not empty, or a flag with another value, books nothing: the receipt shows as "not counted", a booked one as "changed". The log names the field (`field_<name>`).
- So if the site adds a harmless field to every receipt, new sales wait and booked ones read "may be too high" until the field is added to the list. They then book by themselves.
- An id listed more than once books nothing and shows; every other receipt still books.

## Cutoff

The moment is `created_at` in the Creator's `meta.json`, rounded down to the second. It is written once, when the Creator is first linked, and a relink keeps it.

No sale can fall in the gap: receipts at that second or later are booked, and the first full read goes back to that moment however long ago it was. A failed read does not move the mark, so the next read starts from the same place, and the Creator's sync shows as failing. Later reads cover the last 3 days. Once a day, and after a restart, a full read goes back to the first link, so a receipt that shows up late is found however late it is. That costs one site call for the last 3 days and one per 90 days before them, plus one per 100 receipts (about 292 calls a day after a year for a small Creator, 5 of them for the full read).

One rule set for every read:

- The last 3 days are always read first and book on their own. If that read fails, the tick fails and the sync shows it. The older parts are read only when a full read is due; one that fails stops nothing else.
- A part that answers empty while we hold a sale or a sign from it counts as failed the first time and as true the second time in a row.
- A sign knows every date its receipt was ever listed under. While one of those dates is in a part not read well this time, the sign stays and nothing books. Once all are read well, the receipt is judged fresh: a clean one books and its sign goes. So an id listed twice never books from one copy, and a held receipt released under a new date books at the latest after the next good full read. A sign without a time waits for a good full read.
- A full read is done when every part was read well, also when nothing is listed. Then the failure count goes back to 0. Until then the sync banner says so, and the next full read is tried after 6 hours.

Signs are kept in memory only. From a start until the first full read is done, the earnings say "Some sales not checked yet" next to the total, at any amount and for any dates, also while an old part keeps failing.

Known, left (last money review, made-up receipts only): while a sign waits for an old date, it keeps its old amount and direction even if a short read lists the receipt differently; a held receipt released under a new date shows its sign only under the old date until it books; a booked sale that moved to a new date and left its old part empty makes the first full read after each restart count as failed once, so "not checked yet" stays about 6 hours.
