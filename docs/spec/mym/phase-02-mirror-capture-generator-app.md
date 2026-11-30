# Phase 02 — Mirror capture, generator, control list, app

**Objective.** Every row of the MYM mirror plan is captured read-only behind the Capture gate (or skipped with a reason), `scripts/mym-mirror.mjs` turns that audited capture into a guarded MYM mirror under `app/public/mym-mirror/`, a strict Click sweep lists every control as alive or Inert, and the MYM Manager serves it under `/mym-manager/*` behind the `mym_manager` flag (default ON) with the Identity swap, proven on the Mock stack and in verify-app at desktop and phone, light and dark.

## Problem Statement
The owner wants a MYM Manager in the app "like OF Manager": MYM's own creator UI, scrubbed, inside the app, showing the picked Creator. Phase 1 leaves a proven rig: the MYM Site entry, the gate self-test, the On-open fakes for chat ack, seen-items and typing, the identity and unread readers, and a tracer sitting with its Tracer facts. It does not leave a copy. The plan has 168 rows (68 pages, 100 States), and both earlier mirrors showed that a page or State not captured in the first sitting stays missing for rounds. MYM adds its own traps:
- The creator UI is two apps on one origin: a React SPA and about 19 server-rendered Symfony pages.
- Money shows in the Creator's Native currency, often as `12,50 €`, which the Fansly Leak guard's `$`-only money rule does not see.
- Some pages may stay closed until the creator is certified, which can take up to 48 h.
- There is no dark theme.
- None of it can reach the repo with a real name, fan, amount, signed media URL or live host in it.

## Solution
The plan asks for one sitting into one capture root, each gate session audited; a second pass happens only if certification blocks rows.
- **Pass A** runs on the Sandbox creator once MYM certifies it: every gate session's audit needs a thread seen in two unread observations (Phase 01's Certification gate, `fansly/capture/audit.py:111-112`), and an uncertified creator's inbox stays empty because fans cannot see it (ticket 08 item 4). An optional row still locked after certification is skipped as `needs certification`; a required row it cannot show cannot be skipped (`drive.py skip` refuses non-optional rows, `fansly/capture/drive.py:332-333`), so it stays in the manifest's `missing` list and its plan id goes in the CAPTURE_LOG entry.
- **Pass B** runs only if pass A left a `needs certification` skip or a missing row, once those rows open, and captures exactly those rows. If pass A leaves neither, there is no pass B.

When the Capture manifest is complete and none of its `skipped[]` reasons is `needs certification` (the rig counts any reasoned optional skip as complete, `fansly/capture/mirror.py:233-260`, so the coordinator checks the reasons), the coordinator runs a new MYM generator. It is copied from the Fansly one (ADR-0066 precedent) and does the same jobs: scrub, link rewrite to `/mym-manager/*`, assets, State wires, Leak guard and `--check`. Fansly-only rules are replaced, not carried over: the Angular selectors (`.cdk-overlay-backdrop`, `ng-reflect-*`, `bright-theme`) give way to Tracer-facts selectors, the one-build rule gives way to one build per document family, and the digits-only account-id check gives way to MYM's id shape. On top of that it knows MYM's hosts, MYM's `/app` paths, money in every currency MYM prices in, and a planted-leak fixture with a `€` amount. It publishes only when the guard passes.

A MYM Click sweep then clicks every control on every page. A clean `--strict` run has zero Broken controls, and every Inert control is named with its reason: write, external, Not-mirrored, or disabled by MYM.

The app gets a MYM Manager area with a sibling route, pick, document, chrome and frame per Platform, as the Fansly Manager has. The nav group's children are all behind `mym_manager`. The pick is a live MYM Creator, carried in `?creator=`. The Identity swap reads the Relay's `/users/me` for that Creator. The frame always shows MYM's light look, because MYM has none other.

Proof runs at three levels: the generator's tests on synthetic captures; the Mock stack's render, navigate, Click sweep and Closer proof on a Derived fixture and then on the real tree; and verify-app `--mym` screenshots plus a `/users/me` read-back.

## User Stories
Tier on every story: `[pre-login]`, `[logged-in]` (Sandbox sessions, uncertified creator OK), `[certified]` (needs a chat, a fan message, a thread or a frame, so MYM certification). Every audited capture session is `[certified]` (Pass A above). Stories 19-55 that need no chat themselves still start only after Phase 01's Tracer facts (Phase 01 story 35, `[certified]`), and the app wiring after Phase 05's `mym` row, so in practice the whole Phase follows certification.

**Capture sitting (Mirror recipe step 3)**
1. `[certified]` As the owner, I want the Sandbox creator populated before any capture (avatar, banner, bio, category, free and paid posts with one scheduled, MYM Cloud photos, videos, voice notes and a collection, one sent and one scheduled Push with a playlist, fans' chats with at least one at zero unread), done ungated and by hand, so that the sitting captures populated states rather than empty ones (recipe rule 8).
2. `[certified]` As the owner, I want the Sandbox fan on Chrome :9264 to seed chats with the creator by writing to it before the sitting and never while it runs, so that thread rows have real-looking rows to scrub, and an unread count that rises mid-sitting stays a warning, not a failure.
3. `[logged-in]` As the owner, I want no Proof purchase during this Phase, so that the ≤$30 cap is spent only at Phase 5's revenue step; any row that needs a purchase (a delivered MYM Private, populated incomes) is captured in its empty or proposed state, or skipped with the reason `needs a purchase (Phase 5)`.
4. `[logged-in]` As the owner, I want the creator UI captured in English, with any language switch made by hand on the Sandbox account before the gate arms, never under the gate, so that the copy matches the app's language and the gate never lets a settings write through.
5. `[certified]` As the owner, I want every capture session to run only on CDP :9263 under the armed Capture gate (Phase 1's self-test, On-open fakes, watchdog), so that the sitting writes nothing on MYM.
6. `[certified]` As the coordinator, I want pass A to drive every plan row in plan order, the tracer rows first (Phase 1 story 12's marks: `profile`, `chat/thread` with `state-action-menu`, `push/configuration`, `cloud`, `settings`), using `drive.py` verbs (`nav`, `tclick`, `key`, `wait`, `save`, `assets`, `skip`), with the `/app/chat` unread baseline and closing observations the Gate audit needs (`fansly/capture/audit.py:91-118`), so that one sitting covers every route and State.
7. `[certified]` As the coordinator, I want each legacy Symfony page captured in the same sitting as the SPA pages, the first legacy row being `/app/incomes`, so that the 19 legacy rows are never "a later round".
8. `[certified]` As the owner, I want a chat thread opened only when the gate's latest `/v1/chats` observation shows its unread count at zero, so that even a faked ack is never needed for a thread with unread messages.
9. `[logged-in]` As the owner, I want the `settings-logout` control, every `*-confirm` dialog's confirm button, the Zendesk messenger send and every login, MFA or OAuth-consent route never clicked or navigated, with `Cancel` the only way out of a confirm State, so that the Capture login is never signed out and its refresh token is never revoked (ADR-0082).
10. `[certified]` As the coordinator, I want an optional row the creator still cannot show after certification skipped with `--reason "needs certification"` and the selectors tried, and a required row it cannot show left missing with its plan id in the CAPTURE_LOG entry, so that pass B has an exact list.
11. `[certified]` As the coordinator, I want pass B, only if story 10 listed any row, once those rows open, to capture exactly those rows into the same root under a new gate session, with re-saved entries replacing the skip, so that certified-only pages and States join the same manifest.
12. `[certified]` As the coordinator, I want an optional row the account cannot show for any other reason (advent calendar flag off, no agency request, no booking provider) skipped with its reason and the selectors tried, so that an honest gap never blocks completeness.
13. `[certified]` As the coordinator, I want the 3 phone variant rows captured with the rig's viewport verb if Phase 1 has one, and otherwise skipped as `no viewport verb`, so that phone layout is proven from the desktop capture's responsive CSS in the app, not by a new rig verb.
14. `[logged-in]` As Phase 2's generator, I want every stylesheet, font and SVG of every saved state collected (`drive.py assets`): the `korben-creators` build, the legacy `cdn.mym.fans/build` CSS, Roboto from Google Fonts and Font Awesome 6.5.2 Free from cdnjs. User media on `media.prod-v2.mym.fans` must never be collected; today's filter only drops Fansly's `cdn3`/`mediav2` labels (`fansly/capture/drive.py:62,138-146`), so Phase 1's MYM Site fields must name MYM's media hosts, and the generator also refuses any asset whose source host is one. `drive.py assets` exits non-zero when any fetch fails (today it counts failures and returns 0, `drive.py:462-498`), so that the copy renders offline and holds no fan or creator media.
15. `[logged-in]` As the owner, I want each gate session's `gate.py audit` to pass before any of its saves, skips or assets count (no continued non-GET, no socket frame, unread counts not lowered). Today `build_manifest` filters pages by passed session but admits every skip and asset (`fansly/capture/mirror.py:233-242`); this Phase adds the session to each asset row and filters skips and assets by passed session. That way a session that wrote anything feeds nothing to the generator.
16. `[certified]` As the next maintainer, I want one `fansly/capture/CAPTURE_LOG.md` entry per MYM session, holding counts only (saved, skipped by reason, assets, On-open fakes hit, halts), so that the next sitting repeats this without reading capture output.
17. `[certified]` As the coordinator, I want `gate.py manifest --plan fansly/capture/mirror_plan.mym.json` to exit 0 (`complete: true`), with no `skipped[]` reason equal to `needs certification`, before the generator's first real run, so that the generator publishes only from an audited and complete capture.
18. `[logged-in]` As the owner, I want implementers never to read the capture root or a capture-derived file, and the coordinator to report counts only, so that live tokens and real identities never meet an agent transcript or a commit (recipe rule 15).

**Generator and Leak guard (recipe step 4)**
19. `[logged-in]` As the coordinator, I want `scripts/mym-mirror.mjs` with `scripts/mym-mirror/` copied from `scripts/fansly-mirror*`, including its args, fail path, fakers, self-test, guard, `--check`, stage and swap. Its defaults are `--capture ~/Downloads/mym-live-capture`, `--plan fansly/capture/mirror_plan.mym.json`, `--out app/public/mym-mirror` and `--lib app/lib`. The Fansly generator stays byte-for-byte unchanged. Three Fansly rules change in the copy:
    - Build: one build per document family (`spa` from `korben-creators/<hash>`, `legacy` from `cdn.mym.fans/build/<hash>`), with one hash each, taken from `entries[].bundle_hash`. This replaces the single-build fail (`scripts/fansly-mirror.mjs:367-371`). The manifest's top-level `bundle_hash` is ignored, because it is `null` on two families (`fansly/capture/mirror.py:191-193`). It writes `static/<hash>/` per family, `MYM_MIRROR_BUILD = { spa, legacy }`, and `--check` expects exactly those directories (contrast `fansly-mirror.mjs:313`).
    - Account id: the account-id check accepts MYM's id shape from Phase 3 story 31, not digits only (`fansly-mirror.mjs:362`).
    - Selectors: Angular-only selectors in `wire.mjs` and `menus.mjs` are replaced by the Tracer facts' opener and backdrop forms.
    - Landing: an entry whose `final_url` path does not match its plan row's url template fails the run. The rig's save accepts a redirect from the requested path (`fansly/capture/drive.py:119-125`), and the copied `landsOwn` test runs only on `NOT_CAPTURED` rows (`scripts/fansly-mirror/not-captured.mjs:8-13`). Without this check, a sign-in landing would publish under the plan key.
20. `[logged-in]` As the app, I want the generator to write `app/lib/mym-mirror-pages.ts` (`MYM_MIRROR_SECTIONS`, the same shape as `FANSLY_MIRROR_SECTIONS`) and `app/lib/mym-mirror-build.ts` (`MYM_MIRROR_BUILD`), with the committed defaults an empty table and a `null` build, so that the route and its tests compile and pass before any real capture lands.
21. `[logged-in]` As the app, I want each plan row's page id mapped to a Mirror page key `<section>/<sub|index>` by the section table under Contracts, with a State's key being its page's key plus its own suffix, so that the route needs no path parser and the keys never hold an id.
22. `[logged-in]` As the owner, I want every in-page link to a captured MYM path rewritten to its `/mym-manager/...` key. A link to an uncaptured MYM path or to `mym.fans` becomes `#`, and so does a link to any other host. Ids in paths are never kept, so that no link leaves the app or carries a fan or post id.
23. `[logged-in]` As the owner, I want the creator's username and display name replaced by `yourmodel` and `Your Model`, the avatar and banner tagged `data-oi-avatar` and `data-oi-banner` with the image dropped, and the SPA's nav rail tagged `data-oi-nav`, with the selectors taken from Phase 1's Tracer facts, so that the app can run its Identity swap and hide MYM's rail.
24. `[logged-in]` As the owner, I want every other person in a capture scrubbed to a fake name. That covers fans in the chat list, threads, user-info, followers and friends, plus agency names. The names come from the same capture's documents, the way the Fansly generator's `peopleOf` gets them, so that no fan's name reaches the repo.
25. `[logged-in]` As the owner, I want message, post, bio, caption, voice-note title and saved-reply text replaced with neutral filler of the same length class, so that no fan's or creator's words ship.
26. `[logged-in]` As the owner, I want the Leak guard's money rule to cover every currency MYM prices in. That means `€`, `$`, `£`, `CA$` and `A$` before or after the number, a comma or point decimal, and a space, NBSP or narrow-NBSP thousands separator (`12,50 €`, `1 234,56 €`, `€12.50`). It applies in text and in attributes, and the faker keeps the symbol and its position while faking the digits, so that a Native-currency amount can neither ship real nor slip past the guard.
27. `[logged-in]` As the owner, I want the guard's host rule to fail on any `mym.fans` or `mym-service.tech` host and on every telemetry host in `sites.MYM` (Sentry, RudderStack, GA, Facebook, CookieFirst, Zendesk). It must also fail on any signed `media.prod-v2.mym.fans` URL, any Cognito token shape (`eyJ…`, `CognitoIdentityServiceProvider.*`) and the fan app's cookie names (`fans_access_token`, `fans_refresh_token`; measured by the coordinator on 2026-11-30), so that no live host or credential ships.
28. `[logged-in]` As the owner, I want one planted-leak fixture per MYM leak kind, each tested alone: a `12,50 €` amount, a `styx.mym.fans` URL, a `CognitoIdentityServiceProvider` key, a jQuery inline handler, a raw fan name, an agency name and a free-text body. Each fixture must make the guard fail with its own kind. The copied self-test checks only the union of kinds (`scripts/fansly-mirror/guard.mjs:139-177`), so a `$` plant could stand in for a broken `€` rule. That way the guard is proven to see each of MYM's leak kinds.
29. `[logged-in]` As the owner, I want every `<script>`, inline handler, `form action`, iframe and `object` dropped, including the legacy pages' jQuery and the SPA's module scripts, so that a Mirror page runs nothing of MYM's.
30. `[logged-in]` As the owner, I want Roboto shipped in `static/` with its licence header kept. Font Awesome 6.5.2 Free icons stay hidden, as Fansly's are, until the owner answers question 4 (recipe rule 5: "An icon font with a licence is an owner call; hide the icons until it is decided", `docs/platform-mirror-recipe.md:22`). That way type matches MYM and no icon font ships ahead of the owner's call.
31. `[logged-in]` As the coordinator, I want a State whose plan opener is a control wired to its parent by `oi-state-link` and `oi-state-backdrop`, with its opener taken from the meta's `opener`, and sibling States wired the way Fansly's `wire.mjs` does it. Dropdown and confirm dialogs teleported to `body` must be kept whole. A passive State, whose plan opener is a condition rather than a control (the 11 `*-empty`, `chat/state-loading`, `chat/state-unread-badge`, `mirror_plan.mym.json`), is routed and rendered under its key with no opener wire, and the closer proof skips it. That way every interactive State opens and closes in the copy, and no passive State fails for lacking a control.
32. `[logged-in]` As the coordinator, I want `--check` to re-prove a committed tree with no inputs (guard over every page and static file, the lib tables matching the pages), and to pass on the empty default table and `null` build, so that CI and private main can re-run it.
33. `[certified]` As the coordinator, I want the generator's real run, from the complete manifest, to publish into `app/public/mym-mirror/` and fill both lib tables, with nothing written on any guard failure, so that the committed tree is the guarded one.
34. `[logged-in]` As the next maintainer, I want a `Not-mirrored` table (`scripts/mym-mirror/not-captured.mjs`) naming each plan row dropped from the copy with its reason, so that `#` links to it are explained.

**Control list (recipe step 5)**
35. `[logged-in]` As the coordinator, I want `scripts/mym-mirror-check/clickall.py` copied from the Fansly Click sweep, with MYM's Inert list, so that every control on every routable page and State, desktop and phone, is `alive`, `inert-by-design` or `dead-broken`.
36. `[logged-in]` As the owner, I want MYM's Inert list kinds to be `write`, `external`, `not-mirrored` and `platform-disabled` (a control MYM itself renders disabled, as on certification-gated features), each with its reason in a few words. The sweep itself classifies a control MYM renders `disabled` or `aria-disabled` as `platform-disabled`, because the copied classifier credits only `covered` among unreachable controls (`scripts/fansly-mirror-check/clickall.py:479-506`). That way recipe step 5's "wired, disabled by the platform, or not yet" maps one-to-one onto the sweep's outcomes.
37. `[certified]` As the owner, I want a `--strict --strict-states` Click sweep on the real tree with zero `dead-broken`, zero unused Inert entries and zero Broken controls inside State modals. Under `--strict`, a control unreachable at phone fails unless the Inert list names it, so that the control list is complete before the app ships.
38. `[certified]` As the owner, I want the Closer proof (`closers.py`) to close every interactive State back to its parent at desktop and phone. A State whose Closers are all unreachable fails under `--strict`, whereas Fansly only prints it (`scripts/fansly-mirror-check/README.md:140`). That way no State strands the user.

**App (recipe step 6)**
39. `[logged-in]` As an Agency owner, I want a `mym_manager` agency flag that is ON unless my Agency stores it false, and that `flags_off` knows as default-on, so that the MYM Manager ships on (CLAUDE.md feature-flag rule).
40. `[logged-in]` As an Agency owner, I want the flag read as off in a build that has no `app/public/mym-mirror/pages`, so that a tree without the copy never shows an iframe onto a 404.
41. `[logged-in]` As an Employee, I want a "MYM Manager" nav group in MYM's own nav order (table under Contracts). Each child is behind `mym_manager` and gated by its OF Manager counterpart's permission, so that existing grants cover MYM and a denied page shows the denied panel.
42. `[logged-in]` As an Employee, I want `/mym-manager/<section>/<path>` to serve the mirror page in a same-origin frame titled "label: page", `/mym-manager` to land on the first nav child I may see, keeping `?creator=`, and an unknown section, sub or prototype key to 404, so that the copy navigates like MYM.
43. `[logged-in]` As an Employee, I want the Creator picker to list live MYM Creators only, never Watchers or other Platforms' Creators. With no valid pick, the first live MYM Creator stands in with the stand-in hint. With none, I want NoCreators, so that I always know whose MYM I am looking at.
44. `[logged-in]` As an Employee, I want an in-frame click on a `/mym-manager/...` link to keep `?creator=`, a `#` click to be swallowed, and a modified click to open a new tab with `?creator=`, so that the pick survives navigation.
45. `[logged-in]` As an Employee, I want the frame's `yourmodel`, `Your Model`, avatar and banner swapped for the picked Creator's name, handle, avatar and banner from the Relay's `/users/me`, with images through `/img`, and no identity shown for a failed read, so that the page shows the right Creator and never another's.
46. `[logged-in]` As an Employee, I want MYM's rail hidden and its top bar kept, so that the app's own nav is the only nav and menu States keep their openers.
47. `[logged-in]` As an Employee in dark mode, I want the app's chrome dark and the frame always on MYM's own light look, with a light frame background (no dark-to-white flash), and `navigate.py` asserts the frame's first painted background is light with the app in dark mode, so that the copy is faithful to a site that has no dark theme.
48. `[logged-in]` As an Employee on a phone, I want the frame to reflow by MYM's own `min-width: 1024px` CSS at phone width, so that phone use needs no extra hooks.
49. `[logged-in]` As the owner, I want the MYM Manager code to hold no watcher hook and no relay write, so that a static copy can neither read a Watcher nor write.
50. `[logged-in]` As the on-call sweep, I want a `mym_mirror_errors` browser `AppErrors` check on `/mym-manager/`, so that the post-deploy watch has a check to name.
51. `[logged-in]` As the release pipeline, I want `app/public/mym-mirror.tmp` and `.old` git-ignored and in the leak-check's mirror staging paths, so that a half-written stage never reaches a commit or a public tree.

**Proof**
52. `[logged-in]` As the coordinator, I want `scripts/mym-mirror-check/` (`mocks.py`, `pages.mjs`, `kinds.mjs`, `derive_fixture.py`, `render.py`, `navigate.py`, `clickall.py`, `closers.py`, README), ported from Fansly's on Mock stack port 3093, with every off-localhost request aborted and failing the run, so that the copy is proven with no Relay and no MYM.
53. `[logged-in]` As the coordinator, I want every check `--strict` green on a mirror generated from the Derived fixture, and each negative control (`--plant-remote-img`, `--empty-table`, `--plant-ip`, `--plant-name`, `--plant-euro`, `--frame-flag-off`, `--plant-dead-closer`, the last at desktop and at phone) to fail its run with the line `NEGATIVE <switch>: caught`. A setup crash prints no such line, so it does not count as a catch. That way the checks are known to see failures before the real tree exists.
54. `[certified]` As the coordinator, I want `render.py`, `navigate.py`, `clickall.py --strict --strict-states` and `closers.py` green on the real tree, with render's rendered-text pass finding no identity, IP, digit run, email, amount, handle or `mym.fans` host, so that the published copy is proven clean in a browser too.
55. `[logged-in]` As the coordinator, I want `drive.py up --mym` in verify-app to seed one synthetic MYM Creator (name, handle, avatar, banner) with a MYM session file holding throwaway values. Its browser fixture answers `/users/me` from the MYM Shim's own identity mapping, run on Phase 3's scrubbed `/creators/me` shape. Any upstream MYM call is refused and logged, so that the real app shows the MYM Manager with no MYM traffic.
56. `[certified]` As the owner, I want verify-app screenshots of `/mym-manager/profile`, `/chat`, `/cloud` and `/settings` at desktop and phone, light and dark (16), plus the trigger and the settled state of one State. The side effects to check: `reads --match users/me` shows only the seeded MYM Creator's account id (asserted equal to the seed's id, not just one distinct value), and the in-frame avatar `src` starts with `/img?` with `naturalWidth > 0`, so that the real path is proven, not only the Mock stack.
57. `[certified]` As the reviewer, I want the full `scripts/run-tests.sh` green with the published `app/public/mym-mirror` moved aside, and again with it in place, so that the public export without the tree stays green.

## Implementation Decisions
- **Owns.**
  - Capture: the MYM sitting's sessions in `~/Downloads/mym-live-capture/` (outside the repo, coordinator only); `CAPTURE_LOG.md` MYM entries. No per-site rig code, since that is Phase 1's and the Fanvue thread's. Two site-neutral rig fixes are this Phase's, with tests in `fansly/test_capture_drive.py`: assets and skips filtered by passed session (story 15), and `assets` non-zero on a failed fetch (story 14).
  - Generator: `scripts/mym-mirror.mjs`, `scripts/mym-mirror/*` (new, copied); `app/lib/mym-mirror-pages.ts`, `app/lib/mym-mirror-build.ts` (generated; committed empty default first); `app/lib/__fixtures__/mym-mirror/` (synthetic capture + planted-leak fixture); `app/lib/mymMirrorGenerator.test.ts`.
  - Checks: `scripts/mym-mirror-check/*` (new, ported).
  - App: `app/app/mym-manager/layout.tsx`, `page.tsx` (bare group), `[section]/[[...path]]/page.tsx`; `app/lib/mym-mirror-route.ts`, `app/lib/mymMirrorPick.ts`, `app/lib/mymMirrorDoc.ts`; `app/components/mym-manager/MymMirrorChrome.tsx`, `MymMirrorFrame.tsx`; tests beside each.
  - Shared edits:
    - `app/lib/nav.ts`: the `MYM_NAV` literal, `MYM_NAV` joining the two `[...SIDEBAR, ...FANSLY_NAV]` spreads (`PERMISSION_OF`, `allNavLinks`), and `PLATFORM_NAV.mym = MYM_NAV` replacing the `[]` Phase 05 adds with its row (`nav.ts:284` is `Record<Platform, NavNode[]>`).
    - The flag: `service/settings_schema.py` (`FLAGS`, `DEFAULT_ON_FLAGS`), `app/lib/appliedSettings.ts` (`FeatureFlag`), `app/components/shell/useFlags.ts` (`NO_FLAGS`, mirror-absent rule), `app/next.config.ts` (`NEXT_PUBLIC_MYM_MIRROR_ABSENT`), `scripts/proxy-health/flags_off.py` (`AGENCY_FLAGS`).
    - One `AppErrors` row in `scripts/proxy-health/watch.py`.
    - `.gitignore` (`app/public/mym-mirror.tmp/`, `.old/`, `.scratch/mym-mirror-check/`).
    - `MIRROR_STAGING_PATHS` in `.claude/skills/public-sync/leak-check.sh`, widened to `(?:fansly|mym)-mirror`.
  - verify-app: `scripts/verify-app/drive.py` (`--mym`), `scripts/demo-shots/mym_seed.py` (seed + fixtures + refusing upstream stub; exports the synthetic `ACCOUNT_ID`).
  - Docs: `CONTEXT.md` entries for MYM mirror and MYM Manager, and the MYM Inert list kinds.
- **Interfaces.**
  - `node scripts/mym-mirror.mjs [--capture DIR] [--plan FILE] [--out DIR] [--lib DIR] [--check]`: exit 0 on publish or a clean check; non-zero and nothing written on a guard, completeness or manifest failure.
  - MYM mirror route module (pages table injectable, default `MYM_MIRROR_SECTIONS`):
    ```ts
    type MymRoute =
      | { kind: "redirect"; to: string }   // REDIRECTS hit, keeps ?creator=
      | { kind: "mirror"; key: string; label: string; title: string; src: string } // /mym-mirror/pages/<key>.html
      | null;
    mymRouteOf(section: string, path: readonly string[], creator: string | null, table?): MymRoute
    withCreator(href, creator)            // re-exported from the Fansly route module, not copied
    firstMymPage(f: NavFilter): string | null
    routableMymPages(table?): string[]
    ```
    There is no `built` kind, because MYM has no Built pages. `REDIRECTS` starts empty.
  - MYM mirror pick module: `mymPick(known, creatorParam)` with the same union and rules as `fanslyPick`, over `usePlatformAccounts("mym")`.
  - MYM mirror document module: `prepareMymDoc(doc, { me, accountId })` is idempotent. It injects the chrome CSS (rail hidden), runs the Identity swap on text and `title`/`alt`/`aria-label`/`placeholder`, sets `[data-oi-avatar]`/`[data-oi-banner]` through `proxyImage`, and rewrites in-frame `/mym-manager/` hrefs with `withCreator`. It has no theme argument (no dark theme). `useMymDoc(ref, src, accountId)` re-runs it when `me` arrives.
  - `MymMirrorChrome`: flag skeleton, then `NotAvailable` while `mym_manager` is not true, then picker, stand-in hint and NoCreators. `MymMirrorFrame({ src, title, accountId })` is keyed `src|accountId`, routes clicks like Fansly's, and has a fixed light background.
- **Schema.** None (one agency Settings blob key, `flags.mym_manager`, in the existing blob).
- **Contracts.**
  - *Phase 1 → this Phase.* The MYM rig drives MYM with `mirror_plan.mym.json`. It provides the per-site plan file, the required list, `{fan}` path-template On-open fakes, the identity reader (`api.mym.fans/creators/me`), the unread reader (`/v1/chats`), the per-site thread path guard and the bundle-hash regex. It also provides the fan identity reader (Phase 1 story 22), which the manifest needs because `complete` requires both the creator and fan roles (`fansly/capture/mirror.py:259-260`), and MYM's user-media hosts for the asset filter. Phase 1 also gives a passed tracer and a "Tracer facts" section in `docs/mym-mirror-routes.md` (Phase 1 story 35), which names:
    - the avatar, banner and rail selectors;
    - the free-text kinds and their selectors;
    - the opener selector forms;
    - the halted telemetry;
    - where fan names live;
    - the username/name fields of `/creators/me`;
    - which pages are SPA and which are Symfony once signed in;
    - the answer to ticket 08 item 7 (what an unverified creator can open).
  - *Capture manifest* (rig shape, unchanged): `audit.passed`, `entries[].file`, `assets[]`, `bundle_hash`, `identities[{role: creator|fan, …}]`, `skipped[]`, `complete`.
  - *Section table.* This is the generator's mapping from plan id to Mirror page key, and it is also the nav. Order follows MYM's own nav, then its create menu, then Studio and Settings tiles:

    | Label | href | permission | plan ids (→ sub) |
    |---|---|---|---|
    | Profile | `/mym-manager/profile` | `/of-manager/profile` | `profile`, `profile/edit`, `posts/detail` → `post`, `welcome` |
    | Chat | `/mym-manager/chat` | `/of-manager/messages` | `chat`, `chat/*` |
    | New post | `/mym-manager/post` | `/of-manager/new-post` | `post/*` (`post/configuration` is `index`) |
    | Push | `/mym-manager/push` | `/of-manager/messages` | `push/*` (`push/configuration` is `index`), `legacy/push-history` → `history` |
    | MYM Cloud | `/mym-manager/cloud` | `/of-manager/vault` | `cloud`, `cloud/collection`, `medias/detail` → `media` |
    | Studio | `/mym-manager/studio` | `/of-manager/collections` | `studio`, `playlists`, `playlists/detail` → `playlist`, `friends`, `bookings`, `advent*`, `live/configuration` → `live`, and the legacy Studio pages (`followers`, `predefined-messages`, `automatic-messages`, `promotions-campaigns`, `vouchers`, `sponsorship`, `tracking`, `live-history`) |
    | Statistics | `/mym-manager/statistics` | `/of-manager/statistics` | `legacy/incomes` → `index` |
    | Notifications | `/mym-manager/notifications` | `/of-manager/notifications` | `legacy/notifications` → `index` |
    | Settings | `/mym-manager/settings` | `/of-manager/settings` | `settings`, `settings/agency*`, `settings/notifications`, `help`, and the legacy Settings pages (`personal-information`, `security`, `preferences`, `certification`, `monetization`, `payouts`, `payment-accounts`, `my-account`) |

    Every child has `flag: "mym_manager"`. A State's key is its page's key plus `/<state suffix>`. A plan row the table cannot map fails the generator, never a silent drop.
  - *Identity read.* This is the Relay's existing `GET /api/of/v2/users/me?account_id=<MYM Creator>`, answered through the registry by the MYM Shim's identity method mapped from `/creators/me`. The fields this Phase reads are `username`, `name`, `avatar` and `header`, which is `OfMe`'s existing shape. The same mapping builds verify-app's browser fixture, as `FanslyShimClient.me()` builds Fansly's. The mapping is Phase 04's (story 49, `MymShimClient.me()`); this Phase consumes it and adds nothing to the Shim.
  - *Platform key.* Three things need the `mym` row in `app/lib/platform.ts` and the Relay registry entry: `usePlatformAccounts("mym")`, drawing `MYM_NAV` in `PLATFORM_NAV.mym`, and every Mock stack check that runs through the app shell. Both belong to Phase 5, and this Phase edits neither file; Phase 5 adds `PLATFORM_NAV.mym = []` with its row, and this Phase replaces it with `MYM_NAV`. Until the row lands, `usePlatformAccounts("mym")` does not type-check: `Platform` is `PLATFORMS[number]["key"]`, which is only `onlyfans` and `fansly` (`app/lib/platform.ts:15-43`). An account with `platform: "mym"` reads as `unknown` (`platform.ts:53-58`).
  - *Watch.* `AppErrors("mym_mirror", "mym_mirror_errors", "MYM Manager browser errors", urls=("/mym-manager/",), source="browser", by_path=False)`.
- **One sitting, a second pass only on need.** Pass B re-saves rows into the root pass A used, and runs only if pass A left a `needs certification` skip or a missing row. The rig already lets a re-saved entry replace a skip (`mirror.py:235`: a skip counts only if its id was not captured). Publish waits for `complete: true` and zero `needs certification` skips. Code, tests and Derived-fixture proofs do not wait for it.
- **Counts.** Every count the guard fakes is tagged `data-oi-count=""` (recipe rule 9: templates from day 1). Step 7 binds each tag to its Shim field, because the field names are Phase 4's.
- **Theme.** The capture is light, and the generator emits no dark-boot script. The document module sets no theme marker. The chrome follows the app theme and the frame stays light.
- **Public.** The mirror ships to public like the rest of the tree (recipe rule 16, ADR-0067 superseded). The only exclusion is the staging paths. No public forward or deploy happens in this Phase (plan constraint).
- **Comments.** None in new files, beyond copied licence headers in shipped static assets. `scripts/comment_budget.py --check` stays green.
- **Order.** The sitting (stories 1–18) runs first. The generator, its CLI tests and the Derived fixture (stories 19–34), as well as the pure route, pick and document functions, may then be built in parallel against Tracer facts and synthetic fixtures. The app wiring (hooks, chrome, frame, route page) and every Mock stack check through the app (stories 35–55) wait for Phase 5's `mym` Platform row (Contracts, *Platform key*). The real-tree publish and its proofs (`[certified]`) close the Phase and go in one PR with the code (Fansly Phase 3+4 precedent).

## Testing Decisions
These are the seams, each tested by its public interface. No test reads `app/public/mym-mirror` at module load.
- **Generator CLI** (`app/lib/mymMirrorGenerator.test.ts`, vitest spawning `node scripts/mym-mirror.mjs` on a temp copy of `__fixtures__/mym-mirror/capture`; prior art `app/lib/fanslyMirrorGenerator.test.ts`):
  - publishes the expected keys for an SPA page, a legacy page, an id route and a State;
  - rewrites a captured link to `/mym-manager/...` and an uncaptured or `mym.fans` link to `#`;
  - swaps identity to placeholders and tags avatar, banner and rail;
  - fakes `12,50 €`, `€12.50`, `1 234,56 €` and `CA$5` with the symbol kept;
  - refuses an incomplete or unaudited manifest, an unmappable plan id and each planted leak, one fixture per run, each failing with its own kind: the `€` amount, `styx.mym.fans` URL, Cognito key, `fans_access_token` name, inline handler, signed media URL, raw fan name, agency name, free text and an asset sourced from a user-media host. Nothing is written on any refusal;
  - takes an SPA and a legacy entry with different bundle hashes and writes one `static/<hash>/` per family, while two SPA hashes fail; it also accepts a non-digit MYM account id;
  - an entry whose `final_url` is a sign-in or other off-plan landing fails the run, writing nothing, and is never published under its plan key;
  - tags every faked count `data-oi-count`;
  - `--check` passes on the empty default and on a fresh publish, and fails on a tampered page or a table that no longer matches.
- **Route, pick and document modules** (vitest tables; prior art `fansly-mirror-route.test.ts`, `fanslyMirrorPick.test.ts`, `fanslyMirrorDoc.test.ts`):
  - every section's `index` resolves;
  - unknown section, unknown sub, `__proto__` and `constructor` give `null`;
  - the title is "label: page";
  - `firstMymPage` follows flag and grants;
  - `routableMymPages` lists every key;
  - pick gives `picked`, `standIn` (no param, unknown id, dead pick, dead first Creator skipped) and `none`;
  - the document swaps text and attributes, sends avatar and banner through `/img?`, adds the rail style once over two runs, leaves placeholders with no `me` and fills them when `me` arrives, and puts `?creator=` on in-frame hrefs.
- **Route page, chrome and frame** (`@testing-library/react`; prior art `app/app/fansly-manager/[section]/[[...path]]/page.test.tsx`, `FanslyMirrorChrome.test.tsx`):
  - a mirror path renders the frame with the right `src`, and an unknown path throws `NEXT_NOT_FOUND`;
  - with the flag off, "not available" shows and no `/users/me` read is sent;
  - the stand-in hint, NoCreators and the picker writing `?creator=` all work;
  - in-frame click routing works, and a failed `/users/me` shows no identity;
  - the bare group lands on the first child with `?creator=`.
- **Nav and flags** (`app/lib/nav.test.ts`, `useFlags.test.ts`, `service/tests/test_applied_settings.py`, `test_settings_api.py`, `scripts/proxy-health/test_flags_off.py`):
  - the 9-entry outline and order, every child flagged, and each permission a `PERMISSION_PAGES` page;
  - a denied alias hides the child and `deniedPage` answers for the href and a descendant;
  - `mym_manager` is true when the blob does not set it and false when the blob stores false;
  - the mirror-absent env forces it off;
  - `flags_off` lists it as default-on.
- **Mock stack** (`scripts/mym-mirror-check/`; prior art `scripts/fansly-mirror-check/README.md`), on the Derived fixture first, then on the real tree:
  - `render.py`: every routable page and State renders, wires reach their targets, no request goes off localhost, no non-GET, no 404 or page error, and no leak kind in the rendered text;
  - `navigate.py`: rail hidden, top bar kept, `?creator=` kept, A → B switch with B's `/users/me` held 2 s never showing A, bare group landing, flag-off and denied deep links with no iframe;
  - `clickall.py --strict --strict-states`, which counts a `disabled` control as `platform-disabled` and fails a control unreachable at phone that the Inert list does not name;
  - `closers.py`, which fails an interactive State whose Closers are all unreachable and skips a passive State;
  - `navigate.py` also checks that the frame's first-painted background is light with the app in dark mode;
  - plus the negative controls in story 53.
- **Real path** (verify-app `--mym`; prior art `drive.py up --fansly`, `scripts/demo-shots/fansly_nova.py`): screenshots and side effects as in story 56.
- **Watch** (`scripts/proxy-health` pytest): `mym_mirror_errors` is in `WATCH_CHECKS`, and its SQL filters `source = 'browser'` and `/mym-manager/`.
- **Capture**: the rig's own `gate.py audit` and `gate.py manifest` exit codes are the oracle for the sitting, and Phase 1's rig tests (`fansly/test_capture_gate.py`, `test_capture_drive.py`) cover the per-site rig. This Phase's two rig fixes are tested there too:
  - a skip and an asset from a failed session are absent from the manifest;
  - `assets` exits non-zero when a fetch fails.

## Acceptance
```sh
set -euo pipefail  # [logged-in]
cd "$(git rev-parse --show-toplevel)"  # [logged-in]
test -x venv/bin/python && test -d app/node_modules  # [logged-in]
CAPTURE_SITE=mym venv/bin/python fansly/capture/gate.py plan --check --plan fansly/capture/mirror_plan.mym.json  # [pre-login] Phase 1 handoff: 90 errors on today's rig
grep -q 'Tracer facts' docs/mym-mirror-routes.md  # [logged-in] Phase 1 handoff
# manual: [logged-in] owner/coordinator populate the Sandbox creator and fan per story 1-4 (ungated, no purchase, English UI)
# manual: [logged-in] coordinator: pass A on CDP :9263 under the armed gate (CAPTURE_SITE=mym gate.py run --port 9263 ...; drive.py verbs per plan row; gate.py stop); every session's gate.py audit exits 0; CAPTURE_LOG entry, counts only
# manual: [certified] coordinator: pass B only if pass A left a "needs certification" skip or a missing row; exactly those rows, same root, audited
# manual: [certified] coordinator: CAPTURE_SITE=mym nice -n 10 venv/bin/python fansly/capture/gate.py manifest --plan fansly/capture/mirror_plan.mym.json exits 0 and manifest.json's skipped[] holds no "needs certification" reason (count only), then nice -n 10 node scripts/mym-mirror.mjs publishes; tree committed on the PR branch
git diff --quiet "$(git merge-base HEAD origin/main)" -- scripts/fansly-mirror.mjs scripts/fansly-mirror app/lib/platform.ts  # [logged-in]
(cd app && pnpm exec vitest run lib/mymMirrorGenerator.test.ts lib/fanslyMirrorGenerator.test.ts)  # [logged-in]
(cd app && pnpm exec vitest related --run lib/mym-mirror-route.ts lib/mymMirrorPick.ts lib/mymMirrorDoc.ts components/mym-manager/MymMirrorChrome.tsx components/mym-manager/MymMirrorFrame.tsx app/mym-manager/layout.tsx app/mym-manager/page.tsx 'app/mym-manager/[section]/[[...path]]/page.tsx' lib/nav.ts components/shell/useFlags.ts lib/appliedSettings.ts)  # [logged-in]
(cd app && pnpm exec tsc --noEmit)  # [logged-in]
if grep -nE 'useWatcherAccounts|useOfManagerAccounts|WatcherScope' app/components/mym-manager/*.tsx app/lib/mymMirror*.ts app/lib/mym-mirror-route.ts; then exit 1; fi  # [logged-in]
if grep -nE 'relay\.(post|put|patch|delete)\(' app/components/mym-manager/*.tsx app/lib/mymMirror*.ts app/lib/mym-mirror-route.ts; then exit 1; fi  # [logged-in]
venv/bin/python scripts/run_tests_parallel.py service/tests applied_settings -j 8  # [logged-in]
venv/bin/python scripts/run_tests_parallel.py service/tests settings_api -j 8  # [logged-in]
venv/bin/python scripts/run_tests_parallel.py --pytest scripts/proxy-health -j 8  # [logged-in]
grep -q 'mym_mirror_errors' scripts/proxy-health/watch.py  # [logged-in]
grep -E '^MIRROR_STAGING_PATHS=' .claude/skills/public-sync/leak-check.sh | grep -q 'mym'  # [logged-in]
grep -qx 'app/public/mym-mirror.tmp/' .gitignore  # [logged-in]
venv/bin/python scripts/comment_budget.py --check  # [logged-in]
nice -n 10 venv/bin/python -m pytest -q fansly/test_capture_drive.py fansly/test_capture_gate.py  # [logged-in]
grep -q 'key: "mym"' app/lib/platform.ts  # [logged-in] Phase 5 landed; the app and Mock stack lines below need it
mkdir -p .scratch/mym-mirror-check/lib-backup && cp app/lib/mym-mirror-pages.ts app/lib/mym-mirror-build.ts .scratch/mym-mirror-check/lib-backup/  # [logged-in]
test ! -e app/public/mym-mirror || mv app/public/mym-mirror .scratch/mym-mirror-check/aside-tree  # [logged-in]
restore() { rm -rf app/public/mym-mirror; test ! -e .scratch/mym-mirror-check/aside-tree || mv .scratch/mym-mirror-check/aside-tree app/public/mym-mirror; cp .scratch/mym-mirror-check/lib-backup/*.ts app/lib/; pkill -f 'next dev --webpack -p 3093' || true; }  # [logged-in]
trap restore EXIT  # [logged-in]
(cd app && nice -n 10 pnpm test:run)  # [logged-in]
nice -n 10 venv/bin/python scripts/mym-mirror-check/derive_fixture.py  # [logged-in]
X=.scratch/mym-mirror-check/fixture-capture  # [logged-in]
nice -n 10 node scripts/mym-mirror.mjs --capture "$X" --plan "$X/mirror_plan.json" --out app/public/mym-mirror --lib app/lib  # [logged-in]
(cd app && PORT=3093 nice -n 10 pnpm exec next dev --webpack -p 3093 > ../.scratch/mym-mirror-check/next-3093.log 2>&1 &)  # [logged-in]
for _ in $(seq 1 90); do curl -sf -o /dev/null http://localhost:3093/login && break; sleep 2; done  # [logged-in]
PORT=3093 nice -n 10 venv/bin/python scripts/mym-mirror-check/render.py --capture "$X" --plan "$X/mirror_plan.json"  # [logged-in]
PORT=3093 nice -n 10 venv/bin/python scripts/mym-mirror-check/navigate.py --strict  # [logged-in]
PORT=3093 nice -n 10 venv/bin/python scripts/mym-mirror-check/clickall.py --capture "$X" --plan "$X/mirror_plan.json" --strict --strict-states  # [logged-in]
PORT=3093 nice -n 10 venv/bin/python scripts/mym-mirror-check/closers.py  # [logged-in]
neg() { if PORT=3093 nice -n 10 venv/bin/python "$@" > .scratch/mym-mirror-check/neg.log 2>&1; then exit 1; fi; grep -q '^NEGATIVE .*: caught' .scratch/mym-mirror-check/neg.log; }  # [logged-in]
R=scripts/mym-mirror-check  # [logged-in]
for sw in --plant-euro --plant-remote-img --empty-table --plant-ip --plant-name; do neg $R/render.py --capture "$X" --plan "$X/mirror_plan.json" $sw; done  # [logged-in]
neg $R/navigate.py --frame-flag-off  # [logged-in]
neg $R/closers.py --viewports desktop --plant-dead-closer && neg $R/closers.py --viewports phone --plant-dead-closer  # [logged-in]
restore; trap - EXIT  # [logged-in]
test -d app/public/mym-mirror/pages  # [certified]
node scripts/mym-mirror.mjs --check  # [certified]
mv app/public/mym-mirror .scratch/mym-mirror-check/aside-tree && trap restore EXIT  # [certified]
nice -n 10 scripts/run-tests.sh  # [certified] story 57, tree aside
restore; trap - EXIT  # [certified]
# manual: [certified] coordinator: start Next on 3093 on the real tree and run render.py, navigate.py, clickall.py --strict --strict-states and closers.py with --capture ~/Downloads/mym-live-capture --plan fansly/capture/mirror_plan.mym.json; all exit 0; counts only in the report
D=scripts/verify-app/drive.py  # [certified]
nice -n 10 $D up --mym && $D doctor  # [certified]
$D login --as owner  # [certified]
$D goto '/mym-manager/profile'  # [certified]
$D screenshot --path mym-profile-light.png && $D screenshot --phone --path mym-profile-light-phone.png  # [certified]
# manual: [certified] repeat for /mym-manager/chat, /mym-manager/cloud, /mym-manager/settings, then set dark (on the phone page too) and repeat all four; plus one State trigger + settled screenshot
SEED=$(PYTHONPATH=scripts/demo-shots venv/bin/python -c 'import mym_seed; print(mym_seed.ACCOUNT_ID)')  # [certified]
$D reads --match 'users/me' | SEED="$SEED" venv/bin/python -I -c 'import json,os,sys; a=[r["account"] for r in json.load(sys.stdin)["reads"]]; assert a and set(a) == {os.environ["SEED"]}, a'  # [certified]
# manual: [certified] in the frame the avatar src starts with /img? and naturalWidth > 0
$D down  # [certified]
nice -n 10 scripts/run-tests.sh  # [certified] story 57, tree in place
```

## Depends on
- **Phase 1** (Mirror rig, plan and tracer): the MYM per-site rig fields, adopted from the Fanvue thread (plan file, required list, path-template On-open fakes, identity and unread readers, thread path guard, bundle-hash regex); the creator Chrome :9263 signed in with `/creators/me` checked; a passed gate self-test; a passed tracer; the fan identity reader and MYM's user-media hosts; and MYM's Tracer facts in `docs/mym-mirror-routes.md` (Phase 1 story 35). Nothing in this Phase starts before the Tracer facts exist and `CAPTURE_SITE=mym gate.py plan --check --plan fansly/capture/mirror_plan.mym.json` exits 0. Today it prints `plan BROKEN: 68 pages, 100 states, 90 error(s)` (adversary, measured in the review workspace).
- **Phase 1** (ticket 08) and **Phase 3** (Relay auth, session and signer): the `/creators/me` value shape (Phase 1 story 19), the id key (Phase 3 story 31), the client `me()` (Phase 3 story 21) and the MYM session-file schema that verify-app's seed writes. Needed only for stories 45, 55 and 56.
- **Phase 4** (Relay capture loop, Shim and Live connection): the MYM Shim's identity method (Phase 4 story 49, `[logged-in]`). Needed for stories 45, 55 and 56.
- **Phase 5** (registry, app table, `/img`): the Relay registry entry, the `mym` row in `app/lib/platform.ts` and the `/img` allowlist for MYM media hosts (Phase 5 story 33). `usePlatformAccounts("mym")`, `PLATFORM_NAV.mym`, verify-app's seeded Creator, the in-frame avatar through `/img`, and every Mock stack check that runs through the app shell need them. Phase 5 adds `PLATFORM_NAV.mym = []` (the `Record<Platform, …>` type forces a key); this Phase replaces it with `MYM_NAV` once the row lands, which links the switcher's mym row to `/mym-manager/*`. The MYM Relay + API thread lands Phase 5's row; the MYM Manager thread's app wiring waits for it. The capture, the generator with its CLI tests and Derived fixture, and the pure route, pick and document functions do not wait for Phases 3–5. The app wiring and the Mock stack proofs (stories 35–56) wait for Phase 5.

## Out of Scope
- Read-only data on mirror pages and writes (recipe steps 7 and 8): the plan puts them in their own runs; this Phase is static + identity.
- Binding `data-oi-count` tags to API fields (recipe rule 9): it needs the Shim's field names (Phase 4) and belongs with step 7's data run. The tags themselves ship here (Implementation Decisions, *Counts*).
- A dark MYM theme or a dark-boot script, `dark.py` and dark capture rows: MYM has no dark theme (measured, `docs/mym-mirror-routes.md`); inventing one would not be a copy.
- A fan-side mirror (`mym.fans`, Chrome :9264 capture): the creator plan excludes it, and owner question 6 is open; YAGNI.
- NN Nouvelle Grotesk: fan side only.
- New per-site rig code (a viewport verb, new gate fields): the rig is Phase 1's and the Fanvue thread's, and phone rows skip without a viewport verb. Only the two site-neutral fixes in stories 14 and 15 are this Phase's.
- Built pages for MYM (Fansly's four): MYM has no Relay data to build them on yet.
- A shared mirror guard or shared app mirror modules across Platforms: ADR-0066 defers it until drift is seen (only `withCreator` is imported, since it is Platform-neutral).
- Proof purchases and populated incomes or delivered Privates: Phase 5's revenue step owns the ≤$30 spend.
- Deploys, AE flag writes, public-repo forwards and the WATCH.md line: never in this run (plan constraint); the watch check ships in the PR, and the line is appended after a later AE deploy.
- Editing `app/lib/platform.ts`, `PlatformSwitcher`, the registry, `/img`, or the MYM Shim (its identity method is Phase 4 story 49): Phases 4 and 5.
- An OF-style Read-only note on Inert controls: ADR-0079 precedent.
- A slop run: no volume or concurrency in this Phase (CLAUDE.md opt-in rule).

## Further Notes
- The plan's one sitting gets a second pass only if certification blocks rows, all into one root. Publishing waits for a complete manifest with no `needs certification` skip.
  ASSUMPTION: rung 3 (glossary "Capture manifest": publish only when every entry produced a page; `mirror.py:235`: a re-saved entry replaces a skip). Overturned if the owner wants a partial mirror shipped after pass A. Then the non-optional certification-only rows would need marking optional in the plan file.
- The creator UI is captured in English, with the language set by hand before arming.
  ASSUMPTION: rung 3 (the app's copy is English). Overturned if the owner wants MYM's French UI, as French creators see it.
- Roboto ships with its licence header. Font Awesome 6.5.2 Free icons stay hidden until the owner answers question 4.
  Rung 2: recipe rule 5 (`docs/platform-mirror-recipe.md:22`). Reversible, since unhiding is one generator switch, whereas a published file cannot leave public history (ADR-0067's note). The owner's yes on question 4 unhides them.
- Legacy Symfony pages are captured in the same sitting (owner question 5).
  ASSUMPTION: rung 2 reading of the plan file, which carries all 19 rows as non-optional except two. Overturned if the owner wants SPA-only first. Then those rows become optional and skip.
- Nav order is MYM's own (Profile, Chat, create menu, Cloud, Studio, Statistics, Notifications, Settings), not Infloww's.
  ASSUMPTION: rung 5. No Infloww MYM menu evidence exists, unlike Fansly's `fanslyMenu`. Overturned by an Infloww MYM menu capture.
- Studio is gated by `/of-manager/collections`, and payouts and payment methods sit under Settings with `/of-manager/settings`.
  ASSUMPTION: rung 3 (Fansly maps lists and subscriptions to Collections; MYM files payouts under Settings). Overturned if the owner wants payouts behind `/of-manager/bank`. Then payouts gets its own nav child.
- App modules are per-Platform siblings (route, pick, document, chrome, frame), not one shared module set.
  ASSUMPTION: rung 3 (the Fansly Manager added siblings beside the OF mirror's). Overturned if Fanvue's mirror lands with a shared set, or a reviewer prefers one now. Then the Fansly modules gain a site config and MYM becomes a config.
- The frame keeps MYM's light look in app dark mode, on a light frame background.
  ASSUMPTION: rung 5. Overturned if the owner wants a synthesized dark copy.
- The phone rows are captured only if Phase 1's rig has a viewport verb.
  ASSUMPTION: rung 5. The rows are optional, and the app's phone screenshots prove the reflow. Overturned if the phone screenshots show a layout the desktop CSS cannot give. Then a viewport verb is added in a rig ticket.
- The Inert list gains a `platform-disabled` kind.
  ASSUMPTION: rung 2. The recipe's step-5 wording "disabled by the platform" names it. Overturned if the owner reads "disabled by the platform" as the existing `not-mirrored`.
- Mock stack port 3093, not Fansly's 3091.
  ASSUMPTION: rung 5. Parallel Fansly runs keep 3091. Overturned by a port clash.
- A row that needs a purchase is captured empty or proposed, or skipped.
  ASSUMPTION: rung 2 (plan constraint: Proof purchases only at the revenue step). Overturned if the owner allows a purchase earlier.
- The MYM Shim's identity method (`/creators/me` → `OfMe`) is Phase 4 story 49; this Phase consumes it (rung 2, coordinator 2026-11-30).
- Passive States (empty, loading, badge) get no opener wire, and the closer proof skips them.
  ASSUMPTION: rung 1 (their plan openers are conditions, not selectors, in `mirror_plan.mym.json`) and rung 5 for the treatment. Overturned if the Tracer facts name a control that opens one, and then it is wired like any State.
- verify-app's `/users/me` comes from a browser fixture built by the Shim's own mapping, not from a local Relay with a stubbed MYM upstream.
  ASSUMPTION: rung 3 (`drive.py up --fansly`, `scripts/fansly-mirror-check/mocks.py:43-56`). Overturned if Phase 4's Shim can run in verify-app's Relay against a refusing upstream stub with no new hooks in `service/`. Then the read goes through the Relay.

## Review
Reviewer: codex (gpt-6.2-sol, reasoning high, read-only sparse workspace), 2026-11-30. There were two calls, blind (B) and draft (D). Both exited 0 with fresh, non-empty output. Tally: 12 accept, 12 partial, 3 reject, 0 needs-human.

- B1 **partial**: B1 said the tracer list and tracer marks disagree, with Push and Settings missing and Incomes added. Phase 1 story 12 resets the marks to the plan's list, so that part is Phase 1's. Stories 6 and 7 now name those marks and no longer call `/app/incomes` the tracer.
- B2 **accept**: B2 said the Phase 1 handoff is incomplete in today's rig: `gate.py plan --check` on the MYM plan gives 90 errors, an unarmed :9263 guard returns no refusal, and thread nav with no unread observation is allowed. That plan check and the Tracer facts grep are now preflight lines in Acceptance and gates in Depends on.
- B3 **partial**: B3 offered alternatives: one sitting with audited batches, SPA-only, or offline replay. The spec keeps one sitting, and its per-session audits already act as the batches. SPA-only would drop 19 plan rows. Pass B now runs only on need (see D1).
- B4 **accept**: B4 said a blanket copy of the Fansly generator imports Fansly's single-build rule, Angular selectors and `bright-theme`. Story 19 and the Solution now replace those rules, with build per family, Tracer-facts selectors and the MYM id shape.
- B5 **accept**: B5 said the app cannot be found or picked without Phase 5's Platform row. The fix is the same as D6.
- B6 **reject**: B6 asked for seeding, required rows, reasoned skips and confirmation pages kept optional. Stories 1, 3, 10 and 12 already cover these, and the confirmation rows are already optional in `mirror_plan.mym.json`.
- B7 **partial**: B7 asked for creator-side unread baselines, legacy GET side effects and the coordinator's fan-cookie fact.
  - Story 6 now asks for the baseline and closing `/app/chat` observations (`audit.py:91-118`).
  - Legacy open-time writes stay on Phase 1's On-open list, with the Gate audit as the oracle.
  - The fan-cookie fact proves only the fan side. It is used here only to name `fans_access_token` and `fans_refresh_token` in the guard (story 27).
- B8 **accept**: B8 said the manifest admits skips and assets from failed sessions, that a `media.prod-v2` SVG passes `asset_wanted`, and that `assets` returns 0 after failed fetches. Stories 14 and 15 and Owns now carry two site-neutral rig fixes, the user-media hosts come from Phase 1, and the generator refuses user-media assets.
- B9 **reject**: B9's list of output and app requirements (planted leaks, a strict sweep, flag-off and denied deep links, the stand-in rules) is already stories 26–29 and 37–47.
- B10 **partial**: the seam B10 proposed (manifest → generator → real Next shell) is the spec's. The one gap it found, a first-paint check, is now in story 47 and the `navigate.py` seam.
- B11 **partial**: of B11's three falsifiers, app independence is confirmed by `app/lib/platform.ts:15-58` and handled under D6. The read-only-capture and static-fidelity falsifiers are already the Gate audit and `render.py` oracles, so nothing changes for them.
- D1 **accept**: D1 said a mandatory certification pass is not what the plan asked for, and that a required row cannot be skipped (`drive.py:332-333`). The Solution, stories 10, 11 and 17, the Two-passes decision and Acceptance now make pass B conditional. A required row stays missing and is logged by plan id. Publish also requires zero `needs certification` skips, because `complete` accepts any reasoned optional skip (`mirror.py:233-260`).
- D2 **partial**: D2's tracer-list mismatch is real in the plan JSON, but Phase 1 story 12 owns the marks. The Phase 2 wording is fixed (same as B1).
- D3a **accept**: D3a said shipping the Font Awesome icons breaks recipe rule 5 (`platform-mirror-recipe.md:22`), a rung-2 written rule. Story 30 and Further Notes now hide the icons until owner question 4 is answered, and Roboto ships because it is not an icon font.
- D3b **partial**: D3b cited rule 9's tags from day 1. The new *Counts* decision tags every faked count `data-oi-count`. Binding each tag to an API field stays in step 7, because the field names are Phase 4's and Fansly shipped no tags either (`grep -rn oi-count scripts app` is empty).
- D4a **reject**: D4a called the watch check scope creep. The repo's CLAUDE.md "Post-deploy watch" says "no fitting check → add one in the same PR", and the WATCH.md line itself is still deferred to the deploy.
- D4b **partial**: D4b called the Shim identity fallback scope creep. The gap is real: no Phase 4 or 5 spec names an identity method (grep). This Phase now owns it outright instead of as a fallback, on Phase 4's Shim class.
- D5 **partial**: D5 said the visible rig is still Fansly-only (plan default, readers, two unread observations, creator and fan roles). The per-site fields are Phase 1's, whose stories 22 and 24 add the readers. This spec now names the fan identity reader and the user-media hosts. It also moves Tracer facts to `docs/mym-mirror-routes.md` (Phase 1 story 35), because `RECIPES.md` was wrong, and adds the preflight.
- D6 **accept**: D6 said `usePlatformAccounts("mym")` does not type-check before Phase 5 (`platform.ts:15-43`), that a `mym` account reads `unknown` (`platform.ts:53-58`), and that `/img` refuses MYM hosts. The Platform-key contract, Order, Depends on (Phase 5, including the `/img` allowlist) and a `grep 'key: "mym"'` line in Acceptance now make the app wiring and the Mock stack proofs wait for Phase 5.
- D7 **accept**: D7 said the "Phase 3 scrubbed shape fixture" is not in Phase 3's spec. Depends on and the Identity read now cite Phase 1 story 19 (the value shape), Phase 3 story 31 (the id key) and Phase 3 story 21 (`me()`).
- D8 **accept**: D8 said the copied single-build contract fails on SPA plus legacy (`fansly-mirror.mjs:367-371`, `mirror.py:191-193`). There is now a build per family, plus a CLI test with two hashes.
- D9 **accept**: D9 said a redirect landing such as sign-in could publish under the plan key, since save accepts redirects (`drive.py:119-125`) and `landsOwn` runs only on `NOT_CAPTURED` rows (`not-captured.mjs:8-13`). A new Landing rule in story 19 and a test now cover it. The failed-session half is fixed as in B8.
- D10 **accept**: D10 said user media can reach the assets and missing assets can return 0. Story 14 and the guard now cover both (same as B8).
- D11 **partial**: D11 asked for passive States, a `platform-disabled` classifier and a strict fail on unreachable phone controls and closers.
  - Accepted: stories 31, 36, 37 and 38 and the seams now cover all three.
  - Rejected: keeping Confirm/Save inert instead of closing. In a static copy they write nothing, and `wire.mjs:5-7` COMMIT-as-closer is house precedent.
- D12 **partial**: D12 said the guard self-test checks only the union of plant kinds, and that names and free-text plants are missing.
  - Accepted: story 28 and the CLI seam now test each plant alone, with fan, agency and free-text plants.
  - Rejected: names in an input-free `--check`. The committed tree holds only placeholders, and the identity-aware guard runs at publish.
- D13 **accept**: D13 found that `python -I` breaks the checks' sibling imports (measured `ModuleNotFoundError`), that the negative-control wrappers pass on any crash, that four of seven controls were missing, and that run-tests.sh ran after the tree was restored. Acceptance now drops `-I` for repo scripts, requires a `NEGATIVE <switch>: caught` line and runs all seven controls. It also runs run-tests.sh with the published tree aside and again with it in place (story 57).
- D14 **partial**: D14 made three points.
  - Accepted: the `len(set(a)) == 1` assertion passes with the wrong account (measured), so it now asserts the seed's `ACCOUNT_ID`.
  - Accepted: settled screenshots cannot prove there is no flash, so there is a first-paint check (story 47).
  - Rejected: the browser fixture bypassing the Relay. The fixture is Fansly precedent, recorded as an ASSUMPTION in Further Notes.

### Six hats
Six-hats over the whole set, 2026-11-30; coordinator decisions 1-11 of the same day are rung 2. Labels: W White, K Black, G Green.
- W1 certification is the real gate (set): **accept** — applied here too, since every gate session's audit needs a thread (Phase 01 Certification gate): capture stories 1, 2, 5-8, 10, 12, 13 and 16 are `[certified]`, pass A runs on the certified creator, and the tier line says the whole Phase follows certification in practice.
- K2 this Phase's app wiring needs Phase 05's `platform.ts` row while Phase 05 called it independent, and this Phase edited Phase 04's Shim: **accept** — Depends on and Contracts now agree with Phase 05 (Phase 05 lands the row with `PLATFORM_NAV.mym = []`; this Phase replaces it with `MYM_NAV`); the identity method moved to Phase 04 story 49 and the ASSUMPTION is gone.
- G2c move the Shim identity method into Phase 04: **accept** — same as K2.
