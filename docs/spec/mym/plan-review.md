# Plan review — mym

2026-11-30. Plan: `.scratch/mym/plan.md`. Specs: `docs/spec/mym/phase-0{1..5}-*.md`. ADRs 0081-0083. Inputs: the six-hats report over the set and the coordinator's decisions 1-11 of 2026-11-30 (rung 2). Measured facts come from ticket 08 (`.scratch/mym-relay/issues/08-first-logged-in-sitting.md`).

Tiers, used in every spec: `[pre-login]` (buildable now from public evidence and synthetic fixtures), `[logged-in]` (Sandbox sessions, uncertified creator OK), `[certified]` (needs a chat, a fan message, a thread or a frame; an uncertified creator is invisible to fans and its inbox is `{data: []}`, ticket 08 item 4). `[deferred]` marks pre-login stories that change shared Relay paths or live Fansly/OnlyFans behaviour for a Platform not yet registered. They form the generic ticket **Typed session death** (Phase 03 stories 24b, 25-28; Phase 04 story 17b), which is deferred until MYM registers (Phase 05).

## Workstreams

| Wave | Phase | Spec | Depends on | Thread |
|---|---|---|---|---|
| 1 | 01 Mirror rig, plan, tracer | `phase-01-mirror-rig-plan-tracer.md` | None among the Phases. Outside them: the Fanvue rig merge (stories 1-7, 39) and its three new fields (8-9, 22-30) | MYM Manager |
| 1 | 03 Relay auth, session, signer | `phase-03-relay-auth-session-signer.md` | None | MYM Relay + API |
| 2 | 04 Relay capture loop, Shim, Live | `phase-04-relay-capture-shim-live.md` | 03; 01 (story 19's `/creators/me` shape for story 49; the rig fields for the capture loop) | MYM Relay + API |
| 3 | 05 Registry, capture route, /img, app table, revenue | `phase-05-registry-capture-route-revenue.md` | 03 (including the deferred ticket, before registration), 04, 01 (done parts) | MYM Relay + API |
| 4 | 02 Mirror capture, generator, app | `phase-02-mirror-capture-generator-app.md` | 01 (Tracer facts), 03 (`me()`, session schema), 04 (story 49 `me()`), 05 (`mym` row, `PLATFORM_NAV.mym = []`, `/img`) | MYM Manager |

- Each wave orders by Phase dependencies only. Tiers cut across waves: in every Phase, `[pre-login]` work runs first, `[logged-in]` next, and `[certified]` after MYM certifies the creator. Certification is the critical path for every `[certified]` story: the owner must upload an ID or Passport, then MYM reviews it in up to 48 h.
- Handoffs between the two threads:
  - **Relay → Manager:** Phase 05's `mym` row with `PLATFORM_NAV.mym = []`, which the Manager replaces with `MYM_NAV`; Phase 04 story 49's `me()`; the `/img` allowlist.
  - **Manager → Relay:** Phase 01 story 19's `/creators/me` value shape, for story 49's fixture; Phase 01's tracer requests scrubbed into `mym/fixtures/`, for Phase 03 story 41.
- The two threads share no file except `app/lib/nav.ts`, and they edit it in sequence: Phase 05 adds `mym: []`, which `Record<Platform, NavNode[]>` forces (`nav.ts:284`), and Phase 02 then replaces it.

## Now (pre-login, no captured evidence)

**After Fable gate F1 (2026-11-30): tickets 09, 10, 11 (MYM Manager) and 22-27, 32, 33, 37 (MYM Relay + API). Tickets 34-36 wait on 29; 12-14 on the Fanvue rig. The story list below is the pre-gate cut.**

I checked each story against its spec's own tier label and its Depends on. The six-hats subset was the starting point; the corrections are listed below the table.

| Phase | Stories | Thread |
|---|---|---|
| 01 | 10, 11, 12, 13, 14, 40 (each keeps story 7: Fansly and Fanvue rows pass unchanged) | MYM Manager |
| 03 | 1-23, 24 (the new `service/session_dead.py` class only, imported by no existing Relay module) | MYM Relay + API |
| 04 | 1-16, 17 (`events()` side only), 18-25 | MYM Relay + API |

Left out, with the reason:
- **Phase 01, stories 1-7 and 39:** these wait for the Fanvue rig to merge. Story 39 uses the adopted `out_routes` field.
- **Phase 01, stories 8-9 and 22-30:** these wait for the Fanvue thread's three new fields. Stories 22 and 23 are also `[certified]` now.
- **Phase 03, stories 24b and 25-28:** these are `[deferred]` (the Typed session death ticket).
  - 24b edits `account_health`.
  - 25 turns a missing Fansly session into a dead one (live Fansly behaviour).
  - 26 edits `server`.
  - 27 runs the probe identity check on Fansly.
  - 28 changes the Fansly notice text.
- **Phase 03, story 43:** cut, together with the `mym_probe.py` CLI.
- **Phase 03, stories 29-42:** these are `[logged-in]` or `[certified]`, or were answered by ticket 08.
- **Phase 04, story 17b:** this is `[deferred]`, because the ws pump catch edits `server.py`.
- **Phase 04, story 26 and later:** these are `[logged-in]` or `[certified]`.
- **Phase 02 and Phase 05:** they have no `[pre-login]` story. Cluster A of Phase 05 stays `[logged-in]` by coordinator decision 8.
- **Evidence-free but labelled `[logged-in]`:** Phase 02 stories 14 and 15 (two site-neutral rig fixes). They are left out because of their label.

## Adversary

The counts below are the accept, partial and reject lines in each spec's `## Review` before `### Six hats`. In specs 03, 04 and 05, every needs-human item was resolved by a coordinator measurement on the creator rig :9263 on 2026-11-30 (ticket 08, the Creator credential section).

- **Phase 01** — codex (`codex exec --sandbox read-only`, high), blind and draft calls. 14 accept, 8 partial, 5 reject. needs-human: none.
- **Phase 02** — codex (gpt-6.2-sol, high), blind and draft calls. 12 accept, 12 partial, 3 reject. needs-human: none.
- **Phase 03** — codex (gpt-6.2-sol, high), blind and draft calls. 13 accept, 7 partial, 4 reject. needs-human: N1, the build order of the Cognito code. **Resolved:** the credential is Amplify cookies plus Bearer, and ADR-0082 holds.
- **Phase 04** — codex (`codex exec`, high), blind and draft calls. 16 accept, 6 partial, 1 reject. needs-human: the stream auth (C1). **Resolved:** the stream opens with Bearer (200 with it, 403 without).
- **Phase 05** — codex (`codex exec`, high), blind and draft calls. 17 accept, 3 partial, 4 reject. needs-human: the creator auth contract. **Resolved:** the measured cookie store; there is no `mym_access_token`.
- No adversary has re-read the specs since this review rewrote them. Step 4b's Fable gate is the next independent read.

## Six hats

Labels: W White, R Red, K Black, Y Yellow, G Green, B Blue.

Lines added under `### Six hats` in each spec's Review:

| Spec | Bullets | Accept | Partial | Reject |
|---|---|---|---|---|
| Phase 01 | W1, W2, Y2 | 3 | 0 | 0 |
| Phase 02 | W1, K2, G2c | 3 | 0 | 0 |
| Phase 03 | W1, W2, W3, R2, K1, Y1, G2a, G2b, B3 | 7 | 2 | 0 |
| Phase 04 | W1, W2, W3/K3, K2, G2c, Y1, Y3, B3 | 7 | 1 | 0 |
| Phase 05 | W3, R3, K2, K3, G2d, G3, Y1, Y3 | 4 | 4 | 0 |

The bullets about the whole set:

- **W1, certification is the real gate (set part): accept.** All five specs now use the three tiers. The tier changes:
  - Phase 04: stories 27-34 and 36-46 are now `[certified]`.
  - Phase 03: stories 37, 38 and 41 are now `[certified]`.
  - Phase 01: story 19's chat-row half and stories 22-23 are now `[certified]`.
  - Phase 02: the capture stories (pass A) are now `[certified]`. Every gate audit needs a thread, so pass A cannot run earlier.
  - Phase 05: its tier line notes that registration waits on Phase 04's `[certified]` stories.
- **W2, nobody lists the pre-login subset (set part): partial.** The list is the Now section above. It is narrower than the six-hats subset: Phase 03 stories 24b and 25-28 and Phase 04 story 17b are deferred, and Phase 03 story 43 is cut.
- **R1, about 250 stories and almost none run today: accept.** The specs were organised by recipe step, but the work is gated by certification. Now and the tiers make that gate visible.
- **K2, the two threads have no clean split (set part): accept.** The Relay + API thread owns Phases 03, 04 and 05; the Manager thread owns 01 and 02. The handoffs are in Workstreams above.
- **G1, three tiers and a `certificationStatus` poll: accept.** The tiers are applied everywhere. The poll is a coordinator task, not a product story (see Not yet specified).
- **B1, the owner submits ID and selfie now: accept, updated by measurement.** Only ID / Passport is still missing (certification checklist, 2026-11-30 21:5x). It is first under Needs the human.
- **B2, patch the gaps before launching the threads: accept.** Every gap is patched:
  - the Now list;
  - the Phase 04 tier labels;
  - Phase 02 and Phase 05 now agree on their dependency;
  - the id-width migration now belongs to Phase 04 story 50;
  - the AE-egress refresh check now belongs to Phase 05 story 53;
  - ADR-0082 is refreshed in place. It records the measured Bearer on both hosts, refresh without rotation, the JS-readable Amplify cookies and the fan's separate credential. Its lock wording is now "per-account lock in the session module".

## Cut (YAGNI)

- **The `mym_probe.py` CLI** (`sitting`, `omit`, `refresh`) and its subprocess test: Phase 03 stories 29-34 and 43. Ticket 08 already measured items 1-3, 6 and 7 by hand, and items 4-5 are measured by hand at `[certified]`.
- **The header-omission pass** (Phase 03 story 33). The builder sends the creator app's own header set.
- **Phase 04 story 48**, folded into the `[certified]` relabel.
- **The D-mcp hold on registration** (Phase 05, G3). MCP is certified-only and has no known host (ticket 08 item 6). ADR-0081's web Shim stands, and the Backend seam allows a later swap.
- **Phase 05 story 23's `mym_access_token` and localStorage branch.** Neither exists (measured).
- **Phase 02's own Shim identity method.** It moved to Phase 04 story 49; Phase 02 consumes it.
- Earlier cuts are unchanged in each spec's Out of Scope.

## Not yet specified

- **Coordinator:** re-check `/creators/me` `certificationStatus` (today `npc_complete`, ticket 08 item 1) after the owner's ID upload. The `[certified]` tier starts when it flips. This is a coordinator task, not a product story.
- **The Typed session death ticket** is specified as stories (Phase 03 stories 24b and 25-28, Phase 04 story 17b), but no ticket file exists yet. Step 4 cuts it and marks it "deferred until MYM registers (Phase 05)".
- **Ticket 08's nine answer lines** are in Phase 03's Implementation Decisions, not in ticket 08 itself, because this run may not edit ticket 08. The coordinator may copy them over.
- **`refreshed_token_both_hosts` is half open.** The refreshed token has not yet been tried on one `styx` GET. This is one `[logged-in]` GET by hand (Phase 03 story 34).
- **The fan, chat, message and media id types** stay unknown until a first chat (Phase 03 story 38, Phase 04 story 29). Phase 04 story 50's migration is conditional on them.
- **Whether privacy.com.br's `money` module is on main** was not checked against that thread. Phase 05's ASSUMPTION covers both cases.

## Open questions

Every ASSUMPTION in the specs and in ADRs 0081-0083, sharpest first. Each line names what falls if it is wrong.

1. **ADR-0082:** Cognito accepts a refresh from AE's egress. If wrong: Relay-side refresh fails on AE, refresh moves into a long-lived Browserbase session, issues 04/05 reopen, and Phase 03 stories 7-12 are re-decided.
2. **04:** the stream carries `message.created` account-wide. If wrong: the Chat-list resync becomes the only source, and its 60 s cadence and budget are re-decided.
3. **04:** no request `MymLive` sends marks a chat read. If wrong: read receipts reach fans, that request halts, and D-live reopens.
4. **04:** chat id equals fan id. If wrong: the Shim needs a mapping, and `MymLive`'s per-fan keying and dedupe change.
5. **05:** each Creator banks one currency. If wrong: currency joins the rollup keys, which needs a migration.
6. **01:** the Fanvue thread owns the three new rig fields. If wrong: MYM adds them itself, and stories 8-9 and 22-30 come off the Fanvue wait.
7. **05:** cluster A adopts privacy.com.br's `money` module if it lands first. If wrong: two money modules, or a rule conflict that goes to the owner before merge.
8. **ADR-0083:** a currency switch leaves old rows in the old currency. If wrong: one fan's lifetime counter mixes currencies.
9. **04:** the thin frame fields are the bundle's (`v`, `type`, `fan`, `from`, `side`, `msg`). If wrong: the one translate function is rewritten from the recorded tail.
10. **05:** MYM media is served without bearer and is not IP-bound. If wrong: the `/img` contract changes, and the fetch needs auth or browser egress.
11. **05:** the revenue lane is a poll, and an SSE money frame only triggers an early tick. If wrong: the revenue source is re-decided.
12. **03:** `Idempotency-Key` is uuid5 of the claim's op id. If wrong: a `send_ops` column and a migration.
13. **03:** `SessionDeadError` is one class in `service/session_dead.py`, imported by `mym`. If wrong: a copy per package, and `account_health`'s `isinstance` misses every copy.
14. **03:** the per-account refresh lock lives in the session module. If wrong: Phase 05 needs pool eviction and refresh under one lock.
15. **05:** the creator app calls `/creators/me` on load. If wrong: the extension makes that GET itself.
16. **05:** the binding cap is ≤US$30 as charged, with a working ceiling of €25. If wrong: the Proof-purchase set changes.
17. **04:** the 30 s degraded resync and the 5-page cap. If wrong (a measured 429 or a lost message): the cadence and the cap are re-tuned.
18. **04:** the 429 cooldown is shared only within one Live connection. If wrong (a 429 from mixed traffic): the cooldown is widened to the Shim.
19. **03:** a failed refresh blocks InitiateAuth for 30 s. If wrong: Cognito throttling, or a need to retry sooner.
20. **03:** a transient Cognito error surfaces as a 503 `MymAPIError`. If wrong: the UI cannot tell a refresh outage apart.
21. **03:** Push lives on `api.mym.fans`. If wrong: capture moves it to styx, with no code change (the host is chosen per call).
22. **03:** Origin and Referer are sent. If wrong: MYM refuses them and they are dropped.
23. **03:** the probe identity check (deferred ticket) runs only for Platforms with a Backend module. If wrong: OnlyFans needs id-type evidence.
24. **04:** the pump catch widens `except SessionDead` (17b). If wrong: the clause goes, if `SessionDeadError` subclasses `of_ws.SessionDead`.
25. **04:** `MymLive` uses Phase 03's header-builder and forced-refresh names. If wrong: it adopts Phase 03's actual names.
26. **04:** `record.py` cannot save a streamed body (evidence blocked). If wrong: a rig change records the stream, and the tail goes.
27. **04:** the Relay capture loop runs `record.py` ungated. If wrong: it needs a gate pass-through for Sandbox writes.
28. **04:** the recipes doc is `mym/RECIPES.md`. If wrong: it moves to the Fanvue thread's convention.
29. **05:** the Creator's currency lives in `meta.json`. If wrong: `/admin/accounts` reads it from the ledger.
30. **05:** the supported codes are USD, EUR, GBP, CAD and AUD. If wrong: a receipt in another currency adds its code and digit count.
31. **05:** a `null` currency renders a bare amount. If wrong: the row's own currency labels it.
32. **05:** the currency is recorded after the first commit. If wrong: a first-row race means `record` re-checks under `_tick_locks`.
33. **05:** the lockout and MFA hooks are optional. If wrong: their regression tests show they change behaviour.
34. **05:** the 501 guard keys on whether the driver module is installed. If wrong: it becomes a registry field.
35. **05:** `free_follow=False` and `list_page=None`. If wrong: capture shows a free follow or a list endpoint.
36. **05:** a paid sub is bought only if it is sellable under the cap. If wrong: the owner adds it anyway.
37. **05:** an all-USD response keeps its scalar totals. If wrong: the scalar goes.
38. **05:** `fmtTotals` orders by amount. If wrong: the owner's preferred order.
39. **05:** the app label is `mym`. If wrong: the owner wants `MYM`.
40. **ADR-0083:** native-minor-unit thresholds are close enough. If wrong: per-currency thresholds.
41. **ADR-0081:** Agency API keys call the same styx API. If wrong: the replacement-Shim branch.
42. **01:** the dry run and the tracer wait for certification. If wrong: the owner waives the unread rule on an empty inbox.
43. **01:** the fan id is the fan JWT `sub`. If wrong: the chat row names the fan by another id.
44. **01:** a chat without an integer count maps read to 0 and unread to 1. If wrong: the rig probe shows a count field.
45. **01:** MYM's On-open fakes reply with a minimal success. If wrong: the SPA breaks on it, or a recorded shape replaces it.
46. **01:** the reader seam ships post-login. If wrong: the Fanvue thread needs it earlier.
47. **01:** the required list is a literal tuple. If wrong: the owner gives a list.
48. **01:** the placeholder labels stay Fansly's. If wrong: Phase 02 needs MYM names.
49. **01:** no legacy page in the tracer. If wrong: the owner wants one.
50. **01:** `link_pages` is settings and studio. If wrong: the link harvest finds another hub.
51. **01:** the bundle hash is one regex alternation. If wrong: a third site needs a Site field.
52. **01:** docs go to `docs/mym-mirror-routes.md`. If wrong: Phase 02 adopts a per-site file.
53. **01:** Fanvue keeps today's On-open table. If wrong: the Fanvue thread changes it.
54. **02:** publish waits for a complete manifest. If wrong: the owner wants a partial mirror, and certification-only rows become optional.
55. **02:** the legacy pages are captured in the same sitting. If wrong: SPA-only first, and 19 rows become optional.
56. **02:** the per-Platform sibling modules. If wrong: Fanvue lands a shared set, and MYM becomes a config.
57. **02:** the verify-app identity comes from a browser fixture. If wrong: the read goes through the Relay.
58. **02:** the UI is captured in English. If wrong: the owner wants MYM's French UI.
59. **02:** MYM's own nav order. If wrong: an Infloww MYM menu capture.
60. **02:** Studio sits behind collections and payouts sit under settings. If wrong: payouts gets its own nav child.
61. **02:** the frame stays light in dark mode. If wrong: the owner wants a synthesized dark copy.
62. **02:** phone rows are captured only with a viewport verb. If wrong: the screenshots need a rig verb.
63. **02:** the Inert list gains a `platform-disabled` kind. If wrong: it reads as `not-mirrored`.
64. **02:** no purchase in this Phase. If wrong: the owner allows one earlier.
65. **02:** passive States get no opener wire. If wrong: Tracer facts name an opener.
66. **02:** the Mock stack runs on port 3093. If wrong: a port clash.

## Needs the human

- **Owner:** upload the ID / Passport at `creators.mym.fans/app/certification`. This is the critical path for every `[certified]` story. Personal info, the selfie with ID and 3 posts are already done (measured 2026-11-30 21:5x), and MYM reviews within 48 h.
- **Owner:** decide when to give the AE go. Phase 05 story 53, the AE-egress refresh, runs only then; it is needs-human for its timing only. Live registration also waits for AE (plan).
- **Owner:** the Font Awesome 6.5.2 Free licence (Phase 02 story 30, owner question 4). The icons stay hidden until it is answered.
- **Owner:** read MYM's terms before any non-sandbox Creator links (ADR-0081, Phase 05 Depends on).
- **Owner, at the revenue step only:** Proof purchases of ≤US$30, with the card given through `request_secret` (Phase 05 story 38). For `remote_login_mym` proof runs, the SMS codes also come through `request_secret` (Phase 05 story 51).
- **Coordinator:** hand the three rig field shapes (thread path, On-open table, reader table) to the Fanvue thread (Phase 01). If the owner lets the MYM thread add them instead, open question 6 flips.
