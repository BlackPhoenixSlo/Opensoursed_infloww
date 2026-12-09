# Phase 05 — verify-app --fanvue + screenshots

**Objective.** `scripts/verify-app/drive.py up --fanvue` starts the throwaway Northstar Studio stack with a synthetic Fanvue Creator. Every Tracer page can then be driven, shot on desktop and phone in light and dark, passed through a dark first-paint check, and proven to read through the Read surface by a local relay response. No request leaves the machine.

## Problem Statement

After Phases 01–02 the Fanvue Manager renders only in vitest, on the Fixture provider. Nobody has seen a Manager page in the running app: inside the real shell, with the real sign-in, on a phone, in dark mode. Nobody has proof that a page reads the Read surface routes rather than in-app data. verify-app can seed an OnlyFans agency and, with `--fansly`, a Fansly Creator, but it has no Fanvue Creator. Its screenshots are light only, since every browser context pins `chatterly:theme` to light. It has no dark first-paint check: the only one is `scripts/fansly-mirror-check/dark.py`, and it is bound to the Fansly mirror's iframe. The house rule "UI work ends with screenshots plus a side-effect check" cannot be met for this effort.

## Solution

An operator (or the coordinator's proof step) runs `drive.py up --fanvue`. The stack gains a 21st Creator: a made-up Fanvue Creator with a synthetic lowercase UUID account id, `platform: "fanvue"` in its meta, a few synthetic fans, and a few synthetic sales in the temp DB. The browser router answers every OF-shaped Read surface route for that account with synthetic OF-shaped bodies; ids follow the Relay's alias bands. The real local relay answers the `/admin/*` reads it already serves from the temp DB (`/admin/accounts`, `/admin/stats/revenue`). `up` prints the Creator's account id, name and the six Tracer views with their routes and a landmark text to wait for.

The operator opens each view and runs `screenshot --theme light|dark [--phone]` for the four shots. `first-paint <route> --theme dark` checks that no light frame paints before the dark steady state. `reads --account <id>` lists each Read surface GET the page sent, with the answer it got. `api --account <id> <route>` re-reads a local relay route a second way. `of-writes` shows the Manager sent no write. `doctor` shows zero off-host requests: no Fanvue host was contacted. Evidence lands in `.scratch/verify-app/<run>/fanvue/` (gitignored). The PR links it.

## User Stories

1. As the coordinator, I want `drive.py up --fanvue` to start the throwaway stack with a Fanvue Creator, so that I can drive the Fanvue Manager in the running app without a Fanvue account.
2. As the coordinator, I want the Fanvue Creator's identity (account id, display name, username, fan names) to be made up, so that no identity value reaches the evidence, the commits or the public tree.
3. As the coordinator, I want the Fanvue Creator's account id to be a canonical lowercase UUID and every fan, message and media id an int alias in the Relay's bands (fans and other kinds in [1e14, 1e15), messages in [1.5e15, 5e15), all below 2^53), so that the run exercises the id shapes the Relay will serve.
4. As the coordinator, I want the Fanvue Creator listed by the real local relay's `/admin/accounts` with `platform: "fanvue"`, so that the Manager's Creator choice and identity come through the real accounts path.
5. As the coordinator, I want the seed to write the Fanvue Creator's meta and its Platform session file (`fanvue_session.json`, a placeholder with no token), and no OnlyFans session files, so that the account looks like a linked Fanvue Creator and never like an OnlyFans one.
6. As the coordinator, I want every OF-shaped Read surface route answered for the Fanvue Creator by the browser router from synthetic fixtures. The routes are me, chats, messages, chat media, vault lists and media, lists and list users, schedules, mass queue, notifications and count, payouts stats, earnings chart, top spenders, subscribers chart, and tracking links with the `of_available: false` fallback. I want this so that every Tracer page renders real-looking data with no network.
7. As the coordinator, I want the router to answer `501 {"detail": "platform_lacks:<reason>"}` only for a route a read-surface doc lists as a lack, so that a page's greyed or hidden state for a runtime refusal is driven like the Relay's and never guessed from id shape. Today no doc lists one, so the router has no 501 path (cross-spec.md 27).
8. As the coordinator, I want a Read surface read the fixture does not answer to be flagged `matched: false` in `reads`, so that a page reading a route the fixture lacks shows up as a gap and is never passed off as proof.
9. As the coordinator, I want the OnlyFans Creators' fixture answers unchanged under `--fanvue`, so that the Fanvue mode breaks no existing recipe.
10. As the coordinator, I want `--fanvue` and `--fansly` refused together, so that two Platform fixture modes never half-merge.
11. As the coordinator, I want `up` to print a `fanvue` block (account id, creator name, and each Tracer view with route and landmark text), so that scripts and recipes drive the pages without guessing ids.
12. As the coordinator, I want `doctor` to pass under `--fanvue` (21 Creators, zero off-host requests), so that I know the run is worth driving and that no Fanvue host was contacted.
13. As the coordinator, I want `screenshot --theme dark` (desktop) and `screenshot --phone --theme dark` to shoot the current URL in a fresh context with the dark theme, so that each page gets its dark shots without changing the default light shots.
14. As the coordinator, I want `screenshot --theme light` to behave exactly as `screenshot` does today, so that every existing recipe and its evidence stay valid.
15. As the coordinator, I want desktop + phone × light + dark screenshots of all five Tracer pages: home, messages, messages with an open chat, insights, vault and settings account (six views). I want them so that the plan's screenshot rule is met for the Tracer pages.
16. As the coordinator, I want `first-paint <route> --theme dark` to record the page's own frames from navigation to steady state and fail if any frame from the page's first paint on is light (luminance ≥ 0.4) or brighter than the steady state by more than 0.1, so that a light flash before the dark theme applies is caught.
17. As the coordinator, I want `first-paint` to fail when no frame after first paint was captured, so that an empty capture is never a pass.
18. As the coordinator, I want `first-paint` to drive only the local headless Chromium over Playwright's own pipe (no debugging port, no Fanvue page), so that the effort's "no CDP to Fanvue, no CDP ports" rule holds.
19. As the coordinator, I want `reads --account <id>` to list every Read surface GET (`/api/of/v2/*` and `/admin/*`) a page sent for that account, by its `X-Account-Id` header or its `account_id` query. Each row should carry the answer: status, matched, and a body excerpt for fixture answers. I want this so that I can prove which reads each page made and what it got.
20. As the coordinator, I want `reads` without `--account` or `--match` to list exactly what it lists today (chat-list and inbox-bundle reads), so that existing recipes keep their output.
21. As the coordinator, I want `api --account <id> <route>` to send `X-Account-Id`, so that I can re-read a header-scoped Read surface `/admin/*` route as the page does, from the real local relay.
22. As the coordinator, I want the side-effect check to be a real local relay response: `api "/admin/stats/revenue?account_id=<id>&group_by=kind"` sums to the synthetic sales total the seed wrote. `reads` should show the insights page sent a revenue read for the same account. Together they prove that the page's earnings figure came through the Read surface from the temp DB.
23. As the coordinator, I want `db "select id from accounts where id = '<id>'"` to return the Fanvue Creator's row, so that the seed's DB side is readable a second way.
24. As the coordinator, I want `of-writes` to hold no request carrying the Fanvue Creator's account after driving every Tracer view, so that the read-only rule is proven on the real path.
25. As the coordinator, I want all Fanvue evidence under `.scratch/verify-app/<run>/fanvue/` (gitignored), named `<view>-<desktop|phone>-<light|dark>.png` plus `<view>-first-paint-dark.json`, so that the PR can link a predictable set.
26. As a later agent, I want a `fanvue-manager.md` feature recipe in the verify-app feature map, with a row in its table and the new flags in SKILL.md, so that the Fanvue mode is found and driven the documented way.
27. As a later agent, I want the Fanvue fixture, the seed's per-Platform session-file choice and the paint verdict covered by one pytest file run by `scripts/run-tests.sh`, so that a change that breaks them fails before any live drive.
28. As the owner, I want every stack process at `nice -n 10`, as `up` already starts them, so that the laptop stays usable.
29. As the owner, I want the PR to link the screenshots and the side-effect output and to label each claim measured or inferred. I also want the coordinator told when it merges, so that I can judge the pages without running anything.

## Implementation Decisions

- **Owns.**
  - The new demo-shots module `fanvue_wren` (the synthetic Fanvue Creator, Wren Hollis): constants, dataset addition, fixture subclass, lacks table.
  - `seed` (the per-Platform session-file choice).
  - The demo-shots `capture.Router` (an answer hook, status-carrying answers).
  - `scripts/verify-app/drive.py` (`up --fanvue`, `screenshot --theme`, `first-paint`, `reads --account`, `api --account`, the `fanvue` block, the pure paint verdict).
  - The verify-app skill docs (SKILL.md, the features README table row, the new `features/fanvue-manager.md`).
  - The new pytest file `scripts/tests/test_verify_app_fanvue.py` and its line in `scripts/run-tests.sh`.
  - No app code, no `service/` code, no migration.
- **Interfaces.**
  - `fanvue_wren`:
    - `ACCOUNT` (a synthetic canonical lowercase UUID), `NAME`, `USERNAME`, `FANS` (alias ints), `SALES` and `SALES_TOTAL_CENTS`, `VIEWS` (view name → route + landmark text).
    - No `LACKS` table until a read-surface doc lists a lack (cross-spec.md 27).
    - `add(d)`: appends the Creator with `platform: "fanvue"`, its fans, active subs and sales in the dataset's own shapes, so the existing seed writes their rows.
    - `FanvueFixtures(Fixtures)`: `answer()` serves the Read surface routes for `ACCOUNT` and defers to the base for every other account. It pre-fills the Creator's chat list as `FanslyFixtures` does, so roster counts work.
  - `seed`: a pure `session_files(creator) -> {filename: text}` used by the account writer. OnlyFans gives `session_demo.json` + `latest.json`, Fansly gives `fansly_session.json`, Fanvue gives `fanvue_session.json` as `{}`.
  - `capture.Router`:
    - A placeholder-TLD host (`*.example`, the samples' media hosts) is served a local asset by `asset_file`, as `demo-assets.invalid` is.
    - The router takes an optional `on_answer(request, status, body | None, matched)` callback, called for every relay-bound `/api` or `/admin` request it answers or passes through. `matched` is false only for an `/api` path the fixture left unanswered (today's `unmatched` list). A pass-through gives `status` and `body` as None. demo-shots `capture` keeps no callback, so its behaviour is unchanged.
  - `drive.py`:
    - `up --fanvue` (mutually exclusive with `--fansly`). Sets `VERIFY_APP_FANVUE=1` for the daemon and adds `"fanvue": {"account", "creator", "views": {view: {"route", "wait"}}}` to `up`'s output and the run state.
    - `screenshot --theme light|dark` (default light). Dark opens a fresh context with the same session, viewport (desktop or `--phone`), dark theme storage and dark `color_scheme`, then navigates to the current URL as `--phone` does today.
    - `first-paint ROUTE --theme dark|light [--path F.json]`: a fresh desktop context; CDP screencast through `context.new_cdp_session`. Only frames at or after the document's `first-paint` paint-timing entry count. Writes and prints `{frames, considered, min, max, steady, verdict}` and exits 1 on fail.
    - `reads --account ID [--match S] [--last N]`. Each row adds `answer: {status, matched, body}` (body excerpt ≤ 2000 chars; fixture answers only).
    - `api --account ID ROUTE` adds the `X-Account-Id` header.
    - The pure top-level `paint_verdict(theme, lums, steady) -> (ok, reason)` with dark.py's thresholds (LIGHT 0.4, FLASH 0.1).
- **Schema.** None. No table or column changes. The seed writes existing tables (`accounts`, `user_accounts`, `fans`, `transactions`) through the existing writers.
- **Contracts.**
  - The Read surface as decided by Relay ticket 12 (`.scratch/fanvue-manager-ui/relay-read-surface.md`):
    - Typed `/api/of/v2/*` and `/admin/*` routes with `X-Account-Id = <creator uuid>`, with OF-shaped bodies.
    - `501 platform_lacks:<reason>` for a lack. Fan, message and media ids are aliases; only the Creator's own id is a UUID.
  - Fixture bodies follow today's OF response shapes as the app's hooks and `app/lib` parse them (the shapes the base `Fixtures` already serves for chats, messages, vault, notifications and me). They copy no Fanvue JSON.
  - `drive.py` keeps its one-JSON-object-per-command output and `log.jsonl` contract.
- **Where the reads are answered.** `/api/of/v2/*` reads never reach the relay in a verify-app run (`capture.Router` fulfills every relay-bound `/api` path from fixtures, measured: `scripts/demo-shots/capture.py` `Router.handle`). So the Fanvue Creator's OF-shaped reads are fixture-answered in the browser, the same boundary `--fansly` uses for Nova (rung 3). `/admin/*` paths the fixture does not answer pass through to the real local relay over the temp DB. That is why the side-effect check is `/admin/stats/revenue`: a real relay response over seeded rows, not a fixture echo.
- **No relay-side Fanvue stub.** There is no `FanvueShimClient` or Fanvue Platform row in this tree (measured: `grep -rli fanvue service` is empty). A meta platform `fanvue` resolves to `UnknownPlatform`, which the pump and senders skip with `platform_unknown:` (`service/platforms.py` `get`, `service/server.py:960`, measured). The relay also refuses every off-host socket (`relay_guarded`). So `up --fanvue` installs nothing relay-side.
- **Tracer views and landmarks.** home, messages, chat (messages with the open chat), insights, vault, settings-account, at `/fanvue-manager/<in-scope route>?creator=<ACCOUNT>`. The open chat is `/fanvue-manager/messages?chat=<fan alias>&creator=<ACCOUNT>`. Each view's landmark is fixture text the page must show: the Creator name, a fan name, the chat's last message, a vault folder name.
- **Theme.** The app paints dark unless `chatterly:theme` is `light` (measured: `app/app/layout.tsx` THEME_BOOT_SCRIPT). The dark context's init script stores `dark` in that key, and the light one keeps today's `light`.
- **Screenshots.** Desktop 1280×800 and phone 390×844 as today. The six views × two viewports × two themes make 24 PNGs per run, plus six first-paint JSONs.
- **Read-only.** Nothing in this Phase sends a write. The only write proof is the absence check on `of-writes` for the Fanvue account.

## Testing Decisions

One pytest file, `scripts/tests/test_verify_app_fanvue.py`, registered on the scripts line of `scripts/run-tests.sh` (house: explicit file list, measured lines 32–33). It loads `scripts/demo-shots` on `sys.path` as the daemon does, and loads `drive.py` by file path. It covers only external behaviour:

- `FanvueFixtures.answer`, as a table over every Read surface OF-shaped route plus tracking links, GET, `ACCOUNT`, gives a non-None body.
- Id rules, walked over every answered body:
  - the account id equals `str(uuid.UUID(ACCOUNT))`;
  - every fan, message and media `id` is an int in its band and below 2^53;
  - no UUID string sits in any `id` field except the Creator's own.
- A non-GET for `ACCOUNT` gives None. No route gives 501 (no listed lack, cross-spec.md 27). An unknown `/api/of/v2/...` path or a list id not in the samples gives None.
- An OnlyFans Creator's `/api/of/v2/chats` answer under `FanvueFixtures` equals the one under the base `Fixtures`.
- `add(d)` leaves `SALES_TOTAL_CENTS` equal to the sum of the dataset's transactions for `ACCOUNT`.
- `seed.session_files` as a table: OnlyFans, Fansly and Fanvue each give their file set.
- `drive.py paint_verdict` as a table:
  - all-dark frames pass;
  - one frame ≥ 0.4 fails dark;
  - one frame above steady + 0.1 fails dark;
  - one frame below steady − 0.1 fails light;
  - no frames fails.
- `drive.py up --fansly --fanvue` exits 2 (argparse) without creating a run directory.

The live drive (Acceptance below) is the coordinator's proof step, not a test.

Prior art:
- `scripts/fansly-mirror-check/test_clickall.py` and `test_closers.py` (pytest at the pure parts of a Playwright check);
- `scripts/tests/test_laptop_guards.py` (scripts/tests house style);
- `scripts/fansly-mirror-check/dark.py` (the screencast luminance check this generalises);
- `scripts/demo-shots/fansly_nova.py` (per-Platform verify-app Creator).

## Acceptance

```sh
set -euo pipefail
# prereq in a worktree: ln -s <main checkout>/venv venv; cp -cR <main checkout>/app/node_modules app/
nice -n 10 venv/bin/python -m pytest -q scripts/verify-app/test_verify_app_fanvue.py
grep -q 'test_verify_app_fanvue.py' scripts/run-tests.sh
venv/bin/python scripts/comment_budget.py --check
grep -q 'fanvue-manager.md' .claude/skills/verify-app/features/README.md
grep -q -- '--fanvue' .claude/skills/verify-app/SKILL.md
test "$(grep -c '^## ' .claude/skills/verify-app/features/fanvue-manager.md)" -eq 4
rc=0; venv/bin/python scripts/verify-app/drive.py up --fansly --fanvue 2>/dev/null || rc=$?; test "$rc" -eq 2

# live drive (coordinator's proof step; ~5-10 min, local only)
D=scripts/verify-app/drive.py
UP=$($D up --fanvue)
export VERIFY_APP_RUN=$(jq -r .run <<<"$UP")
FV=$(jq -r .fanvue.account <<<"$UP")
trap '$D down >/dev/null || true' EXIT
$D doctor | jq -e '.ok and .checks.offhost_aborted == 0 and .checks.seeded_creators == 21' >/dev/null
while IFS=$'\t' read -r view route wait; do
  before=$($D reads --account "$FV" --last 1000 | jq .count)
  $D goto "$route" >/dev/null
  $D wait --text "$wait" --timeout 180 >/dev/null
  for theme in light dark; do
    $D screenshot --theme "$theme" --path "fanvue/$view-desktop-$theme.png" >/dev/null
    $D screenshot --phone --theme "$theme" --text "$wait" --path "fanvue/$view-phone-$theme.png" >/dev/null
  done
  $D first-paint "$route" --theme dark --path "fanvue/$view-first-paint-dark.json" | jq -e '.ok' >/dev/null
  $D reads --account "$FV" --last 1000 \
    | jq -e --argjson b "$before" '.count > $b and all(.reads[]; .answer.matched != false)' >/dev/null
done < <(jq -r '.fanvue.views | to_entries[] | [.key, .value.route, .value.wait] | @tsv' <<<"$UP")
EV=$(jq -r .evidence <<<"$UP")
test "$(ls "$EV"/fanvue/*.png | wc -l | tr -d ' ')" -eq 24
# side effect: the page read revenue through the Read surface; the local relay answers it from the seeded rows
$D reads --account "$FV" --match admin/stats/revenue | jq -e '.count > 0' >/dev/null
WANT=$(venv/bin/python -c 'import sys; sys.path[:0] = ["scripts/demo-shots", "scripts/verify-app"]; import fanvue_creator as w; print(w.SALES_TOTAL_CENTS)')
$D api --account "$FV" "/admin/stats/revenue?account_id=$FV&group_by=kind" \
  | jq -e --argjson want "$WANT" '.ok and ([.body.rows[].total_cents] | add) == $want' | tee "$EV/fanvue/side-effect-revenue.json"
$D api /admin/accounts | jq -e --arg fv "$FV" 'any(.body.accounts[]; .id == $fv and .platform == "fanvue")' >/dev/null
$D db "select id from accounts where id = '$FV'" | jq -e '.count == 1' >/dev/null
$D of-writes --last 1000 | jq -e --arg fv "$FV" '[.writes[] | select(.account == $fv)] | length == 0' >/dev/null
$D doctor | jq -e '.checks.offhost_aborted == 0' >/dev/null
$D down | jq -e '.ok' >/dev/null
trap - EXIT
git diff --quiet -- app/tsconfig.json app/next-env.d.ts
# manual: owner opens the 24 PNGs linked in the PR and judges the pages
```

## Depends on

- **Phase 01 — Read surface + Control table.** Provides the typed `FanvueReads` and its implementation over the Read surface routes (`relay.get` / `mirrorQuery` with `X-Account-Id`), used by the running app. The Fixture provider stays vitest-only.
- **Phase 02 — Shell, route, nav, flag, identity, theme + Tracer pages.** Provides:
  - `/fanvue-manager/*` with the five Tracer pages and the `fanvue_manager` flag on;
  - identity from `/users/me`;
  - the Creator choice for a `platform: "fanvue"` account (no `fanvue` Platform row in this effort: the shell reads the raw meta platform; `.scratch/fanvue-manager-ui/cross-spec.md` 24);
  - light and dark through app tokens;
  - phone breakpoints;
  - the routes and query keys the `VIEWS` table copies.
- No Relay ticket is required: the run works with the Fanvue account as an `UnknownPlatform` (measured above), and unchanged once the Relay's Fanvue Platform row lands (inferred).

## Out of Scope

- A relay-side Fanvue Shim stub (the `fansly_relay` equivalent) and raw Official API fixtures run through `FanvueShimClient`: no Shim exists in this tree, and the browser router answers every `/api/of` read before the relay. This is a follow-up once Relay ticket 03 lands.
- Screenshots of Phase 03's non-Tracer pages: the plan names Tracer pages only. `VIEWS` grows later with one row per page.
- Combined `--fansly --fanvue`, and Fanvue Creators in Messages Pro: no plan line needs a combined run, and the Fanvue Manager is its own area.
- A light first-paint requirement: the plan asks for the dark check. `first-paint --theme light` exists because the verdict is shared, but Acceptance does not require it.
- The `502 reauth_required` relink state and error/empty/loading states in the live drive: these are Phase 02/03 states proven on fixtures in vitest. The live drive proves the happy path and the read path.
- ui-explore, slop and any volume run: CLAUDE.md makes slop opt-in, and this Phase touches no volume or concurrency.
- Uploading screenshots to GitHub: floor 2 (nothing leaves the machine). The PR body lists the gitignored paths, and the coordinator attaches images if it chooses.
- Any write, OAuth, real Fanvue host, CDP port, Fanvue markup, CSS or icon: barred by the plan's constraints.

## Further Notes

ASSUMPTION: the running app reads through the Read surface routes, not the in-app Fixture provider. The plan's "fixture provider for tests/dev" is read as vitest plus any opt-in dev switch, which the verify stack leaves off (rung 4: the side-effect check needs real reads). Overturned if Phase 01/02 make `next dev` default to the Fixture provider. Then `up --fanvue` sets that switch off in the stack's env, and the per-page `reads` count check stays the guard.

ASSUMPTION: OF-shaped fixture bodies live in the Python `fanvue_wren` module, as `fansly_nova` keeps Nova's (rung 3). Overturned if Phase 01 lands its Fixture provider's bodies as route-keyed JSON. Then `FanvueFixtures` loads that file instead (one source, no drift, rung 5), and the ticket writer checks this by reading Phase 01's landed code.

ASSUMPTION: the Creator choice is `?creator=<account id>` and the open chat is `messages?chat=<fan alias>`, after the Fansly Manager's `?creator=` (`app/app/fansly-manager/page.test.tsx:33-36`) and Fanvue's `/messages?chat=` (`docs/fanvue-mirror-routes.md:45`) (rung 3). Overturned by Phase 02's route map, which `VIEWS` copies.

ASSUMPTION: a Tracer page (insights, or home's earnings card) reads `/admin/stats/revenue` for the Fanvue Creator. That makes it the side-effect route: the one Read surface read the real local relay answers from seeded rows (rung 5). Overturned if Phase 02's pages take earnings only from `/payouts/stats`. Then the side effect becomes that read's recorded fixture answer in `reads --account`, and the revenue `api` check stays as the relay-side read of the seed.

ASSUMPTION: the seed writes `fanvue_session.json` (Relay ticket 03's file name) and no OnlyFans session files (rung 4). Until the Relay's Fanvue Platform row adds that file to `SESSION_FILES`, `/admin/accounts` reports `has_session: false` for the Creator. Overturned if Phase 02's shell shows a relink state on `has_session: false`. Then the seed also writes `latest.json` until the row lands.

SETTLED (cross-spec.md 27): no `LACKS` table or 501 path until a read-surface doc lists a lack; the UUID-means-dynamic-list rule was dropped by the Relay owner.

ASSUMPTION: the screencast runs over Playwright's pipe to the local headless Chromium. The brief allows a "dark first-paint check via CDP screencast on a LOCAL app only" (rung 2), and that path opens no CDP port, which keeps the plan's "CDP ports not used" rule. Overturned if the owner reads that rule as banning any CDP session, in which case the check falls back to frame-by-frame `page.screenshot` polling.

ASSUMPTION: the made-up Creator is named "Wren Hollis" and has a hand-picked synthetic UUID, after Nova Reyes (rung 6 for the name). Overturned if public-sync's leak check flags either.

Ship: per CLAUDE.md (branch, PR with the 24 screenshot paths, the first-paint JSONs and `side-effect-revenue.json` linked and each claim labelled measured or inferred, merge when the local suites pass), then message coordinator 42155d2a.
