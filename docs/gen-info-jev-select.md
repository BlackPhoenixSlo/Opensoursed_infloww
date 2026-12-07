# gen_info: should Jev choose which messages DeepSeek reads? (offline study, 2026-12-07)

Question (owner): gen_info builds the fan CRM profile with DeepSeek. Can Jev (TypeSafe) first point to only the messages that hold info about the fan, so DeepSeek reads less and the profile stays as good or better?

**Answer so far:** Yes, for a whole-chat run. The winner is round 3 **V2**: a free code filter, then one Jev Choice per 40-line block ("Which line tells her the most about him?", options L1–L40 + none), keeping lines with p ≥ 0.02. DeepSeek then reads only his picked lines. It costs **$0.00277 vs $0.00351 per fan (−21%)** and matches today's quality in blind Codex grading (both vs the cold-start baseline A). Asking one question per line costs as much as just sending the line to DeepSeek. Nothing has shipped; `service/automations/gen_info.py` is unchanged.

## Setup
- Data: 24 fans from the old fastt prod snapshot `~/oi-ai-chatter-data/fastt-snap.db`, opened read-only, picked by sha256(account:fan): 12 long (>500 fan msgs), 8 medium (80–500), 4 short (20–80). 12,675 fan messages in total.
- **A (cold-start baseline):** `gen_info._SYSTEM_PROMPT` + `gen_info_plan.build_user_prompt`. It sends fan lines only (no creator lines): the first 250 and last 250 fan msgs, or 500+500 if spend ≥ $50. Model deepseek-v4-flash (gen_info default), temp 0, json_object. The replay seeds only the fan name and username. Runtime updates also feed stored facts through `known_block`.
- Jev `jev-1.14.0` at $0.042/Mtok input. DeepSeek is priced at the `llm_models` peak rates.
- Judges: blind, profiles shuffled into P1–P3, the full chat is ground truth, graded field by field as correct / wrong / missed. Codex graded all 24 fans; Fable graded 6 in round 1. "Core" fields = name, age, country, city, job, relationship, employer, partner, kids, pets. "Soft" fields = hobbies, kinks, recent events, bullet points, bio.
- Total paid spend for the whole study: about $1.05.
- Every number below is measured unless marked *inferred*.

## Round 1 — wide per-line question, excerpts with context
Jev gets one yes/no question per fan message: "Does his message tell her something about him or his life?", with the 2 lines before it inside the question. 40 questions go in one request. B then sends DeepSeek each kept message ±K lines (fan and creator lines), with "..." between gaps.
- The 2 lines before the message matter. A bare "Northern part" went from p 0.26 without them to 0.99 with them.
- Jev is not selective: 53% of fan msgs pass at p ≥ 0.2, 35% at 0.5, 14% even at 0.9. Cost is 180 Jev tok per msg.

| arm | DS in tok/fan | total $/fan |
|---|---|---|
| A today | 7,658 | 0.00351 |
| B ±2 lines, t0.2 | 14,884 | 0.01068 |
| B ±4 lines, t0.2 | 17,589 | 0.01167 |
| B fan lines only, t0.2 | 7,115 | 0.00729 |
| B fan lines only, t0.5 | 5,242 | 0.00639 |

Quality, counted as wrong / missed fields:

| arm | Codex, 24 fans | Fable, 6 fans |
|---|---|---|
| A | 77 / 17 | 16 / 6 |
| B ±2 | 68 / 10 | 8 / 0 |
| B ±4 | 68 / 11 | 9 / 1 |

Fable and Codex picked the same best profile on 4 of 6 fans. Most of the gain is on long chats.

Typical error in A (*inferred* from the judge notes): A sends fan lines only, so a reply like "same" or "manga counts" gets read as a fact about him. In one chat, A gave him the creator's own city and her hobby. Adding her lines fixes part of this, but sometimes her quotes then get pinned on him.

Why B costs more: Jev reads every message. Scoring one message (~7 µ$) costs about as much as sending it to DeepSeek (~6 µ$). Fable and Codex were consulted and agree (*inferred*). Their view is that Jev can only pay off once each message is scored once, the flag is stored, and later updates send only new lines plus KNOWN INFO. Fable adds that sending all new lines without Jev costs about the same (~$0.0012 per update), so Jev has to earn its place on quality or by deciding when to update.

## Round 1b — narrow per-line question (hard facts only)
Question: "Does he state his name, age, where he lives, his job, relationship, kids or pets?", with 1 line before it (clipped to 100 chars).
- 10.1% of fan msgs pass at t0.2, 4.3% at t0.5. Jev uses 146 tok/msg = $0.00326/fan.
- DeepSeek tokens per fan: 1,457 (fan lines only, t0.5) to 2,663 (t0.2 plus her line before each kept message). Total $0.0039–0.0044/fan, so still ≥ A.
- Round 1b Codex grading (24 fans, correct/wrong/missed): core A 102/16/7, narrow t0.2 103/10/7; soft A 66/44/5, narrow 59/32/22. Narrow is better on core facts, but loses hobbies, kinks and events.

## Round 2 — cheaper Jev selection
1. **Free code filter before Jev.** It drops a message with fewer than 3 words and no digit, or one that is only greeting/filler words. It always keeps his reply when one of her last 3 lines has a "?". It cuts 8.0% of fan msgs. It still keeps 98.5% of the lines round 1b scored ≥ 0.5 and 97.0% of those ≥ 0.2; the lines it loses are mostly "Hi" and "Oh yeah?". A stricter first version lost short real answers ("En lima", "42, you?"), so digits and replies to her questions must stay.
2. **Block + per-field Choice.** 40 lines go in the shared state (billed once). 7 Choice questions ask which line gives his age / city / country / name / job / relationship / kids-or-pets; the options are the line ids plus "none". A line is kept if any question gives it p ≥ 0.1. Cost: **88.9 Jev tok per msg, $0.00197/fan**. It keeps 5.5% of messages. Each 41-option Choice costs about 370 tokens, so the options are most of the bill. 40 options gave no errors and the probabilities were not flat. It matches 56% of round 1b's lines, but nearly all the unmatched ones repeat a fact it already kept (*inferred* from reading 2 fans); one real miss ("open relationship"). Adding her question to bare answers made no clear difference.
3. **Update gate.** Each chat is split at 80%: KNOWN INFO comes from the first 80%, and the last 20% are the new messages. The earlier messages were taken from selections made across the full chat, so a selection block can cross the cutoff and expose later context when choosing earlier lines. One Jev yes/no per 40 new lines: "does a line give a basic fact KNOWN INFO lacks?", 34.8 tok/msg. With threshold p < 0.3 it skips 66% of chunks and skips DeepSeek fully on 14 of 24 fans. It missed about 1–2 real new facts (a job change; *inferred*). At p < 0.5 it skips 86% but also misses bigger facts.
4. **DeepSeek on the block-picked lines (fan lines only) vs A:** 1,674 vs 7,658 DS tok/fan; total **$0.00268 vs $0.00351 (−24% at cold start)**, cheaper in every size group. Round 2 Codex grading (24 fans): core 103/13/6 vs A 102/16/8; soft 49/39/27 vs A 68/40/5; average rank 1.62 vs A 1.38; best profile on 9 of 24 fans vs 15. Kinks were filled for 8 fans vs 23 with A.

## Round 3 — "any info", one request per 40 lines
The owner asked Jev whether each line holds any info about him, with all lines of a block in one request. The SDK has no multi-label type (only Noul, Choice, Score, Box), so two shapes were tested, both on the round 2 filter output.
- **V1: 40 tiny Nouls per request.** The lines sit in the shared state; each question is "Does `lines.L7` tell her something about him?" with one short criteria pair. It costs 99.8 tok/msg and is not selective: 42% of lines kept at p ≥ 0.5. Projected total ≥ $0.0046/fan (*inferred*, 2-fan probe), so it was dropped. The criteria are over half the cost (~56 tok per question, *inferred*), but without them Jev says yes to 85% of lines. Pointing to a line by id in the state matched quoting the line inside the question on recall, at 10% less cost.
- **V2: one Choice per 40-line block**, "Which line tells her the most about him?", options L1..L40 + none, keeping lines with p ≥ 0.02. It costs **38.9 tok/msg = $0.00086/fan** and keeps 20.7% of fan msgs. DeepSeek on his picked lines: 4,018 tok/fan, $0.00191. **Total $0.00277/fan vs A $0.00351 (−21%).** 20-line blocks cost more (46.4 tok/msg) for the same picks. "none" was the top answer in 6 of 304 blocks.
- Soft fields come back, filled vs A: hobbies 20/19, kinks 24/23, events 19/20. A few core fields are filled less often: age 10 vs 12, city 7 vs 10.
- Codex blind, 24 fans, correct/wrong/missed: core V2 100/15/8 vs A 102/15/7; soft V2 69/42/4 vs A 64/46/5. Average rank V2 1.46 vs A 1.54; best profile on 13 vs 11 fans. **Equal quality, 21% cheaper.**
- Round 3 paid spend: $0.100.

## What this means / next tests
- One question per line is too costly. One Choice per 40-line block is the cheap way to ask Jev about many lines; round 3 V2 is the candidate to build into gen_info.
- To check before building: the lower age/city fill in V2 (could add a narrow age/city Choice to the same block, ~370 tok per 40 lines); then pair V2 with a delta regen for updates.
- Hard facts: the block pick is cheaper and slightly more accurate than A in the cold-start replay.
- Updates: a delta regen (new lines + KNOWN INFO), optionally behind the Jev gate, is where the big saving is (*inferred*). Main risk: KNOWN INFO becomes the only memory and keeps old errors. Fable's suggested fix is a code-side merge plus a one-time seed run with context.
- Untested cheap win: add her lines (context) to today's A without Jev. That fixes A's main error type.

## Files
Scripts, briefs and per-round result tables: `.scratch/gen-info-jev-select/` (`replay.py` round 1, `narrow.py` round 1b, `round2.py prefilter|select|ds|gate|judge` round 2 (`ONLY=1,2` limits fans), `round3.py` round 3, `score.py`, `results.md`). Raw per-fan data and the judge packs hold chat text and stay local only (not committed).
