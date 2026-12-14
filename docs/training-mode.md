# Training Mode

A chatter-training simulator. The AI plays the **fan**. The trainee plays a sandbox
**practice creator**. The Agency flag `training` (default on) opens it; off → every `/admin/training/*` route answers 403.

Isolation is by construction. Training has its own tables (`training_*`) and never touches
`messages`, `fans`, `ai_decisions`, the vault or any OnlyFans path. A trainee session is fenced:
every relay route except `/admin/training/*` and the sign-in basics answers 403, whatever the
Agency's role enforcement switch says (`service/training/fence.py`).

## The practice chat looks like Messages Pro

A practice chat (`/training?session=ID`) is drawn by Messages Pro's own parts, so chatters practise on the
screen they already use: the Infloww palette, the Fan List rows (`FanRow`, with the chat's simulated sales as the
spend pill), the Thread (`MessageList`), the Composer toolbar (emoji, Scripts, PPV, Send; "/" + keyword searches
the scripts) and the Fan insights cards and tabs (Insights, Sales, Scripts, then Score once scored).
`app/components/training/inbox/adapt.ts` turns Training data into Messages Pro's shapes. It uses fixed fake ids
and no Creator account, so nothing reaches a real Creator. Messages Pro's own files are unchanged.

## Roles

- **trainee** (built-in role): sees only `/training`. Can use only their own sessions.
- **trainer** (built-in role): sees `/training`, every trainee's session in the Agency, and the scores.
- Owner and Admin count as trainers.

## How a fan works (`service/training/engine.py`, pure)

- **Hidden state.** Patience, rapport, heat (1–4) and readiness to buy (0–100). There is also a
  budget and what the fan has spent.
- **Each trainee turn** (all messages the trainee sent since the fan last spoke) is read by
  `features.py`. It looks at questions about him, warmth, explicitness, sales pushes, repeats,
  long or robotic lines, and the script block or PPV sent. The engine then moves the state and
  picks the fan's **move**: chat, haggle, ask for a freebie, object, ghost, return, claim paid,
  accuse, hint at an upsell, unlock, ignore the PPV, or dispute it.
- **PPV outcome.** Unlock, ignore or dispute is decided **in code** from heat, rapport, readiness,
  price versus willingness and the scenario, with a seeded RNG. The writer model only words the
  fan's reaction. This is why unlocks are reliable.
- **Fan text.** Written by the Full AI writer chain (`full_ai_writers.walk`) with a fan prompt, in
  the writing style measured from real fans. With no model key (dev or tests) a template writer
  is used and the session shows `writer: "template"`.

## Calibration (`service/training/calibration.py`)

Measured on 2026-11-20 from the agency's Infloww export: 731,539 messages, 2 creators,
2024-11 to 2026-11. Aggregates only; no fan text was copied.

| Measure | Value |
|---|---|
| 1:1 PPVs bought | 547 of 1,282 (43%) |
| Unbought 1:1 PPV, fan silent 7+ days | 318 of 735 (43%) |
| Fan words per message | median 5, p90 16 |
| Fan messages with no end punctuation | 83% |
| All-lowercase fan messages | 13% |
| Fan messages with an emoji | 14% |
| Fan turns of 2 or more messages | 37% |
| Fan reply time (under 2 h) | deciles 0.3, 0.5, 0.8, 1.1, 1.6, 2.4, 3.7, 6.8, 17 min |
| Purchase time after a 1:1 PPV | median 3.7 min |

"Hard" is relative to these numbers. At default difficulty a fan buys less often than the real
43% unless the trainee earns heat and rapport first.

## Scoring (`service/training/scoring.py`)

- **Language**, per trainee message: grammar, natural wording, authenticity / staying in
  character. Done by an AI check, with a rule check as fallback.
- **Sales**, per trainee turn: compared with a **shadow route**. This is Jev on the transcript
  (`_router_jev.ask` + `decide_turn`, nothing sent, no chat rows written). It runs only on the Agency's own TypeSafe
  key, never the house key, and each call is reserved against the Agency's daily AI budget (`grok_user_daily_cost`,
  logged in `grok_calls`). No key, or the budget spent: the fan's own hidden state is used instead. Findings include "pushed too early", "missed buying
  signal", "objection not handled", "price too high for heat" and "upsell missed".
- **Outcome**: revenue earned compared with the fan's budget.
- Every finding names the message it is about.

## API (`/admin/training`, `service/training/api.py`)

All JSON. Prices are in cents.

- `GET /catalog`. Returns `{me:{role,name}, persona:{name,bio}, fan_types:[{id,label,blurb,custom,fan?}],
  scenarios:[{id,label,blurb,custom,scenario?}], sliders:[{id,label,help,low,high,min,max,default}],
  presets:[{id,label,values:{<dial>:1..5}}],
  scripts:[{id,blocks:[{n,wait,say:[{text,free_media?}],card?:{caption,price_cents,media,content_note}}]}],
  vault:[{id,kind,label,note,thumb}]}`. `fan`/`scenario` (the full editable definition) only for a trainer.
- **Fan dials** (`sliders`, each 1..5, default 3; `catalog.py`): `price_sensitivity`, `pushiness` (haggling),
  `suspicion`, `freebie_asks`, `warmup` (readiness/heat he needs before a buy), `patience` (5 = gives up fast),
  `ghosting`, `budget` (1 small … 5 whale). Presets: `easy`, `normal`, `hard`, `brutal`. An old session's
  3-key difficulty plays with the other dials at default.
- **Custom fans and scenarios** (per Agency, in its training config; trainer/owner only, 403 for trainees,
  422 on bad input; `custom.py`):
  - `POST /fans` with `{id?, label (≤40), blurb, about, style, wants (≤300 each), name (≤24), dials:{8 dials}}`.
    Creates (id `custom_<slug>` made from the label) or updates by id. Returns `{fan}`. `DELETE /fans/{id}`.
    Dials map to the engine's fan numbers in `catalog.fan_from_dials`.
  - `POST /scenarios` with `{id?, label, blurb, goal, opening_line? (≤200), twist (a built-in scenario id
    whose mechanic it reuses; "open" = none), fan_type? (default fan), dials? (overrides)}`. Returns
    `{scenario}`. `DELETE /scenarios/{id}`. An `opening_line` is the fan's first message, verbatim.
  - A session snapshots the custom fan / scenario into its state at creation: later edits or deletes never
    change an attempt.
- `POST /sessions` with `{scenario, fan_type?, preset?, difficulty?:{<dial>:1..5}}` (built-in or custom ids;
  `fan_type` may be left out when a custom scenario names one). Difficulty = defaults, then the preset, then
  the custom scenario's dials, then the explicit keys. Returns `Session`.
- `GET /sessions`. Returns `{sessions:[{id,trainee,scenario,fan_type,scenario_label,fan_label,status,score_total,
  created_at,mine,fan_name,last_text,last_side,last_at,fan_pending}]}`. `last_*` is the newest delivered line
  (`last_text` "PPV $X" / "Media" when it has no text); `fan_pending` = a fan line is scheduled, not yet shown.
  A trainee sees only their own sessions; a trainer sees the whole Agency.
- `GET /sessions/{id}`. Returns `Session = {id, trainee, scenario, fan_type, scenario_label, fan_label, difficulty, status,
  writer, fan_name, messages:[Msg], fan_pending, next_visible_at, score|null}`.
  - `Msg = {id, side:"trainee"|"fan"|"system", text, media:[vault id], price_cents,
    ppv_status:null|"locked"|"unlocked"|"ignored"|"disputed", block:{script,n}|null, created_at}`.
  - Fan messages that are not "delivered" yet are left out. `next_visible_at` says when to look
    again.
- `POST /sessions/{id}/messages` with `{text?, media?, price_cents?, block?:{script,n}}`. Returns
  `{message: Msg}`. Any number in a row.
- `POST /sessions/{id}/fan-turn`. Call it once the trainee has stopped typing (debounce). The
  fan's reply is scheduled with a realistic delay. It is idempotent: no new trainee message means
  no new fan turn.
- `POST /sessions/{id}/skip-wait`. Delivers the scheduled fan messages now.
- `POST /sessions/{id}/end`. Scores the chat and returns `Session` with `score`:
  - `{total, categories:{grammar,natural,authenticity,sales,outcome: {score,note}}, revenue_cents,
    fan_budget_cents, feedback:[{message_id, category, severity:"good"|"minor"|"major", text, evidence_ids}],
    method:{language:"ai"|"rules", sales:"jev"|"fan_state"}, skills, rubric_version, stats, timeline, top_moment}`.
  - `stats = {messages_sent, avg_words, longest_bubble_words, questions_asked, ppvs_sent, ppvs_unlocked,
    revenue_cents, offered_cents, free_media_sent, fan_messages, turns}` (seeded history left out).
  - `timeline = [{turn, message_ids, fan_said, her_move:"chat"|"block"|"sell", expected (shadow route), heat,
    readiness, fan_reaction, ppv_outcomes:[{message_id,price_cents,outcome}], verdict:"good"|"ok"|"miss", why}]`,
    one per trainee turn. `top_moment` = the earliest major finding, else the earliest minor, else null.
    Rubric 3.

## Full version and demo

`service/training/demo.py` + `service/training/access.py`. The full version is on for every Agency by default.
`python -m training.access revoke <agency user id>` (run from `service/` in the relay container) puts one Agency on the
demo; `grant` turns it back on, `list` shows explicit grants. `TRAINING_DEMO=1` on the relay makes the demo the default
and the full version a per-Agency grant.

- Demo: no model is called. Fan replies use the scripted template writer, the language check runs on rules and the
  shadow uses the fan state, so nothing in a demo practice chat is AI.
- Each demo practice chat takes 8 trainee messages. The relay refuses the 9th (409); End and Score still works.
- The demo report shows the score, verdict, scenario goal and top moment. The rest is locked.

## Hiring links

A trainer makes a public link (`POST /admin/training/hiring/links`, open 7 days, up to `max_starts` applicants). The
applicant opens `/hire/<id>.<secret>` with no login: wrong key 404, expired / revoked / full link 410. Limits, all
server-side and kept in the Agency's training config, so every worker and restart sees them
(`service/training/hire.py`): 3 starts per IP per hour and 8 per day per Agency (IP stored hashed), 20 starts per link
per day, 80 messages per test (checked in the same locked write as the message). The secret is cut from every access log line.

## Real-fan cards

Cards come only from a vetted JSON (`python -m training.realfan load`) or the weekly refresh command
(`python -m training.refresh`, off by default), never from a request. `realfan.LEAK` and the place check refuse any card
with a handle, link, email, phone number, payment app or place name.
