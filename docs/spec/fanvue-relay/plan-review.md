# Fanvue relay: plan review

Specs: `phase-01-connection-and-read-surface.md`, `phase-02-inbound-and-writes.md`, `phase-03-app-capabilities.md`, `phase-04-revenue.md`. Plan: `.scratch/fanvue-relay/map.md`. Owner rule: worktree-only, local branch `feat/fanvue-relay`, no PRs, merges, deploys or pushes.

## Workstreams

| Wave | Phase | Spec | Depends on |
|---|---|---|---|
| 1 | 01 step 1: isolation, registry, alias map, read Shim, fake, `verify-app --fanvue` → ping #1 "fake-backed read surface" | phase-01 (Build order 1) | branch base |
| 1 | 01 step 2: consent, grant, backup exclusion, permissions, owner hand steps → ping #2 "real read surface on the sandbox creator" | phase-01 (Build order 2) | 01 step 1 |
| 2 | 02 Inbound + writes | phase-02 | 01 |
| 2 | 03 App Capabilities | phase-03 | 01 (02 soft: Drift test re-run after 02's markers) |
| 3 | 04 Revenue | phase-04 | 01, 02, 03 |

## Adversary

- phase-01: codex (blind + draft), 18 accepted / 10 partial / 3 rejected. Needs-human: owner creates the laptop dev app and consents (story 58).
- phase-02: codex (blind + draft), 19 accepted / 7 partial / 0 rejected. Needs-human: Manager thread releases the sandbox chat; sandbox Fan + one-Fan list; per-method live-check sessions.
- phase-03: codex (blind + draft), 17 accepted / 11 partial / 6 rejected. Needs-human: none.
- phase-04: codex (blind + draft), 14 accepted / 7 partial / 3 rejected. Needs-human: Proof purchases (≤ $30) with a card via `request_secret`.

## Six hats

Spec-level bullets are reconciled in each spec's `## Review` ("Six-hats (plan review, 2026-12-01)"). Index:

- White price pin → accept (phase-02, phase-04). White REFERRALS → accept (phase-02 no change, phase-04). White `fanvue_ids` → partial (phase-01, phase-02). White drift "every"→"any" → accept (phase-03; ADR-0054:5 and CONTEXT "Drift test" amended). White recipes doc → accept (phase-01, phase-04). White id-width row → accept (phase-01). White CONTEXT 1547/1565 → accept (CONTEXT edited: 1547 cites the reversal, 1565 says native sends arrive untagged).
- Red P01 too big → partial (phase-01). Red webhook/handoff → partial (phase-02). Red banner → partial (phase-03).
- Black dead-grant shape → accept (phase-01, phase-03). Black duplicates → accept (phase-01, phase-02, phase-03). Black story 11 breaks PURCHASE_LINKAGE → accept (phase-02, phase-04). Black unowned export → partial (phase-01, phase-02).
- Green split → partial (phase-01). Green defer receiver/handoff/table/vault folders → partial (phase-02). Green P03 alongside P02 → accept (phase-03).
- Blue 1 → accept (phase-02, `fanvue_ids` export placed in phase-01). Blue 2 → accept (phase-01, ADR/CONTEXT). Blue 3 → accept (phase-01 Build order).

Set-level bullets:

- Black owner-path stalls (every lift waits on the Manager releasing the sandbox chat; until then AI kinds read `gated:platform_lacks:send_message`). **accept as fact, no spec change**: phase-02 story 31 already orders it, ping #1 and ping #2 do not wait on it, and everything automated runs on the fake. Listed under Needs the human.
- Yellow security fix first. **accept, no change**: the UUID isolation fix is Build order step 1's first item.
- Yellow all checks run on the fake. **accept, no change**: only the hand steps and live checks need Fanvue.
- Yellow AI matches OF via the shared chain. **accept, no change**: phase-02 story 36.
- Yellow money has one writer. **accept, no change**: Earnings feed only; webhook money deliveries wake the tick.
- Green "run P03 before or alongside P02" as an ordering of the set. **accept**: Workstreams wave 2.
- Blue 3 "Fable gate, then the P01 tracer bullet". **accept**: the Fable plan check is the coordinator's next step, before any ticket; the tracer bullet ends at ping #1.

## Cut (YAGNI)

- Fanvue web route, `remote_login_fanvue`, capture route, extension hosts: barred by Fanvue API policy §5.1.10 (ADR-0085).
- Live webhook registration, the AE Fanvue app and redirect, per-subscription secrets, the live payment `data.id` = `transactionOrderId` check: AE is out (owner: local branch only).
- Webhook handoff (overlap, reconcile, 5 min tick, state machine): cannot be exercised before AE registration (rung 5).
- PRs, merges, deploys and public-sync: owner.
- Agency-member grants, Fanvue Cell admission, Cell/fleet UUID routing (07 site 2), Cell move of `fanvue_ids`: the fleet refuses Fanvue in Release 1.
- A `fanvue_ids` prune path: Creator delete prunes no Creator table today (`service/accounts.py:311`).
- Fanvue-specific AI: `ai` Capability, `ai_messaging` Lack, `ai_authorised_at`, attestation, disclosure wording, provider limits, `ai_honest`, "end turn on newer outbound": owner reversal (all AI as on OF).
- New AI revenue paths: `full_ai_revenue` already reads the shared ledger.
- `fanvue_native:<type>` tagging: it only served the dropped AI turn-ending item.
- Explicit mass recipients, mass buyers, smart-list mass, scheduled mass, tagged users, locked text, follow/unfollow: Lacks per ticket 04; each lift is its own ADR or W session.
- `create_post`, `delete_post`, auto_posts, auto_stories, s4s_post and story writes: need an audience-proof ADR; stories are not in the plan's write list.
- A hold on a single DM whose response was lost: OF and Fansly have none outside Cells.
- Banking checkout-link, fan-experience, media-link, App Store, referral, affiliate, giveaway, app revenue share, earnings deductions: each needs its own Proof purchase or is not fan spend (ADR-0089).
- `earningsDeduction` applied to `net_cents`: no proof shows the pair.
- A refund or chargeback Proof purchase: no creator refund call; tested on docs-shape rows.
- A Seen counter UI, `on_inbound_tip` from the lane, persisted window state or orphan holds, honouring the admin run `mode`, agency insights as a money source: house surfaces already cover them or upsert makes them unnecessary.
- A per-run skip-reason view, per-branch greying, operation-level mass gating, per-method greying: one Capability is one control; the Relay refuses branches before effects.
- Rewriting Fansly's Shim reason strings and `lifecycleRefusal` copy: pinned by Fansly tests; ticket 11 §6 names neither.
- A Relay-served Capability catalog: rejected by ADR-0054.
- The Fanvue Manager UI: the Manager thread owns it.

## Not yet specified

- The Fanvue Unread source trap row in `docs/platform-recipe.md`: phase-02's G7 capture (does a Creator reply flip `isRead`) would answer it; no phase writes the row.
- Native skip for `first_message_reply` (Fanvue's native first reply vs wcfi, autoreply, Full AI first turn): a Fan can get both until it is specified.
- NEAR_SCHEDULE_MEDIA, HISTORY_UNREAD_GATE and SHARED_REFRESH lifts: ticket 04 names only "a W read first".
- The Webhook handoff: deferred to AE registration.
- The audience-proof ADR for posts and stories; the explicit-mass-recipients lift.
- Agency-member grants and Fanvue Cell admission (05 §5 phase 2).
- A mixed-load trace with P3 revenue in it: phase-02's Admission trace pins P0/P1/P2 and typing; the 70/60/40/30 shares under phase-04's earnings walk are pinned by no trace.
- A Creator-data purge (if one is built, `fanvue_ids` joins it).
- Fansly's exposure in `relink_orphan_ppvs` (phase-04 flags it, changes only Fanvue).
- A phone-readable grey reason: `disabled` + `title` is invisible on phone.

## Open questions

Sharpest first; each ASSUMPTION with what falls if it is wrong.

1. AI on Fanvue with no §4.3.2 duties is acceptable (owner reversal, phase-01 policy note, phase-03 rung-2 relay). Wrong → the single Fanvue app serving every Creator is at risk; phase-02 story 36/37 and phase-03 AI rows reverse.
2. The sandbox Creator can consent to its own app (phase-01). Wrong → ping #2 stalls; a second test creator becomes a hand step.
3. Proof purchases fit under $30 (phase-04). Wrong → optional post items drop, resubscribe waits; RETURN_DETECTION stays set.
4. Fanvue's signed media URLs load with no bearer (phase-01). Wrong → every media read 401s; the `/img` path needs the grant.
5. Message paging with `sentBefore` + `receivedBefore` at X+1 ms keeps tied timestamps (phase-01). Wrong (date granularity) → the pad widens; until fixed, messages repeat or drop at page edges.
6. `send_message`'s alias minted from Relay send time matches the poller's (phase-02). Wrong → our sends show twice; the poller adopts the send's alias by uuid.
7. The outbound Echo carries the offer `price` (phase-04, phase-02 story 11). Wrong → PURCHASE_LINKAGE links `price_cents` from earnings gross instead.
8. A renewal with no `experienceUuid` banks only on a positive join (phase-04). Wrong field → renewals sit `renewal:untied` until the backfill re-run.
9. Fanvue refusals use `{detail: {error, message}}` (phase-01, phase-03). Wrong → both Phases read the flat `error` field.
10. One sale is reversed at most once (phase-04). Wrong → a second reversal is counted but not applied; lifetime spend overstated.
11. A by-id earnings request with no date bounds returns any age (phase-04). Wrong → parent fetch adds `startDate` at 90 d; older parents stay orphans.
12. Payment webhook `data.id` = `transactionOrderId` (phase-04). Wrong → wake hint misses, one by-id read each (`wake:miss`).
13. Every automation kind refused by `open_kinds` + `platform_lacks:unproven_kind` (phase-01). Wrong (per-method lifts) → the field is dropped.
14. P1 gets room from its 60 share plus idle P2/P3, no P0 borrowing (phase-01) and typing is try-admit with a 20-point floor (phase-02). Wrong → the mixed-load trace fails; numbers retune.
15. Earnings walk: 5 requests × 50 rows split ≤1/≤2/rest (phase-04). Wrong → busy windows starve old pending rows; the trace retunes.
16. Phase 03 runs alongside Phase 02 (phase-03). Wrong (marker reasons renamed) → the parity fixture is rewritten twice; Phase 03 waits.
17. Phase 01 stays one spec with two pings (phase-01). Wrong (step 1 needs consent code) → step 2 becomes its own Phase.
18. Webhook handoff deferred; poller stays 10 s / 30 s idle (phase-02). Wrong → poller spends P2 share webhooks could save until AE.
19. Hooks fire once per uuid via a per-Creator emitted set (phase-02). Wrong → a second `on_inbound_message`; hooks gate on a new row for every Platform.
20. The poller proves commit by looking up last tick's uuids (phase-02). Wrong (too costly) → Fanvue moves to a commit-acknowledged pump path.
21. Strict mode writes the Echo row while a send is in flight (phase-02). Wrong → webhook apply waits for the send to settle.
22. An unreadable native-trigger list skips our send; no trial marker → `new_free_trial` skips every welcome (phase-02). Wrong (owner prefers OF behaviour) → Fans may get two messages instead of none.
23. A batch uses the oldest cursor among its chats (phase-02). Wrong → P2 overflows; chats group by cursor age.
24. A mass-send 409 is uncertain via a Shim error (phase-02). Wrong (another Platform's 409 means in-progress too) → tripwire rule changes for all.
25. `confirms_empty_active_roster` flips only after a clean empty W read (phase-04). Wrong → LAPSE/RETURN stay set.
26. Mount revalidate `refresh=true` without `X-Priority` runs at P3 (phase-01). Wrong (a user click lacks the header) → the app sends `X-Priority: user` on Refresh.
27. Isolation scans UUID-shaped segments (phase-01). Wrong (a non-account UUID segment) → a route matcher is needed.
28. Non-message aliases share one per-account counter with `UNIQUE(account_id, alias)` (phase-01). Wrong (a caller resolves without the account) → cross-creator collisions.
29. One creator keeps one UUID across consent, relink, webhooks (phase-01). Wrong → relink re-keys a Creator.
30. `fanvue_ids` gets no prune path (phase-01). Wrong (a purge is built) → `fanvue_ids` joins it.
31. The lifecycle notice is static and conditional (phase-03). Wrong (a native-settings read exists) → banner shows only when the trigger is on.
32. A Fanvue automation-kind Capability is kind lacks (phase-03). Wrong (Phase 02 marks it Blocked) → one row moves to unproven.
33. Drift rules grey Fansly stories, delete chat and `mass_message` (phase-03). Wrong (owner wants hidden) → one `CAP_MODE` row each.
34. `like_message` maps only to `like_message`; post edit and auto-post gate on `posts` (phase-03). Wrong → Fansly's working like or composer greys.
35. `ready_made_mass` kinds declared in the app, held by Verdict tables (phase-03). Wrong (import too costly) → app-only, no drift.
36. Reason parity: exact prose for Fanvue, kind only for Fansly (phase-03). Wrong → a Fansly-only string commit.
37. Grey sites use `disabled` + `title` (phase-03). Wrong (phone) → reuse `NotWiredMenuRow`'s click-note.
38. Mixed-scope reasons join with "; " (phase-03). Wrong → copy tweak.
39. Chat cursors in `fanvue_poll_cursors.json` (phase-02). Wrong (a cursor column wanted) → Phase 01's migration adds it.
40. `FANVUE_WEBHOOK_SECRET` is a comma list (phase-02). Wrong → the list is unneeded; the header parse covers rotation.
41. Recorded payloads = documented examples with synthetic UUIDs (phase-02). Wrong → a scrubbed AE delivery joins the fixtures later.
42. Vault folder writes built with upload (phase-02). Wrong (owner wants upload only) → folder methods drop.
43. `events.py` pin and UNREAD_TOTAL/WALL_MEDIA/PROMOTION_TYPE lifts belong to phase-02. Wrong → another Phase claims them.
44. Send callers pass `text` into `send_refusal` for the 5000-char check (phase-02). Wrong → parts without text get their own check.
45. `try_admit(priority, points)` added in phase-02. Wrong → Phase 01's reserve is reused.
46. `cancel_scheduled_mass_message` stays Blocked (phase-02). Wrong → lifts with schedule_mass_message.
47. Window state and woken ids in memory, 90 d backfill per start (phase-04). Wrong (boot crowds P3 > 30 min) → floor persisted on `TransactionScanHistory`.
48. Banking set names Relay kinds; reversal inside `raw_json`; fees NULL; `Shim.transactions` banked kinds only; link retry 90 d; re-stamp idempotent (phase-04). Wrong → a reader needs source names, reversal ids, fee split or unbanked kinds; each is a column or filter change.
49. REFERRALS lifts on a W read of `source=referral` (phase-04). Wrong (owner wants a real reward) → REFERRALS stays set.
50. `relink_orphan_ppvs` skips only Fanvue (phase-04). Wrong → Fansly orphans fixed in the same change.
51. Lift table stays one table in `fansly/FANSLY_PARITY_STATUS.md` (phase-01, phase-04). Wrong → both Phases follow the move.
52. Recipe edit lands in phase-01's separate commit in `docs/platform-recipe.md` (phase-01). Wrong (per-site doc wanted) → section and phase-04 pointers move.
53. Backup exclusion is a code edit to `deploy/ae/ae-backup` (phase-01). Wrong (owner wants the key backed up) → contradicts ADR-0086.
54. Manager page keys follow OF section names; every Fanvue prefix in `READ_ONLY_GRANTS` (phase-01). Wrong → one `PAGE_MAP` edit.
55. Cursor walk ≤ 5 pages before 409; refresh floor 10 s (phase-01). Wrong → app paging hits 409 or Refresh feels stale; numbers change.
56. Laptop redirect `http://127.0.0.1:3000/admin/fanvue/oauth/callback` (phase-01). Wrong port → `FANVUE_REDIRECT_URIS` and the app's list change together.
57. `verify-app --fanvue` passthrough reaches the real Shim on the fake (phase-01). Wrong → Acceptance fails (no fixtures fallback).
58. Background sweeps refuse a Fanvue creator via missing-method refusal (phase-01). Wrong → a crash in the demo stack, fixed in phase-01.
59. Chat media `from_user` creator UUID only (phase-01). Wrong (Manager needs fan media) → phase-02 adds it.
60. `schedules` merges future unpublished posts; tracking links keep `?account_id=` (phase-01). Wrong → Manager reads separate routes.
61. Link lock process-wide; tests are plain scripts (phase-01). Wrong (two processes per accounts dir) → a cross-process lock.

## Needs the human

- phase-01: create the laptop dev app on fanvue.com/dev (API-only, redirect above, scopes), hand the client id + secret through `request_secret`, start the laptop stack and click Connect with Fanvue (story 58, before ping #2).
- phase-02: Manager thread releases the sandbox Creator↔Fan chat; a sandbox Fan following the Creator and a custom list holding only that Fan; one live-check send per method and Branch, then the W reads. Until the release, AI kinds read `gated:platform_lacks:send_message`.
- phase-03: none.
- phase-04: Proof purchases ≤ $30 from the sandbox Fan (card through `request_secret`); optionally a paid post made by hand; waiting for the renewal, auto-renew-off and lapse to fall due.
- Plan: one Fanvue app per stack (the AE app at deploy time); whether AE runs under `OI_CELL_MAP` (the fleet refuses Fanvue in Cells in Release 1).
