# Regex → Jev: every meaning check is decided by Jev

Owner 2026-12-11: "looking at data we need jev, regex never good" and "all regex used has to have jev". Later the same day, after seeing the ticket table with the bot-question / content-ask ticket parked on regex: "Ok you can keep regex 17/16 fir age gap just that and jev for the rest".

> **Updated 2026-12-12:** Shipped via PRs #2116, #2124, #2133 (`rwl/W61-jevgate`), and #2140 (`feat/regex-to-jev`, tickets through 25; deferred item 13 draft-guard regex deletion awaits union data). Original plan status:

Status: plan, reviewed by Fable, Gemini and Codex (record at the end). Nothing here is built yet except the price-ask question in PR #2078, which still runs regex first.

## Why

Measured 2026-12-11 on real Jev (`jev-1.14.0`, about 115 calls), question "is he pushing back on the price":

| | caught | false hits |
|---|---|---|
| `wcfi_bot._ASK_DISCOUNT` regex | 2 of 12 natural price objections | 0 of 16 |
| Jev, p ≥ 0.60 | 7 of 8 hard ones ("lil lowwer" .75, "omg sooo much" .65) | 0 of 16 (highest .57) |

The regex missed both phrases the owner typed in the Test chat. Fans write slang and typos; a word list cannot keep up.

The Jev result is not yet enough to send money lines on: 16 negatives, a .03 margin, one run each, asked alone. Ticket 1 closes that gap before anything goes live.

## The rule

A regex that reads what a person **means** in order to make a decision gets a Jev question, and Jev's answer is the decision.

Regex is still allowed for three things (owner's second message above; the first version of this plan also kept an outage fallback and regex floors, both now gone):

1. **Under-18 age patterns.** `pic_rating._UNDER_18` / `said_minor` (the 16/17 patterns) stay, as a union with Jev `says_under_18`, at every place the regex runs today (his new words and the history scan). Jev can add a flag, never remove one. This is the only regex that reads meaning.
2. **Literal extraction after Jev said yes.** Pulling the `$20` out of "can u do $20" (`full_ai_sell.quoted_cents`, `asked_count`), and the amount in a discount ask.
3. **Format and literal patterns.** Emoji, whitespace, JSON, ids, score styling, literal leaks in our own drafts (phone numbers, emails, handles), and an exact match on a keyword the agency typed (a literal, not a meaning).

Never allowed: any other regex that reads meaning, as trigger, veto, floor or fallback.

Our reading of "just that", not the owner's words (he can overrule): the regex floors the first version kept as unions go too (scene `DENY`, the regex half of `forbids_ai`, the bot-question and content-ask regexes), and there is no regex fallback when Jev is down. **Jev down, timed out or no key → no intent trigger fires that turn:** the fan gets the normal chat reply, no money line; the under-18 regex still runs. Logged; a failure is never cached.

- Our reading: draft guards (off-platform scan, FM delivery talk, Full AI AI-self floor) keep their regex this round, with a Jev question added in union (Jev can add a block, never remove one). Why: removing them would leave keyless agencies with no leak guard, or silence every draft when Jev is down. Deletion follows after one window of union data.
- Our reading: an agency with no TypeSafe key gets no intent trigger (no price/bot/content trigger, no scene pick), same as Jev being down.

A question whose single bar cannot keep the negatives out gets a second confirming or veto question in the same call, or a reworded question re-probed on the Welcome chat's own state. Never a regex.

## Where the call sits

The gates that need the answer are sync and run before a turn exists: `welcome_chatter_for_info.py:1270` (`ask_at` → early close) and `:1279` (`rated_lane` → does a graduated fan get a turn at all). So the answer cannot only "ride on the turn".

1. **Async pre-pass before the candidate snapshots.** For each fan whose saved state makes a question due and whose saved answer does not cover his newest messages, one Jev call. Capped per sweep; a settle requeue makes no call.
2. **The answer is saved on the fan:** `{turn message ids, due question ids, model, question_version, probs}`. It survives ticks and restarts; a "no" is saved too, so "lol" from a graduated fan costs one call, not one per sweep. Concurrent duplicates share one call. The key is the turn's message ids, not the last id alone (Test chat ids are synthetic, and a handoff cuts the turn).
3. **The sync gates read the saved answer.** `rated_lane`, `discount_ask_due`, `ask_at`, `offer`, the Test chat. A missing answer is "no" for an intent lane: a "maybe" never claims a fan for a turn that then sends nothing. Lanes that are already live do not wait for an answer.
4. **Due is decided from saved state only:** unbought PPV inside the lane TTL (the rated lane has no TTL today; it gets the rate TTL), a discount slot open, last message is his and is real text (`is_substantive_msg`), no chatter has written since he graduated, and the fan is not paused, muted, flagged or a content payer. No words are read to decide whether to ask.
5. **Graduated fans never push new fans out.** Candidates sort by message count today, so a reopened graduated fan would sit ahead of a new one inside `cfg.limit`. Reopened fans sort after active ones and have their own cap.
6. **One call carries every due question** (`_jev.ask_one` takes many). Each question reads `fan_new_messages` only, so an earlier objection in the thread cannot re-fire it.
7. **Gather-phase turns gain one call.** `_info_jev` runs inside the turn, after these gates, so the two cannot share a request as built. Folding the info questions into the pre-pass is the follow-up if the bill says so.
8. **Wall time = per-try timeout × tries** (4 s × 2), as `_router_jev.WALL_S` does; `_jev.ask_one`'s outer `wait_for` must not cut the retry. After three failures in a sweep the pre-pass stops asking for that sweep. Log p95, timeouts and billed attempts.
9. **Before any send** the existing per-bubble recheck stays: bought, discount count, flag, age.
10. **Bot question beats price ask** when both are true, read from the same saved answer.

Cost per call: unknown, to be read off the TypeSafe bill and the call counter after three days on AE.

## Model and wording are pinned

Signals have their own `MODEL` and a `question_version` hash over the wording and thresholds, stored beside the probe table. A test fails when they differ. A new Jev model, a reworded question or a new threshold needs the held-out probe re-run first.

## Phases

### Phase 0: price ask, on the saved signal (replaces the regex-first design in PR #2078)

- Two questions from the start, both in the one call: `price_pushback` must be true **and** `declines_discount` ("he says he does not want or need a discount, or thanks her for one") must be false. The second can only veto. The probe also tries one four-way Choice (wants lower price / refuses or accepts / asks the price / other) and the better of the two ships.
- The bar needs a 0.10 gap above the highest of at least 50 hard negatives (discount refusals, "ur too much" compliments, "how much", other costs). Router's `counter_offer` runs at 0.70 for the same reason.
- A price question ("how much is it"), an unclear reaction or a missing answer sends no price-triggered offer.
- No regex-first, no `price_vetoed` regex veto.

### Phase 1: the rest of the Welcome chat

| Regex today | Decides | Jev question |
|---|---|---|
| `pic_rating._UNDER_18` on his words | flags the fan, stops rating and discounts | Router `says_under_18`, rule 3. Goes first. Asked from his first message and the flag saved at once, so an early line cannot scroll out of view. `said_minor` keeps scanning his full history at all eight places it runs today. Probe "my son is 16" lines before a Jev-only flag is saved for good |
| `wcfi_bot._ASK_BOT` (`asks_if_bot`) | bot opener trigger, package ask after a bot question, blocks haggle offer and nudges | Router `asks_if_ai`, the **new-messages-only** wording (`_router_jev.py:287`). The other wording stayed .96–.98 for four turns after one bot question and would re-fire the opener |
| `wcfi_early._ASK` + `_NEG` (`asks_content`, `ask_at`) | early close, content offer | Router `wants_content`, new-messages-only wording (`:272`). `ask_at` returns which message asked; with Jev that is the last real message of the turn |
| `_UPSET_RE`, `_SEXT_RE` | no GIF this turn | First check whether `gif_fits` (already asked) covers both; if so delete the two regexes. Else new `upset_now` and Router `sexual_now` |
| `_daylog._ASKS_ABOUT_HER_DAY_RE` | adds "he asked about your day" to the writer prompt | new `asks_her_day` |
| `_persona._ASKS_ABOUT_HER_RE` | gates the self-consistency LLM check | new `asks_about_her`, only when `consistency_on` |
| `_persona._SELF_CLAIM_RE` | reads **her** line: gates the info-extract Jev and the consistency check (`welcome_chatter_for_info.py:666`, `:703`) | new `states_self_fact`, or drop the gate if the gated call is cheap enough |
| `wcfi_personal_ask.SCENES` + `DENY` | picks the "in ur uniform" scene from his job or hobby | new Choice over the scene list plus "none". `DENY` (kids, school, police, military) stays as a floor: either one says no → no scene |

Router thresholds were measured on the Router's own state (new messages, thread, her last line, last purchase, pending offer). The Welcome chat sends a different state, so each reused question is re-probed on the state it will really get, as a money trigger.

`_daylog` and `_persona` are shared with other senders; the ticket lists every caller before changing them.

`wcfi_bot.forbids_ai` reads the creator's persona and guardrail text, not a fan. One Noul, union with the regex so a Jev miss never breaks a creator's rule.

Scene and `forbids_ai` answers are computed on first use and cached by a hash of the input text. Not at save time: job and hobby have four write paths, the Test chat never saves, and existing rows would never be asked.

### Phase 2: other fan-text regexes in use

| Regex | Plan |
|---|---|
| `customs_decide._ORDER_SPEC_WORDS`, `_ORDER_ANCHOR_WORDS` | Only trims threads over 40 lines for the brief LLM. One Jev call over the span, or hand the LLM the whole span; not a Noul per line (up to 238 lines) |
| `_funnel_routing._keyword_hit` | The agency typed that keyword and expects a word match. Keep the match; add one Jev Choice over the step's keywords as a union, resolved in `reply_mass_funnel` before the pure `funnel_decide` |
| `full_ai_sell._TOKEN`, `_QUOTE`, `full_ai_offer_details._refers` | Already behind Router Jev. Rule 2, nothing to do |

### Phase 3: delete dead regexes (ships first: no risk, no cost)

Ten fan-intent regexes have no caller in `service/` outside their own chain: `_intent.CONTENT_ASK_RE` and `ESCALATION_RE` (reached only through `is_content_ask` / `is_escalation` and the `_language.py` wrappers), the Spanish and Slovene sets in `_language.py`, the bot set in `_textutil.py`. Check `scripts/` and `slop/` for callers, then delete the whole chain with its exports and tests. Keep `content_payer_fans`.

### Phase 4: checks on our own drafts

Literal leaks (phone, email, Snap/Telegram handles, rival site names) are rule 4 and stay regex.

Also staying as they are: exact checks (`full_ai_sell.price_ok`, `claim_ok`, `states_terms`, counts and prices against the real offer) and anything run on fixed lines we wrote ourselves. `wcfi_caption._PROMISE` checks a two-word saved fact, not a draft.

Meaning guards on **free-form LLM drafts only** get Jev as a second detector, either one blocks: meetup and rendezvous proposals (`_outbound_guard`), "sent it, check your DMs" (the FM reply guard's `invents`), "as an AI" (`full_ai_writers._AI_SELF`).

Each one starts as a diff log only (Jev asked, regex still decides). It is promoted when the log shows Jev catching lines the regex missed without blocking good drafts; allowed flirty fantasy must not be deflected. `finalize_draft` runs several times per turn, so the call is made once per distinct draft. This is the largest call volume in the repo: it starts after phase 1's bill is known and a look at what has actually leaked.

### Phase 5: staff and config text

`assistant_draft`, `assistant_report`, `assistant_full_ai`, `script_fill_decide`, `full_ai_persona.EXPLICIT`. Staff requests are already read by an LLM and the regexes only veto. Convert `script_fill_decide` (no LLM beside it); leave the rest until the owner asks.

## How a question gets its threshold

1. Eval table per question: every case in the regex's existing test file, the owner's Test chat phrases, and at least 30 new slang or typo lines each way written by hand. No prod chat text. A held-out third is not looked at until the threshold is picked.
2. Real Jev probe from the Mac (the key is not on founder). Each line three times, alone and then inside the full state with all due questions batched and an earlier objection in the thread. That shows run-to-run jitter, batch interference and carry-over.
3. Money-sending triggers (price ask, content offer, bot opener): threshold where no negative passes on any run. Others: best split.
4. Every existing regex test case must come out the same under Jev, or the difference is listed in the PR for the owner.
5. Wording and threshold go into `docs/prompts/README.md` in the same PR.

## Proof on the real path

- One log line per turn when regex and Jev disagree (`wcfi_sig_diff`): fan id, question ids, probabilities, model, version, ms, fallback reason. No chat text. A `WATCH.md` check reads it for three days after each phase reaches AE.
- Test chat shows which question fired on each bot line.
- Replay matrix through the Test chat endpoint with live Jev on the Mac before deploy: the owner's transcript ("omg sooo much", "can I get it lil lowwer"), negation, bot question and price ask in one turn, two messages in one turn, bought before the send, duplicate delivery, Jev timeout. Plus verify-app screenshots.
- Tests with Jev stubbed: one call per new inbound across many sweeps, none when nothing is due or on a settle requeue, a reopened graduated fan never displaces an active one, missing answer claims no fan, failure falls back to regex and is not cached, safety union never drops a regex flag, version mismatch fails.

## Switches

All on by default. One env kill switch, `WCFI_JEV_SIGNALS=0`: no Jev signals, so no intent trigger fires (it no longer returns the Welcome chat to regex). No per-question flags.

## Tickets

1. Phase 3 deletions.
2. Probe: price positives plus 50 hard negatives ×3, alone and batched in the full state, paired Nouls against the Choice (about 400 calls); fix wording and bar. Blocks ticket 3 going live.
3. `wcfi_signals` + price ask together: pre-pass, saved answer, bounded rated lane, sync gates read it, fallback, diff log, kill switch, pinned version. Replaces #2078's routing.
4. `says_under_18` union, from the first message.
5. `asks_if_ai` and `wants_content` (new-only wordings) at every caller, Test chat included.
6. GIF regexes: `gif_fits` check, then delete or replace.
7. `asks_her_day`, `asks_about_her`, `states_self_fact`.
8. Scene Choice and `forbids_ai` Noul (lazy, hashed).
9. Phase 2. Phase 4 diff logs once the bill is known.

Tickets 4 to 8 each need their own probe table before merge.

Round 2 (after the owner's second message):

10. Bot question and content ask decided by Jev (was parked on regex): confirming/veto question or reworded wording, probed; the regexes go.
11. Remove the remaining meaning regexes kept as floors or unions (scene `DENY`, `forbids_ai` regex half, any other the inventory finds), each with its probe numbers.
12. Remove the regex outage fallback: Jev down → no intent trigger; under-18 regex unchanged.
13. Deferred: delete the draft-guard regexes (off-platform, FM delivery, Full AI AI-self) after one window of union data (ticket 23 + follow-up).

## What would change this plan

- Jev p95 over 3 s on the batched call: split the safety question into its own call.
- Phase 1 bill higher than the owner accepts: narrow the state gate, never go back to regex-first.
- A money trigger that cannot reach zero false hits across three runs: add a second confirming question, not a regex.
- Batched answers differ from single answers on the probe: one question per call for money triggers.

## Review record

Three read-only plan reviews on 2026-12-11, at origin/main `231d47fa7b`. None ran code; their findings are read from the source.

| Reviewer | Verdict | Main objection |
|---|---|---|
| Fable | continue, with changes | The call had no place: the gates that need the answer are sync and run before a turn exists. The 0.60 bar was measured alone, once, on 16 negatives |
| Codex | redirect | Too little evidence to send a discount on one score; a missing answer must mean no offer; signals must exist before the first snapshot |
| Gemini (gemini-4-neon, xhigh) | redirect | `_info_jev` runs inside the turn so the two calls cannot be gathered; the rated lane has no TTL and reopened fans sort ahead of new ones; phase 4 as first written was mostly exact or static checks |

Taken from all three: the saved answer and pre-pass, the bounded rated lane, new-messages-only Router wordings, re-probing on the Welcome chat's own state, the veto question and wider negatives with a 0.10 gap, the pinned version, the turn-ids cache key and wall time, lazy hashed scene and persona answers with the regex floors kept, the narrowed phase 4, `_SELF_CLAIM_RE`, and the ticket order.

Not taken:

- **Codex: no regex fallback when Jev is down, hold the send.** Kept the fallback. It is what production does today, it had 0 false hits, and without it a plain "any cheaper?" goes unanswered during an outage.
- **Codex: run price routing in shadow before it goes live.** Features ship on (owner rule). The three-run probe and the held-out lines gate it offline; the diff log runs live.
- **Gemini: make the Jev call inside the turn and re-decide there.** Fable and Codex both put it before the snapshots, which keeps the gates sync and avoids turns that claim a fan and send nothing. Gemini's cost and starvation points are met by the saved "no", the lane TTL and the separate cap.

Overruled by the owner later on 2026-12-11 ("keep regex 17/16 … just that and jev for the rest"): the kept outage fallback (Codex was right to want it gone) and the regex floors taken from the reviews. Only the under-18 patterns stay.

Open after review: whether a batched call answers the same as single questions (ticket 2 measures it), and the cost per call.
