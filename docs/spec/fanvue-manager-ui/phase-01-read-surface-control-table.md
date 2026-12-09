# Phase 01 — Read surface + Control table

**Objective.** Manager pages have one typed `FanvueReads` interface with two implementations (the Relay adapter over the decided typed routes, and the synthetic Fixture provider), and one pure static Control table gives every known Manager control a Control status derived from the Gap table through Capability presentation, all proven by vitest tables.

## Problem Statement

An operator opening the Fanvue Manager needs every page to show the creator's real Fanvue data, and every control to say honestly whether it works, is greyed with a reason, or is absent. Today nothing in the app can read a Fanvue creator: there is no `fanvue` Platform row, no Fanvue reads, and no data at all until the Relay's Fanvue Shim lands. Page builders (Phases 02 and 03) cannot start without data, and without one table of statuses a control can ship dead or silently broken, which ADR-0081 forbids.

## Solution

Manager pages read only through `FanvueReads`, a small typed interface whose methods are the decided Read surface routes (`.scratch/fanvue-manager-ui/relay-read-surface.md`, Relay ticket 12): the existing OF-shaped `/api/of/v2/*` routes and the `/admin/*` routes, answered by the Fanvue Shim with today's OF response shapes. In tests, dev and verify-app the same interface is served by the Fixture provider with made-up identities, and it can play every page state (data, empty, loading, error, Lacks refusal, relink). Every control the Manager knows about (one nav entry per In-scope route and each Gap-table feature's control on its page) has a row in the Control table; its status comes from what backs it (a read, a write, or a read the Relay has no route for yet) and from Capability presentation for what the Official API lacks. The operator sees wired controls work, greyed controls explain themselves, and hidden controls only where a disabled one makes no sense.

## User Stories

1. As a Manager page builder, I want one typed `FanvueReads` interface whose methods name the Read surface reads (me, chats, messages, chat media, vault lists, vault media, lists, list users, schedules, mass messages, notifications, notification count, revenue, payout stats, earnings chart, top spenders, subscribers chart, tracking links), so that pages never build Relay paths themselves.
2. As a Manager page builder, I want each method to return the OF response type the app already declares for that route, so that I can reuse existing rendering knowledge and the Fanvue Shim's OF-shaped JSON type-checks as is.
3. As the Relay adapter, I want each `/api/of/v2/*` read to go through `relay.get` with the creator's account id as `X-Account-Id`, so that the Relay routes it to the Fanvue Shim exactly like OF and Fansly reads.
4. As the Relay adapter, I want each `/admin/*` read to carry the creator's account id the way today's callers of that route do, so that the Relay scopes it to the creator.
5. As the owner, I want the adapter to issue only GET requests, so that this effort can never write to Fanvue.
6. As the owner, I want the adapter never to ask for `refresh` on a read, so that page mounts do not burn the creator's 200 points per 60 s budget.
7. As a Manager page builder, I want one pure failure classifier that turns any read error into `lacks(reason)` (a `501` whose detail starts `platform_lacks:`), `relink` (a `502` whose detail's `upstream_status` is `reauth_required`) or `error`, so that every page shows the greyed, relink or Retry state the same way.
8. As a Manager page builder, I want a query-options helper over `FanvueReads` with the same defaults as `mirrorQuery` (60 s stale time, no retry, disabled without an account), so that pages read the way the OF and Fansly Managers do and the Fixture provider plugs in underneath.
9. As a Manager page builder, I want a provider that hands pages the `FanvueReads` for an account id (Relay adapter by default, Fixture provider when the dev knob is set or a test wraps it), so that no page decides where data comes from.
10. As a developer running dev or verify-app before the Relay lands, I want one env knob that switches the Manager to the Fixture provider, so that every Manager page renders synthetic data on the throwaway stack (Phase 05).
11. As a test author, I want the Fixture provider to answer every `FanvueReads` method with deterministic synthetic data in today's OF shapes, with no network call, so that page tests are fast and stable.
12. As the owner, I want every identity in the Fixture provider to be made up (names prefixed `Fixture`, ids in a synthetic BigInteger alias range, the creator account id a fixed made-up lowercase UUID, no emails, handles or Fanvue URLs), so that no real identity enters the tree that ships to public.
13. As a test author, I want to set any method of the Fixture provider to empty, loading (never settles), error, Lacks refusal (with a given reason) or relink, so that Phases 03, 04 and 05 can render every page state without hand-made mocks.
14. As a test author, I want Fixture provider failures to be the same `RelayError`s the relay throws, so that the failure classifier treats fixture and real failures identically.
15. As a test author, I want one contract table run against both implementations, so that the Fixture provider can never drift from what the Relay adapter returns in shape.
16. As the owner, I want a `fanvue` Platform row with Lacks taken from the Gap table, so that shared app gating (`can`, `canAccount`, `canMethod`) knows what Fanvue lacks; this Phase consumes the row Relay ticket 11 adds and never adds its own.
17. As a Manager page builder, I want one Capability presentation seam inside the Control table module, so that the table reads `capabilityPresentation("fanvue", cap)` when Relay ticket 11 has landed, and a minimal compatible stub with the same output shape when it has not.
18. As a Manager page builder, I want one static Control table row per known control, with a stable id, its page (an In-scope route or the Manager nav), an own-words label and what backs it, so that every control's status has one home.
19. As a Manager page builder, I want a typed lookup of a row's Control status by id, where an id not in the table is a type error, so that a page cannot render a control without a row.
20. As an operator, I want a control backed by a Read surface read to be wired, so that it works.
21. As an operator, I want a write control to be greyed Not wired with a short reason, so that I see it is planned and that nothing will be sent.
22. As an operator, I want a read the Official API has but the Relay has no route for yet to be greyed Not wired, so that I am not shown an empty page as if it were real.
23. As an operator, I want a control whose Capability or area the Official API lacks to be greyed with its Lacks reason, the same `platform_lacks:` text the Relay refuses with, so that the app and the Relay say the same thing.
24. As an operator, I want a control hidden only where a disabled control makes no sense (fan-side pages, agency-admin pages under the creator-only scope, the developer portal), each with a recorded why, so that pages have no unexplained holes.
25. As Phase 04, I want each Not wired row to name what unparks it (`writes`, a later writes run, or `relay`, a Relay route), so that the not-yet list can be parked with reasons.
26. As a developer, I want a vitest to fail when any In-scope route of the page inventory has no nav row, or a nav row names a route not in the inventory, so that the table and the inventory never drift.
27. As a developer, I want vitest tables to fail when a greyed or hidden row has no reason, a wired row names no read, a row names a read `FanvueReads` does not have, or two rows share an id, so that the table stays honest.
28. As a developer, I want a vitest table over the status derivation (hide, presentation hide, presentation grey, write, unrouted, read) so that the order of rules is pinned.
29. As a developer, I want a vitest to fail when a local Lacks name in the stub is also a shared `Capability`, so that when Relay ticket 11 adds a name it answers from one place only.
30. As the owner, I want the new modules to hold no Fanvue markup, CSS, fonts, icons or copied copy text, and nothing private, so that they ship to public unchanged.

## Implementation Decisions

- **Owns.**
  - *Fanvue reads* (`fanvueReads`, new, app lib): the `FanvueReads` interface, the Relay adapter factory, the failure classifier, the query-options helper, the reads provider and its hook, and the dev knob.
  - *Fixture provider* (`fanvueFixtures`, new, app lib): the synthetic `FanvueReads` factory and its state overrides.
  - *Control table* (`fanvueControls`, new, app lib): the row list, the status derivation, the typed lookup, and the Capability presentation seam with its stub.
  - Their three vitest files. Nothing else: not `platform`, not `relay`, not any existing hook, component or route.
- **Interfaces.**
  - `FanvueReads` (trimmed to the decision; parameter objects carry the query params today's caller of each route sends, such as `limit` and `offset`, and nothing Fanvue-specific):

    ```ts
    interface FanvueReads {
      me(): Promise<MeResp>;
      chats(p?: ChatsParams): Promise<OFChatsResp>;
      messages(fanId: FanId, p?: MessagesParams): Promise<OFMessagesResp>;
      chatMedia(fanId: FanId, p?: PageParams): Promise<ChatMediaResp>;
      vaultLists(p?: PageParams): Promise<VaultListsResp>;
      vaultMedia(p?: VaultMediaParams): Promise<VaultMediaResp>;
      lists(p?: PageParams): Promise<ListsResp>;
      listUsers(listId: string, p?: PageParams): Promise<ListUsersResp>;
      schedules(p?: PageParams): Promise<SchedulesResp>;
      massMessages(p?: PageParams): Promise<MassQueueResp>;
      notifications(p?: NotificationsParams): Promise<NotificationsResp>;
      notificationCount(): Promise<NotificationCounts>;
      revenue(p: RevenueParams): Promise<RevenueResp>;
      payoutStats(): Promise<PayoutStatsResp>;
      earningsChart(p?: ChartParams): Promise<EarningsChartResp>;
      topSpenders(p?: PageParams): Promise<TopSpendersResp>;
      subscribersChart(p?: ChartParams): Promise<SubscribersChartResp>;
      trackingLinks(): Promise<TrackingLinksResp>;
    }
    type ReadName = keyof FanvueReads;
    ```
    Each response type is the existing exported app type for that route (relay types such as `OFChatsResp`, `OFMessagesResp`, `VaultMediaResp`, `VaultListsResp`; hook-exported types where a hook owns the route). Where today's caller keeps its type private (as the Fansly Manager's earnings rows), the reads module declares a minimal type with only the fields Manager pages read; it never edits the existing module to export it.
  - `relayFanvueReads(accountId): FanvueReads`: each method is one `relay.get` on its route, `/api/of/v2/*` with `{ accountId }` (which sets `X-Account-Id`), `/admin/*` with the creator's `account_id` as today's callers of that route pass it. No `refresh`, no `priority: "background"`, no cell options, no POST/PUT/PATCH/DELETE. `RelayError`s pass through unchanged.
  - `readFailure(err): { kind: "lacks"; reason: string } | { kind: "relink" } | { kind: "error" }`, pure. `lacks` when status is 501 and the detail text starts `platform_lacks:` (the reason is that text verbatim); `relink` when status is 502 and the body's detail `upstream_status` is the string `reauth_required` (`RelayError.upstreamStatus` keeps numbers only, so the classifier reads the body); everything else `error`.
  - `fanvueQuery(reads, accountId, name, ...args)`: react-query options with key `["fanvue-manager", accountId, name, ...args]`, `staleTime` 60 s, `retry: false`, `enabled` only with an account id (the `mirrorQuery` defaults).
  - `FanvueReadsProvider` and `useFanvueReads(accountId): FanvueReads`: the context value is a factory `(accountId) => FanvueReads`; the default factory is `relayFanvueReads`, replaced by the Fixture provider when `NEXT_PUBLIC_FANVUE_FIXTURES` is `"1"` (read at call time, as `NEXT_PUBLIC_FANSLY_MIRROR_ABSENT` is) or when a test wraps the provider.
  - `fixtureFanvueReads(overrides?): FanvueReads`, where `overrides` maps a `ReadName` to `"empty" | "loading" | "error" | { lacks: string } | "relink"`. Failures are `RelayError`s with the bodies the relay builds (501 detail `platform_lacks:<reason>`, 502 detail `{ upstream_status: "reauth_required" }`, 503 for `error`); `loading` never settles; `empty` returns the shape with no rows. `FIXTURE_ACCOUNT_ID` is exported for Phases 02 to 05.
  - Control table:

    ```ts
    type ControlRow = {
      id: string;                       // unique: `${page}#${control}`; nav rows `nav#${route}`
      page: InScopeRoute | "nav";
      label: string;                    // our own words, never Fanvue's copy
      backs: readonly ReadName[] | "none" | "write" | "unrouted";
      cap?: FanvueCap;                  // what the Official API may lack, via presentation
      hide?: string;                    // why no disabled state makes sense
    };
    type ControlStatus =
      | { status: "wired" }
      | { status: "greyed"; kind: "lacks"; reason: string }
      | { status: "greyed"; kind: "not_wired"; reason: string; park: "writes" | "relay" }
      | { status: "hidden"; reason: string };
    ```
    `FANVUE_CONTROLS` is declared `as const satisfies readonly ControlRow[]`, so `ControlId` is the literal union of its ids (house precedent: `PLATFORMS ... as const satisfies`). `controlStatus(row, present = fanvuePresentation): ControlStatus` is pure; `fanvueControl(id: ControlId): ControlStatus` is the lookup pages and Phase 04 call.
  - `fanvuePresentation(cap): { mode: "show" | "grey" | "hide"; reason: string | null }`: the one seam to Capability presentation (decision (c) below).
- **Schema.** None — no tables or migrations; the Control table is a static TS constant.
- **Contracts.**
  - Read surface (consumed, not changed): the route list in `.scratch/fanvue-manager-ui/relay-read-surface.md`, under `/api/of/v2` unless `/admin`: `/users/me`, `/chats`, `/chats/{alias}/messages`, `/chats/{id}/media`, `/vault/lists`, `/vault/media`, `/lists`, `/lists/{id}/users`, `/schedules`, `/messages/queue`, `/users/notifications` + `/count`, `/admin/stats/revenue`, `/payouts/stats`, `/earnings/chart`, `/subscriptions/subscribers/top`, `/subscriptions/subscribers/chart`, `/admin/of-tracking-links` (may answer `of_available: false`, which pages show as unavailable, not as an error). Responses are today's OF shapes; fan, message and media ids are BigInteger aliases; only the creator's account id is a UUID.
  - Refusals (consumed): `501 platform_lacks:<reason>` and `502` with `upstream_status: "reauth_required"`, mapped only by `readFailure`.
  - Lacks reason text: exactly the presentation's `reason`, which is the Relay's `platform_lacks:<reason>` text (house: raw `platform_lacks:` text is shown verbatim, `MassMessageComposer` status). Not wired reasons are short own-words whys; Phase 04 prefixes them `not wired: ` when shown.
  - Dev knob: `NEXT_PUBLIC_FANVUE_FIXTURES=1` (debug knob, off when unset).
- **(a) Read adapter: a thin `FanvueReads` over `relay.get`, not the main app's hooks.** The main hooks (`useChatList`, `useChatMessages`, `useVaultMedia`, `useStats`) carry cell routing, realtime, screen bundles, local caches and per-Platform gating, and cannot be served by a fixture without stubbing fetch; the Fansly Manager reads with `relay.get` directly (`FanslyLists`, `FanslyEarnings`) and the OF mirror through `mirrorQuery`. What is reused is the route paths, the OF response types and `relay.get` with `accountId`. There is no Fanvue-only adapter function and no passthrough: the decided Read surface has none, and the two coming typed routes (fan retention, spending) become two more `FanvueReads` methods when the Relay ships them.
  ASSUMPTION: Manager pages do not reuse the main app's data hooks (rung 3: the Fansly Manager's direct `relay.get` reads and the OF mirror's `mirrorQuery`); overturned if Phase 02 or 03 needs realtime inbox updates, which would then come from the main hooks behind the same interface.
  ASSUMPTION: `/admin/*` reads carry the creator through the `account_id` query parameter as `FanslyEarnings` and `useGrowth` do today, not the header (rung 3); overturned by the Relay's contract doc `docs/fanvue-read-surface.md` naming the header, a one-line change in the adapter.
  ASSUMPTION: each method's parameters are the OF/admin query params today's caller of that route sends (rung 3); overturned when the Relay's contract doc lists other params for a Fanvue account.
- **(b) Fixture provider: hand-written TypeScript typed by the OF response types**, not the OF mirror's JSON fixtures in `app/lib/__fixtures__/of` (their provenance varies and they carry OF-specific fields), so that the type checker catches shape drift and the no-identity rule is checkable. Synthetic data in the Northstar seed's style (owner 2026-12-02): creator `Serena Holt` / `serenaholt`, fans `First L.` with a username built from the first name; ids from a fixed alias range; dates fixed relative to a constant clock; avatars and media on the seed's reserved host (`demo-assets.invalid`, local `scripts/demo-shots/assets`), other URLs on a reserved example host; no emails, phone numbers, handles of real accounts or Fanvue URLs. Enough rows per read for paging and lists to look real on Tracer pages (Phase 02), and an empty variant for every read.
  ASSUMPTION: synthetic names follow the `Fixture …` style of the Fansly Manager tests and the OF mirror fixtures' `fan(101, …)` builder (rung 3); overturned if verify-app's "Northstar Studio" seed names should be reused for screenshots, which only changes strings.
  ASSUMPTION: dev and verify-app pick the Fixture provider through the `NEXT_PUBLIC_FANVUE_FIXTURES=1` debug knob, off when unset (rung 2: CLAUDE.md allows debug knobs to default off); overturned once the Relay serves Fanvue reads on the throwaway stack, when Phase 05 drops the knob.
- **(c) The `fanvue` Platform row and Capability presentation belong to Relay ticket 11; this Phase never edits `platform`.** Adding a row to `PLATFORMS` is visible app-wide at once: the sidebar Platform switcher lists it as selectable (`PlatformSwitcher` maps `PLATFORMS`), Add Creator offers it as a radio (`AddCreatorModal`), Platform notifications show a toggle (`PlatformSwitches`), and every `Record<Platform, …>` widens. Those depend on linking (Relay ticket 06) and on Phase 02's switcher entry, so a stub row here would clash with both. The clash rule, applied by the ticket at implementation time:
  - If `platform` exports `capabilityPresentation` and a `fanvue` row: `fanvuePresentation(cap)` delegates to `capabilityPresentation("fanvue", cap)` for every name in `CAPABILITIES`, and only area names (below) answer locally.
  - If not: `fanvuePresentation` answers from a local stub inside the Control table module with the same output shape: mode `grey`, reason `platform_lacks:<name>` (the Relay's `lack_reason` format) for each local Lacks name, `show` otherwise. When Relay ticket 11 lands, the stub's shared names are deleted and the seam delegates; nothing outside the Control table module changes.
  - Area names (Fanvue-only pages the Official API has no endpoint group for, which no other Platform needs as a Capability) stay local for good: `drops`, `my_ai`, `rewards`, `affiliate`, `pixel_tracking`, `account_security`, `notification_settings`, `privacy_settings`, `comment_controls`, `payout_settings`, `agency_connect`. (`app_store`, `language`, `help` dropped: Phase 03 hides those routes; `.scratch/fanvue-manager-ui/cross-spec.md` 13.)
  - Local stub Lacks among shared names, with Gap-table evidence (M measured, I inferred): `pin_message` (row 32, M), `notifications_read` (23, M), `restrict` (no endpoint group, I), `chat_search` (no message search, I), `filter_tips`, `filter_priority` (chat filters are unread/online/subscribers/lists only, I), `rich_text` (send body is plain text, I); plus names not yet in `CAPABILITIES`: `auto_follow` (30, M), `gif_search` (31, M), `message_react` (32, M), `locked_text`, `tagged_users` (5, M), `mark_all_read` (8, M), `payout_history` (36, M). This list is this Phase's proposal to Relay ticket 11, to be stated in the ticket's PR body for the coordinator to relay.
  ASSUMPTION: this Phase consumes Relay ticket 11's row and presentation and holds only a Control-table-local stub when they are absent (rung 4: additive and reversible over editing a shared table another thread owns); overturned if the coordinator assigns the `fanvue` row to this effort, then the stub list above becomes the row's `lacks`.
  ASSUMPTION: the inferred Lacks (`restrict`, `chat_search`, `filter_tips`, `filter_priority`, `rich_text`) hold (rung 5, from absence in api-gap.md §A); overturned by Relay ticket 04's Lack set or ticket 11's table, which the seam then follows.
  ASSUMPTION: area Lacks use `platform_lacks:<area>` text although no Relay op refuses with it, since no Relay op exists for those areas (rung 3: the `lack_reason` format); overturned if Relay ticket 11 words them otherwise.
- **(d) Control table.** Status derivation, first rule wins:
  1. `hide` set → `hidden` with that reason.
  2. `cap` set and presentation mode `hide` → `hidden` with its reason; mode `grey` → `greyed` `lacks` with its reason.
  3. `backs` is `write` → `greyed` `not_wired`, park `writes`, reason "read-only for now".
  4. `backs` is `unrouted` → `greyed` `not_wired`, park `relay`, reason "no Relay route yet".
  5. Otherwise (`none` or a read list) → `wired`.
  Rows this Phase writes (later Phases add rows for controls their layouts create; Phase 04 proves completeness against rendered pages):
  - One nav row per In-scope route in `docs/fanvue-mirror-routes.md` (the Creator routes table, duplicates such as the two `/queue/{isoDay}` rows merged). Wired, with the reads that back it: `/home` (me, payout stats, notifications, notification count; cross-spec.md 19); `/{username}`, `/myprofile/edit`, `/myprofile/edit/profile-info`, `/settings/account`, `/settings/account/info` (me); `/vault` (vault lists, vault media); `/queue`, `/queue/{isoDay}` (schedules, mass messages); `/messages`, `/messages?chat={chatUuid}` (chats, messages, chat media); `/mass-messages` (mass messages); `/lists`, `/lists/{smartList}`, `/lists/custom/{uuid}` (lists, list users); `/insights` (revenue, payout stats, earnings chart, subscribers chart); `/insights/top-spenders` (top spenders); `/notifications/{type}` (notifications, notification count); `/tracking-links` (tracking links); `/settings/payouts/earnings-and-payouts` and its `/list` (revenue, payout stats); menu hubs (`/settings`, `/settings/notifications`, `/settings/privacy-and-safety`, `/settings/creator`, `/settings/payouts`) as `none`. Hidden, with a why: fan-side `/feed`, `/following`, `/subscriptions`, `/wallet`, `/settings/payments` and its children; agency-admin `/settings/manager` and its children, `/settings/dashboard`, `/settings/leaderboard` (creator-only scope); `/dev`; and every other row Phase 03's route table marks hidden (cross-spec.md 13). Every other route is greyed: with an area or shared `cap` where api-gap.md §A has no endpoint group for it (for example `/drops*` → `drops`, `/my-ai*` and `/insights?tab=aiChatbot`, `/insights/ai-chatbot-fans` → `my_ai`, `/settings/payouts/history` → `payout_history`), else `unrouted` where the Official API has it but the Read surface has no route (for example `/post/{postUuid}`, `/settings/creator/automated-messages`, `/account-health`, `/checkout/links`), else `write` for pages that are only a form (`/create`, `/create/story`, `/messages/new`, `/post/{postUuid}/edit`, `/lists/smart/new`).
  - One row per Gap-table feature control on its page, for features with an operator-facing control: inbox list, open thread, unread and online filters, chat search (`chat_search`), tip and priority filters (`filter_tips`, `filter_priority`), mark read and mark unread (`write`), mark all read (`mark_all_read`), send, typing-free composer fields and PPV price (`write`), locked text (`locked_text`), tag users (`tagged_users`), GIF search (`gif_search`), react, like and pin message (`message_react`, `pin_message`), block (`write`), restrict (`restrict`), fan notes and nickname (`write`), mass send (`write`), mass history (mass messages), notification feed (notifications), notification mark-read (`notifications_read`), vault grid and folders (vault reads), vault upload and delete (`write`), earnings and stats tiles (revenue, payout stats, charts), top spenders (top spenders), tracking links list (tracking links), payout history (`payout_history`), follow and unfollow (`follow`).
  ASSUMPTION: Phase 01 writes the nav rows for every In-scope route and the Gap-table feature rows; rows for controls that exist only once a page is laid out come with that page in Phase 02 or 03, and Phase 04's sweep proves completeness (rung 5: a control cannot be named before its page is designed); overturned if the plan reviewer wants every control enumerated here first.
  ASSUMPTION: hidden is used only for pages that cannot apply to a creator-only account (fan-side, agency-admin, developer portal), and every other gap is greyed (rung 2: the owner's "gray out stuff we don't have … or hide it outright" with grey first, and the plan's creator-only agency scope); overturned per route by the owner.
  ASSUMPTION: nav rows are keyed by the route string as written in the page inventory (rung 3: the glossary's ASSUMPTION that a Manager page's path is `/fanvue-manager` plus its In-scope route); overturned if Phase 02's route map flattens paths, then only the `page`/id strings change.

## Testing Decisions

Seams, by module and public interface; tests check external behaviour only (requests seen by a stubbed `fetch`, resolved values, returned statuses), never internals.

- *Fanvue reads* at `relayFanvueReads`, `readFailure`, `fanvueQuery` and the provider/hook: one contract table of every `ReadName` with sample arguments and its expected request (path, query, method GET, `X-Account-Id` or `account_id` as decided), run with `fetch` stubbed via `vi.stubGlobal` and `jsonRes`; asserts no URL ever carries `refresh=1` and no non-GET method is ever used; a table of error bodies to `readFailure` kinds (501 `platform_lacks:x`, 501 other text, 502 `reauth_required`, 502 numeric upstream, 503, 404, a non-`RelayError`); the hook returns the relay adapter by default, the Fixture provider under `vi.stubEnv("NEXT_PUBLIC_FANVUE_FIXTURES", "1")`, and a wrapped test factory when provided.
- *Fixture provider* at `fixtureFanvueReads`: the same contract table, asserting every method resolves to its declared shape without calling `fetch`; every override state per method (`empty` has no rows, `loading` stays pending, `error`/`lacks`/`relink` reject with `RelayError`s that `readFailure` classifies as `error`/`lacks(reason)`/`relink`); an identity guard walking every resolved value: every name and username matches the `Fixture`/`fixture_` pattern, every id is in the alias range, the only UUID is `FIXTURE_ACCOUNT_ID`, and no string contains `@`, `fanvue.com` or a real-looking URL host.
- *Control table* at `controlStatus`, `fanvueControl` and `fanvuePresentation`: a derivation table over the five rules with a fake presentation; table invariants over `FANVUE_CONTROLS` (unique ids, greyed and hidden rows have reasons, wired rows name at least one existing `ReadName`, Not wired rows have a park); the nav rows' route set equals the Creator routes of `docs/fanvue-mirror-routes.md` read with `readFileSync` (prior art: `ofMirrorData.fixtures` reads captured files the same way); local Lacks names and `CAPABILITIES` are disjoint once Relay ticket 11 has landed (in stub mode the test pins the stub's own table instead); every Gap-table grade-`none` feature (rows 30–32, 36) appears as a greyed or hidden row.

Prior art: `components/fansly-manager/FanslyManagerPage.test.tsx` (stubbed `fetch`, `jsonRes`, `X-Account-Id` header check), `components/chat/fanDrawerForm.test.ts` (pure vitest tables), `lib/platform.test.ts` (Platform table tests), `components/shell/useFlags.test.ts` (`vi.stubEnv` on a `NEXT_PUBLIC_` knob).

## Acceptance

```sh
cd repo
test -f app/lib/fanvueReads.ts && test -f app/lib/fanvueFixtures.ts && test -f app/lib/fanvueControls.ts
(cd app && nice -n 10 pnpm exec vitest run lib/fanvueReads.test.ts lib/fanvueFixtures.test.ts lib/fanvueControls.test.ts)
(cd app && nice -n 10 pnpm exec vitest run lib/platform.test.ts components/shell/PlatformSwitcher.test.tsx components/setup/addCreatorWizard.test.ts components/fansly-manager/FanslyManagerPage.test.tsx)
(cd app && nice -n 10 pnpm exec tsc --noEmit)
(cd app && nice -n 10 pnpm exec eslint lib/fanvueReads.ts lib/fanvueFixtures.ts lib/fanvueControls.ts)
python3 scripts/comment_budget.py --check
! grep -n -i -E "api/fanvue|refresh: *true|fanvue\.com|\.woff|@font-face" app/lib/fanvueReads.ts app/lib/fanvueFixtures.ts app/lib/fanvueControls.ts
! grep -n -E "relay\.(post|put|patch|delete|uploadFile|uploadForm)\(" app/lib/fanvueReads.ts app/lib/fanvueFixtures.ts
# manual: before the ticket starts, check whether app/lib/platform.ts exports capabilityPresentation and a fanvue row (decision (c)); the PR body names which branch was taken
```

## Depends on

None — the Phase builds on today's `relay`, `platform` and response types. It consumes, without waiting for, Relay ticket 11 (`fanvue` Platform row, `capabilityPresentation`) and Relay ticket 12 (the decided Read surface); the stub and the Fixture provider stand in until they land.

## Out of Scope

- The `fanvue` Platform row, `CAPABILITIES` additions and `capabilityPresentation` itself: Relay ticket 11 owns them (decision (c)).
- Any `/api/fanvue/v1` passthrough or Fanvue-only adapter function: the decided Read surface has none.
- Fan-retention and spending reads: the Relay's two coming typed routes; they become `FanvueReads` methods when they ship.
- Realtime inbox updates (SSE, webhooks): read-only page loads only; the Official API's realtime is webhooks, not yet set up.
- Rendering anything, the `/fanvue-manager/*` route, nav, flag, identity, theme and Tracer pages: Phase 02.
- Building the remaining Manager pages and their page states: Phase 03 (it uses the Fixture provider's states).
- The marking helper, the Control sweep over rendered pages and the generated Control table doc: Phase 04.
- verify-app Fanvue mode and screenshots: Phase 05 (it sets the dev knob). No UI here, so no screenshots in this Phase.
- Reducers: no multi-state form in this Phase.
- Writes of any kind: read-only effort; every write row is greyed Not wired.
- Feature flag: none added here; `fanvue_manager` is Phase 02's.

## Further Notes

- The Read surface final shape replaced the provisional one mid-spec (coordinator, 2026-11-30): no passthrough, typed routes only, `501 platform_lacks:` and `502 reauth_required`, never `refresh` on mount. This spec follows the final shape; the glossary's **Fanvue-only read** entry and its ASSUMPTION in CONTEXT.md are now stale and should be dropped by the coordinator.
- ADR-0080's ASSUMPTION (OF-shaped routes, not Fanvue JSON) is confirmed by the decided Read surface.
- ASSUMPTION: the provider-plus-factory shape (`useFanvueReads(accountId)`) is enough for Phases 02 to 05 to swap data sources (rung 5); overturned if Phase 02 needs a scope-wide (all creators) read, which would add one method, not a second interface.
- ASSUMPTION: the `of_available: false` answer from tracking links is a page state (unavailable), not a Control status (rung 5: the table is static, the answer is runtime); overturned if Relay ticket 11 marks tracking links as a Fanvue Lack, then the row gets a `cap`.
- ASSUMPTION: the Control table keeps a page's nav row wired when any Read surface read backs part of the page, while unbacked parts get their own greyed rows (rung 5); overturned if Phase 03 wants a page greyed until all its main content is backed.
