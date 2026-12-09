# Phase 02 — Shell, route, nav, flag, identity, theme + tracer pages

**Objective.** With `fanvue_manager` on (the default), picking Fanvue in the Platform switcher opens `/fanvue-manager/home` on the app's own shell, the sidebar lists the Fanvue Manager entries, and the five Tracer pages (home, messages with an open chat, insights, vault, settings account) show the picked Fanvue Creator's name and avatar and render their Read surface data from `FanvueReads`, with loading, empty, error-with-Retry, lacks and relink states, in dark and light, on desktop and phone.

## Problem Statement
An agency running a Fanvue Creator has nothing in the app for Fanvue. The Platform switcher shows Fanvue as a disabled "Coming soon" row, there is no `/fanvue-manager` route, and there is no flag that would put one behind a switch. The OF and Fansly Managers cannot be copied here: their pages are captured copies of another platform's UI (ADR-0080). The other Phases need a route, a layout, a page registry and a first set of pages before they can fill in the remaining In-scope routes (Phase 03), check every control (Phase 04) or take screenshots (Phase 05).

## Solution
Fanvue becomes a pickable row in the Platform switcher, behind the per-Platform flag `fanvue_manager`. The flag is on unless an Agency stores it false. Picking it opens the Fanvue Manager: a `/fanvue-manager/<section>/...` area drawn with the app's own page header, creator picker, empty states, skeletons, buttons, tables and chat bubbles. While a Fanvue Manager route is open, the sidebar shows a "Fanvue Manager" group with Home, Messages, Insights, Vault and Settings. The header names the picked Fanvue Creator, with their avatar, name and handle read from `/users/me`. Only one Creator is shown at a time; there is no "All creators" view. Every page reads only through `FanvueReads`: the Relay in the app and the synthetic Fixture provider in tests. Every page shows a skeleton while loading, an empty state when there is nothing, and an error with Retry when a read fails. When a read hits a gap in the Official API, the page shows that read greyed with its reason. When the Creator's connection is gone, the page shows a relink state that points to Manage creators. Every control comes from the Control table: wired, greyed with a reason, or hidden. The colours come from the app's own design tokens, so dark mode paints dark from the first frame and light mode follows the app's theme switch. Below the app's `lg` breakpoint, the pages fall back to one column, and Messages shows either the list or the open chat.

## User Stories
1. As an agency owner, I want the Platform switcher's Fanvue row to be pickable while `fanvue_manager` is on, so that I can open the Fanvue Manager the way I switch to Fansly.
2. As an agency owner, I want the Fanvue row to keep today's house-drawn green tile and the "Fanvue" name, and no unread chip, so that the switcher looks unchanged apart from the row becoming active.
3. As an agency owner whose Agency stored `fanvue_manager` false, or whose applied settings have not loaded, I want the Fanvue row to stay the disabled "Coming soon" row, so that a switched-off Agency sees exactly today's switcher.
4. As an agency owner, I want picking Fanvue to close the switcher and open `/fanvue-manager`, so that one click lands me in the Manager.
5. As an agency owner on a Fanvue Manager page, I want the switcher trigger to show the Fanvue tile and name, and the menu to tick Fanvue, so that the switcher always says where I am.
6. As an agency owner on a Fanvue Manager page, I want picking OnlyFans or Fansly to open that Platform's first page, even when it is already the stored Platform, so that leaving the Fanvue Manager never needs a second click.
7. As an agency owner on any `/fanvue-manager` route, I want the sidebar to show the Fanvue Manager group (Home, Messages, Insights, Vault, Settings), a divider, and the common Creators and Employees groups, so that our sidebar is the Manager's navigation.
8. As an agency owner, I want the sidebar to highlight the entry for the section I am on, including sub-paths and `?chat=`, so that I can see where I am.
9. As an agency owner with `fanvue_manager` off, I want every Fanvue Manager entry hidden, and a direct visit to any `/fanvue-manager` URL to show "Fanvue Manager is not available." with no read, so that the area stays dark when switched off.
10. As an agency owner, I want bare `/fanvue-manager` to land on the first entry my flags and role allow, keeping `?creator=`, so that the group's own URL never dead-ends.
11. As a chatter whose role allows no Fanvue Manager entry, I want bare `/fanvue-manager` to show the denied panel, so that I learn why there is nothing.
12. As a chatter whose role denies an entry's OnlyFans counterpart page, I want that Fanvue entry hidden, and its URL and every URL under it to show the denied panel, so that the Fanvue Manager never grants more than the role does.
13. As an agency owner, I want `/fanvue-manager/settings` to redirect to `/fanvue-manager/settings/account`, keeping `?creator=`, so that the Settings entry opens a real page (until Phase 03's Settings hub replaces the redirect; `.scratch/fanvue-manager-ui/cross-spec.md` 17).
14. As an agency owner, I want any `/fanvue-manager/<section>/<path>` that is not in the Manager page registry to answer 404, so that a mistyped URL, or a route Phase 03 has not built yet, cannot render an empty page.
15. As an agency owner, I want each Fanvue Manager page's tab title to read "Fanvue Manager: <page title>", so that tabs and history are readable.
16. As an agency owner, I want the header's creator picker to list only my live Fanvue Creators, with no "All creators" option, so that each page shows one Creator.
17. As an agency owner, I want my pick kept in `?creator=` across entries, the landing and redirects, so that moving between pages never loses the Creator.
18. As an agency owner with no `?creator=`, or with a `?creator=` that is not one of my live Fanvue Creators, I want the first live Fanvue Creator shown, so that a page always has someone to show.
19. As an agency owner, I want the app-wide creator scope left as it is, neither read nor written by the Fanvue Manager, so that going back to OnlyFans pages keeps my OnlyFans pick.
20. As an agency owner with no live Fanvue Creator, I want "No Fanvue creator is connected." and a link to Manage creators (or the no-permission line when my role denies that page), so that I know what to do.
21. As an agency owner, I want the header to show the picked Creator's avatar, display name and @handle from the `/users/me` read, so that I can see whose Manager I am in.
22. As an agency owner, I want the header identity to show a skeleton while `/users/me` loads, and to fall back to the account's nickname with initials when the read fails, so that a slow or failed read never blanks the header.
23. As an agency owner, I want switching Creator A to Creator B to swap the header identity and every page read to B, with nothing of A's left on screen, so that I never read one Creator's data under another's name.
24. As an agency owner, I want a Fanvue avatar image to load through the app's `/img` proxy, so that the browser never fetches the Fanvue CDN directly.
25. As an agency owner whose Creator's connection is gone (any read answers `502` with `upstream_status: "reauth_required"`), I want the page body replaced by "This creator's Fanvue connection needs to be linked again." with a link to Manage creators, so that I know the fix is relinking and not retrying.
26. As an agency owner, I want every Tracer page to show the app's skeleton while its reads load, so that loading looks the same as everywhere else in the app.
27. As an agency owner, I want every Tracer page section with nothing to list to show the app's empty state with the section's own line, so that empty is never mistaken for broken.
28. As an agency owner, I want a failed read (network, 4xx other than the two below, 5xx other than 501/502-reauth) to show the app's error state with a Retry button that runs the read again, so that a hiccup costs me one click.
29. As an agency owner, I want Retry and every first load to read without forcing a fresh upstream fetch, so that opening or retrying a page does not spend the Creator's shared 200-points-per-minute API budget twice.
30. As an agency owner, I want a section whose read answers `501 platform_lacks:<reason>` to show greyed with that reason, as Capability presentation words it, so that a gap in the Official API reads as a gap and not as an error.
31. As an agency owner on Home, I want the Creator's identity card, an earnings card for a period I pick (last 7 or 30 days), and the latest notifications with the unread count, so that I can see how the Creator is doing at a glance.
32. As an agency owner on Messages, I want the Creator's chats, each showing the fan's avatar, name, last message preview, time and unread count, newest first, so that I can scan the inbox.
33. As an agency owner on Messages, I want clicking a chat to open it in place as `?chat=<fan id>`, and Back and Forward to move between open chats, so that a chat is linkable and history works.
34. As an agency owner on an open chat, I want its messages shown with the app's chat bubbles, oldest at the top, with "load older" paging while the read says there are older messages, so that I can read the history.
35. As an agency owner on an open chat, I want the reply composer and every bubble action shown greyed with the Not wired reason, or hidden, as the Control table says, so that this read-only Manager never sends or changes anything on Fanvue.
36. As an agency owner, I want `?chat=` naming a fan who is not in this Creator's chats to show the thread's empty state "This chat isn't in this creator's inbox.", so that a stale link fails politely.
37. As an agency owner on Insights, I want tabs for earnings, subscribers and top spenders, a date range, and for each tab its chart or table (earnings chart and revenue by kind; subscribers chart; top spenders), so that I can see the Creator's numbers.
38. As an agency owner on Insights, I want changing the tab or the range to re-read only what the new view shows, and the tab and range kept in the URL, so that a view is linkable and cheap.
39. As an agency owner on Vault, I want the Creator's vault folders and a grid of the picked folder's media (thumbnail, type, date), "All media" first, so that I can browse the vault.
40. As an agency owner on Vault, I want thumbnails loaded through `/img`, and video and audio shown as their thumbnail and a type badge with no autoplay, so that the grid is light and never fetches the Fanvue CDN directly.
41. As an agency owner on Settings › Account, I want the Creator's display name, handle and avatar shown as read-only rows, with every edit control greyed as Not wired, so that I can check the account without risking a write.
42. As an agency owner on a phone (below the app's `lg` breakpoint), I want the shell header to wrap without overflowing, the identity to shrink to the avatar, the cards to stack in one column, Messages to show the list or the open chat with Back, and the Vault grid to drop to two columns, so that every Tracer page works on a phone.
43. As an agency owner in dark mode (the app default), I want every Fanvue Manager page dark from the first paint, with no light flash, so that it matches the rest of the app.
44. As an agency owner in light mode, I want every Fanvue Manager page to follow the app's light tokens at first paint and when I toggle the theme, so that both themes look like the app.
45. As an agency owner, I want no Fanvue markup, CSS, font, icon or copied wording on any Manager page, only the house-drawn tile in the switcher, so that what ships to public is our own UI (ADR-0080).
46. As an agency owner, I want every control and every Fanvue Manager nav entry to take its Control status from the Control table (wired renders, greyed renders `aria-disabled` with its reason as the title, hidden renders nothing), so that no control is ever dead (ADR-0081).
47. As an Agency that has never stored the flag, I want `fanvue_manager` to read true in applied settings, and false only when the Agency stored false, so that the feature ships on (CLAUDE.md "Feature flags — ship ON").
48. As a chatter linked to several Agencies, I want the merged applied settings to show `fanvue_manager` on only when every Agency has it on, so that the flag merges like `fansly_manager`.
49. As the operator, I want the proxy-health `flags_off` sweep to know `fanvue_manager` as an on-by-default Agency flag, so that the sweep flags an Agency that switched it off.
50. As the Relay thread, I want the Fanvue Manager's nav hrefs and labels fixed in one place, so that its `/fanvue-manager` page keys in `PAGE_MAP` can match them.
51. As a developer, I want the route, landing, shell and every Tracer page tested in vitest against the Fixture provider, with any `fetch` call from a Manager page body failing the test, so that the "data only through `FanvueReads`" rule is enforced.
52. As a developer, I want a source check that fails when Fanvue Manager code holds a colour literal, a Fanvue host, a CSS or font import, an import of mirror code, a Relay write or a forced refresh, so that the theme and ADR-0080 rules cannot slip back in.
53. As a developer, I want the Manager page registry to be the one table that maps a `/fanvue-manager` path to its page, title, nav entry and permission, so that Phase 03 adds routes by adding rows and Phase 04 sweeps the same list.

## Implementation Decisions
- **Owns.**
  - *Fanvue Manager route*: the Next app route `fanvue-manager`, with its layout, its bare landing page, and its `[section]/[[...path]]` page, plus their tests.
  - *Manager page registry* (`fanvueManagerRoute`, a pure module in `app/lib`): the In-scope routes that have a Manager page (the five Tracer pages in this Phase), the redirect rows, the landing pick, and the Fanvue-account predicate.
  - *Fanvue Manager shell* (`components/fanvue-manager`): the layout body (flag gate, creator pick, header with identity, read-state frame, relink state), the `FanvueReads` context, the picked-creator context, and the five Tracer page components.
  - *Read state* (`fanvueReadState`, pure, beside the shell): it turns a read's outcome into `loading | empty | ready | failed | lacks(reason) | reauth`.
  - *Insights view reducer* (`insightsView.ts` beside the Insights page): the tab and the date range, with pure `readsFor(state)` and URL encode/decode, plus a vitest table.
  - *Nav* (`lib/nav`): a `FANVUE_NAV` export; the sidebar picks it on Fanvue Manager routes; it joins the alias, denied-page and link lists.
  - *Sidebar* (`components/shell/Sidebar`): the nav it draws depends on the route as well as the stored Platform.
  - *Platform switcher* (`components/shell/PlatformSwitcher`): the Fanvue row is flag-gated and pickable, and on Fanvue routes the trigger and the tick follow the route.
  - *Feature flag*: the `fanvue_manager` name in the app's `FeatureFlag` union and the `useFlags` no-data default; in the Relay's `settings_schema` `FLAGS` and `DEFAULT_ON_FLAGS` and the applied-settings docstring; in the proxy-health `flags_off` `AGENCY_FLAGS`; plus their tests (applied settings, settings API, flags_off).
  - *Control resolver*: not owned here. `useManagerControl(id)` lands beside Phase 01's Control table with Phase 04's full semantics before any page (cross-spec.md 9); this Phase calls it.
- **Interfaces.**
  - Manager page registry:
    ```ts
    type ManagerRoute =
      | { kind: "page"; key: TracerKey; title: string; navHref: string }
      | { kind: "redirect"; to: string };
    type TracerKey = "home" | "messages" | "insights" | "vault" | "settings/account";
    fanvueRouteOf(section: string, path: readonly string[], creator: string | null): ManagerRoute | null;
    MANAGER_PAGES: readonly { key: string; pattern: string; title: string; navHref: string }[]; // Phase 03 appends; Phase 04 sweeps
    firstFanvuePage(f: NavFilter): string | null;
    withCreator(href: string, creator: string | null): string;
    isFanvueAccount(a: Pick<AccountMeta, "platform">): boolean; // raw platform, trimmed + lowercased, === "fanvue"
    ```
    `pattern` is `/fanvue-manager` plus the In-scope route (glossary ASSUMPTION). `/messages?chat=` stays one page: the chat is a query, not a path. The registry is Phase 03's Route inventory in this module; the types above derive from its rows, tracer and redirect rows first (cross-spec.md 11).
  - Shell contexts: Phase 01's `FanvueReadsProvider` (a factory) and `useFanvueReads(accountId)`, default Relay-backed (tests and Phase 04/05 inject the Fixture provider with its overrides; cross-spec.md 1, 5); `useFanvueCreator() → { accountId: string; account: AccountMeta }`, which only resolves inside the shell when a Creator is picked.
  - Read state: `fanvueReadState(q: { isPending: boolean; error: unknown; data: unknown }, isEmpty: (d) => boolean) → ReadState`. It wraps Phase 01's `readFailure`: `lacks` holds the refusal text verbatim, `reauth` is its `relink` (cross-spec.md 2, 3).
  - Tracer page components each take no props. They read `useFanvueCreator()` and `useFanvueReads()`, and render through one shared `ReadFrame` (the read state → skeleton, empty, error + Retry, lacks or relink) built from `EmptyState`, `TableSkeleton` and `Skeleton`.
  - Insights view: `type InsightsState = { tab: "earnings" | "subscribers" | "top"; from: string; to: string }`; `Action = { type: "tab"; tab } | { type: "range"; from; to } | { type: "load"; search: string }`; pure `readsFor(state) → ReadKey[]`, `toSearch(state)`, `fromSearch(search, today)`.
  - Nav: `FANVUE_NAV: NavNode[]`; `sidebarFor(platform, pathname?)` returns `[...FANVUE_NAV, divider, ...COMMON_NAV]` when `pathname` is under `/fanvue-manager`; `isFanvuePath(pathname)`. `PERMISSION_OF` and `allNavLinks` now span `SIDEBAR`, `FANSLY_NAV` and `FANVUE_NAV`. `PLATFORM_NAV`, `platformOfPath`, `firstPage`, `keep` and `deniedPage` are unchanged.
  - Platform switcher: a `FANVUE_TILE` element replaces the inline Fanvue logo, the same SVG, used in both the trigger and the row. The row is a `menuitemradio` when `useFlags()?.fanvue_manager`, otherwise today's disabled `menuitem` with "Coming soon". On a Fanvue path, picking OnlyFans or Fansly calls `setPlatform(p)` and then `router.push(firstPage(p))`.
  - Control resolver: `useManagerControl(id, { refusal?: ReadFailure, field? }) → { greyed, props, note } | null`, per Phase 04's Interfaces (cross-spec.md 9): `data-oi-control`; greyed adds `aria-disabled="true"` and `title=<reason>`, and never native `disabled`; hidden returns `null`. An id missing from the Control table throws, so vitest catches it at render.
- **Schema.** No tables. The Agency `flags` Settings blob gains one optional boolean key, `fanvue_manager`; absent means true (`DEFAULT_ON_FLAGS`).
- **Contracts.**
  - Read surface (decided, `.scratch/fanvue-manager-ui/relay-read-surface.md`): only typed `/api/of/v2/*` routes with `X-Account-Id` = the Creator's UUID and `/admin/*` routes with `account_id` (Phase 01's adapter; cross-spec.md 7), reached only through `FanvueReads`. Tracer page reads: shell identity `/users/me`; Home `/users/me`, `/payouts/stats` (the period's earnings card), `/users/notifications` + `/users/notifications/count`; Messages `/chats`, `/chats/{alias}/messages`; Insights `/earnings/chart` + `/admin/stats/revenue` (earnings), `/subscriptions/subscribers/chart` (subscribers), `/subscriptions/subscribers/top` (top); Vault `/vault/lists`, `/vault/media`; Settings › Account `/users/me`. Fan, message and media ids are BigInteger aliases; `?chat=` carries the fan alias.
  - Refusals: `501` with `platform_lacks:<reason>` → the section's `lacks` state, and the dependent controls greyed through the resolver (hidden when Capability presentation says hide). `502` with `upstream_status: "reauth_required"` → the relink state for the whole page body.
  - Budget: no read passes `refresh: true`, and no Manager code calls `useRevalidate`. Query options come from Phase 01's `fanvueQuery` (key `["fanvue-manager", accountId, name, ...args]`, `staleTime` 60 s, `retry: false`; cross-spec.md 4). Retry is `refetch()`.
  - Applied settings: `GET /admin/settings/applied` → `flags.fanvue_manager: boolean`, true unless the Agency stored false; `_merged` is the AND over the Agencies; `PUT /admin/settings/flags` accepts the key, as `_flags` validates every name in `FLAGS`.
  - Permissions: the Fanvue nav entries' hrefs and labels are `/fanvue-manager/home` "Home", `/fanvue-manager/messages` "Messages", `/fanvue-manager/insights` "Insights", `/fanvue-manager/vault` "Vault", `/fanvue-manager/settings` "Settings". Each carries `permission:` to its OnlyFans counterpart (`/of-manager/home`, `/of-manager/messages`, `/of-manager/statistics`, `/of-manager/vault`, `/of-manager/settings`), as the Fansly entries do. These are the keys the Relay's `PAGE_MAP` addition must use.
  - DOM: every control carries `data-oi-control=<Control table id>`; the root of the Manager layout carries `data-testid="fanvue-manager"`.
- **Flag gate.** The layout checks the flag once for the whole route: `useFlags()` undefined → skeleton; false → `NotAvailable` ("Fanvue Manager"), with no read and no creator pick. The flag is UI only: the Relay checks every data route regardless. No env var gates this feature, so "env unset = on" holds trivially. The `useFlags` no-data default stays false, as for `fansly_manager` (house: a failed applied-settings read shows the feature off, not on).
- **Creator pick.** Candidates are `useActiveAccounts()` filtered by `isFanvueAccount` and live session (`liveSession`). The pick is `useCreatorParam(candidates)`: `?creator=` when it names a candidate, else the first. The global `ScopeContext` is never read or set (creator-only Agency scope). `IfCreatorSelect` is used without `onAll`. Under Phase 01's `NEXT_PUBLIC_FANVUE_FIXTURES=1` knob the candidates are the Fixture provider's one Creator (cross-spec.md 8). Switching Creator remounts the page body (`key={accountId}`) so no row of A survives.
- **Identity.** The header shows `InflowwPageHeader` (title = nav label) with the creator picker in `extra`, and an identity block: avatar `<img src={proxyImage(me.avatar, accountId)}>` with an initials fallback, `me.name`, and `@me.username`. The avatar drops to a bare image below `lg`.
- **Platform without a Platform row.** This Phase does not add `fanvue` to `PLATFORMS`. That row, its `lacks`, its linking fields and the Add creator flow belong to the Relay thread (tickets 06 and 11, `relay-read-surface.md`). Adding the row also ripples into Add creator, the login cards, the creator filter and the notification switches. So the Fanvue sidebar and the switcher tick are derived from the route (`isFanvuePath`), and the stored Platform stays OnlyFans or Fansly. `PlatformSync` sees no owner for `/fanvue-manager` paths (`platformOfPath` → null) and leaves both the Platform and the scope alone. Once the Relay's row lands, `FANVUE_NAV` slots into `PLATFORM_NAV.fanvue`, the switcher row becomes a plain Platform pick, and the route branch in `sidebarFor` goes away. `isFanvueAccount` works both before and after the row.
- **Tracer pages, built from app components.** Home: `IfCard` cards; the period control is `IfSegmented`; the notifications list uses the app's notification row look. Messages: the chat list is a list of buttons with `FanAvatar`, name, preview, time and an unread chip. It is not `FanRow`, which prefetches through the Relay on its own. The thread is `MessageList`, with every write callback omitted, `ownerUserId` from `me.id`, and paging from the messages read. The composer slot renders the Control table's composer rows, greyed (cross-spec.md 20). Insights: `IfTabs`, `IfRangePicker`, the app's chart components from `components/home`/`components/stats` where they take data by props, and `IF_TABLE` for top spenders. Vault: a folder list (`IfTabs` or a list on phone) and a CSS grid of thumbnails. Settings › Account: `IfCard` rows. When an app component reads the Relay on its own, the page composes app primitives instead, so no page body ever calls `fetch` outside `FanvueReads`.
- **Phone.** Use the app's `lg` breakpoint (`useIsDesktop`, `lg:` classes) and the app shell's existing phone drawer. Messages on phone: no `?chat=` shows the list; `?chat=` shows the thread with `InflowwPageHeader onBack` clearing `chat`.
- **Theme.** Use tokens only (`bg-bg`, `bg-bg-elev-1`, `text-fg`, `text-fg-dim`, `border-border`, `text-accent`, …). No colour literals, no `dark:` variants, no per-route theme code. Dark first paint comes from the app root: dark is the default and `THEME_BOOT_SCRIPT` sets `data-theme="light"` before paint. Light follows `useTheme` through the same tokens.
- **Reducers.** The Insights tab and range jointly decide the reads and the URL, so they live in the `insightsView` reducer. The Messages open chat lives only in the URL, the Home period is a single `useState`, and the read states are the query's own state, so they need no reducer (CLAUDE.md: single values stay `useState`).
- **Read-only.** No Manager code calls `relay.post/put/patch/delete` or a `FanvueReads` write (it has none). Opening a chat sends nothing: marking it read is the Relay's choice, and the Relay always reads with `markAsRead=false` (Gap table row 4).

## Testing Decisions
- **One main seam: the rendered route.** A test harness renders the Fanvue Manager layout plus the `[section]/[[...path]]` page for a URL. It takes the flags, the accounts and a `FanvueReads` (the Fixture provider, or the Fixture provider with one read wrapped to pend, empty, reject 5xx, reject `501 platform_lacks:<reason>` or reject `502 reauth_required`). It renders with RTL inside `renderWithProviders` and stubs `fetch` with a spy that fails the test on any call. Each Tracer page is checked in every state: loaded rows visible, skeleton, empty line, error + Retry (clicking Retry calls the read a second time with no refresh option), the lacks reason, and the relink panel. The shell is checked for: flag pending/off/on, no Fanvue Creator, picking A then B (header and rows swap, A's rows gone), `?creator=` unknown → first, identity fallback on a failed `/users/me`, avatar `src` starting with `/img?`, no "All creators" option, and the global scope untouched. Messages is checked for: `?chat=` opens the thread, an unknown alias shows the thread empty line, and the phone layout (stubbed `matchMedia`) shows the list or the thread. Every control has `data-oi-control`, a greyed control is `aria-disabled` with its reason as the title, and a hidden one is absent. Prior art: `app/components/fansly-manager/FanslyManagerPage.test.tsx` (flags + accounts mocks, fetch stub), `app/components/fansly-manager/FanslyMirrorChrome.test.tsx`.
- **Route and landing (Next page functions).** These follow the Fansly route tests: `[section]/[[...path]]/page.test.tsx` checks each Tracer section → its page, `settings` → redirect to `settings/account` with `?creator=`, unknown section or path → `notFound`, and `generateMetadata` titles. `page.test.tsx` checks: landing on the first allowed entry with `?creator=` kept, waiting for flags, flag off → not available, no allowed entry → denied panel. Prior art: `app/app/fansly-manager/page.test.tsx`, `app/app/fansly-manager/[section]/[[...path]]/page.test.tsx`.
- **Pure tables (vitest `it.each`).** `fanvueRouteOf` and `MANAGER_PAGES` (every registry row resolves to itself; every `FANVUE_NAV` href resolves; every Tracer key has a row); `fanvueReadState` (pending, empty, ready, 5xx, 4xx, network, 501 with reason, 502 reauth, 502 other); `insightsView` reducer + `readsFor` + URL round trip. Prior art: `app/components/chat/fanDrawerForm.test.ts`, `app/lib/fansly-mirror-route.test.ts`.
- **Existing seams, extended.** In `app/lib/nav.test.ts`: `sidebarFor` on a Fanvue path, `FANVUE_NAV` flagged and aliased, `deniedPage` on Fanvue paths and descendants, `findNavLink` finds Fanvue entries. In `app/components/shell/PlatformSwitcher.test.tsx`: the Fanvue row is a pick with the flag on, Coming soon with the flag off or pending, the trigger and tick on a Fanvue path, and picking OnlyFans from a Fanvue path pushes `firstPage`. `app/components/shell/useFlags.test.ts` gets the new key. In `service/tests/test_applied_settings.py`: `fanvue_manager` on unless stored false, and the merged AND. `service/tests/test_settings_api.py` checks that PUT accepts the key. `scripts/proxy-health/test_flags_off.py` gets no new code: its real-schema check (`agency_flags() == AGENCY_FLAGS`) fails until `AGENCY_FLAGS` names the flag.
- **Source check (vitest, static).** It reads every file under the Fanvue Manager route, `components/fanvue-manager` and `lib/fanvueManager*`, and fails on: a hex or `rgb(` colour literal, `dark:`, `fanvue.com`, a `.css`/font import, an import of `FanslyMirror*`/`ofMirror*`/`of-mirror`/`fansly-mirror`/`OfManagerChrome`, `relay.` writes, `refresh: true` or `useRevalidate`. Prior art: `scripts/fansly-mirror.mjs --check` (a guard as a test), `scripts/comment_budget.py --check`.
- Behaviour only: the tests assert what renders, its attributes, URLs pushed and reads called. They make no assertions on hook internals.

## Acceptance
```sh
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
# manual: this worktree needs venv/ and app/node_modules symlinked the way the main checkout has them
test -x venv/bin/python && test -d app/node_modules
for f in 'app/app/fanvue-manager/layout.tsx' 'app/app/fanvue-manager/page.tsx' 'app/app/fanvue-manager/page.test.tsx' \
  'app/app/fanvue-manager/[section]/[[...path]]/page.tsx' 'app/app/fanvue-manager/[section]/[[...path]]/page.test.tsx' \
  app/lib/fanvueManagerRoute.ts app/lib/fanvueManagerRoute.test.ts; do test -f "$f"; done
ls app/components/fanvue-manager/*.test.ts* >/dev/null
(cd app && nice -n 10 pnpm exec vitest related --run lib/nav.ts lib/appliedSettings.ts lib/fanvueManagerRoute.ts \
  components/shell/PlatformSwitcher.tsx components/shell/Sidebar.tsx components/shell/useFlags.ts \
  components/fanvue-manager/*.ts* 'app/fanvue-manager/layout.tsx' 'app/fanvue-manager/page.tsx' \
  'app/fanvue-manager/[section]/[[...path]]/page.tsx')
(cd app && nice -n 10 pnpm exec tsc --noEmit)
(cd app && nice -n 10 pnpm exec eslint app/fanvue-manager components/fanvue-manager lib/fanvueManagerRoute.ts lib/nav.ts components/shell/PlatformSwitcher.tsx components/shell/Sidebar.tsx)
# Manager code: no mirror code, no Fanvue asset/host, no colour literal, no write, no forced refresh (if-form so a hit fails under set -e)
M="app/app/fanvue-manager app/components/fanvue-manager app/lib/fanvueManagerRoute.ts"
if grep -rnE 'FanslyMirror|ofMirror|of-mirror|fansly-mirror|OfManagerChrome' $M; then exit 1; fi
if grep -rnE 'fanvue\.com|@font-face|import .*\.(css|woff2?|ttf|otf)' $M; then exit 1; fi
if grep -rnE '#[0-9a-fA-F]{3,8}\b|rgba?\(|\bdark:' --include='*.tsx' --include='*.ts' --exclude='*.test.*' $M; then exit 1; fi
if grep -rnE 'relay\.(post|put|patch|delete)\(|refresh: ?true|useRevalidate' $M; then exit 1; fi
# Platform table untouched (the fanvue row is the Relay thread's)
git diff --quiet "$(git merge-base HEAD origin/main)" -- app/lib/platform.ts
# flag ships ON
(cd service && ../venv/bin/python -I -c 'import sys; sys.path.insert(0, "."); import settings_schema as s; assert "fanvue_manager" in s.FLAGS and "fanvue_manager" in s.DEFAULT_ON_FLAGS')
grep -q '"fanvue_manager": (True, "")' scripts/proxy-health/flags_off.py
venv/bin/python scripts/run_tests_parallel.py service/tests applied_settings -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests settings_api -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests role_enforcement -j 8
venv/bin/python scripts/run_tests_parallel.py --pytest scripts/proxy-health -j 8
# whole suite before the PR (laptop only)
nice -n 10 scripts/run-tests.sh
# manual: desktop + phone x light + dark screenshots of the five Tracer pages and the relay /users/me side-effect check are Phase 05 (verify-app --fanvue)
```

## Depends on
- Phase 01 (Read surface + gap registry): the `FanvueReads` interface and its Relay-backed implementation over the decided typed routes; the synthetic Fixture provider (no network, made-up identities), covering every read listed under Contracts; and the Control table with a row (id, status, reason) for every control on the five Tracer pages and every `FANVUE_NAV` entry. Without the table, `useManagerControl` has nothing to resolve.
- No other Phase must land first. Not a Phase, but external: the Relay's `PAGE_MAP` `/fanvue-manager` keys and the `fanvue` `PLATFORMS` row are not needed first; see Further Notes.

## Out of Scope
- The other In-scope routes (`/feed`, `/create`, `/queue`, `/lists/*`, `/mass-messages`, `/notifications/{type}`, the rest of `/settings/*`, …): Phase 03 adds them as Manager page registry rows. Until then they answer 404.
- The Tracer routes' further states and controls on Fanvue (Messages filters, sort and search dialogs; Vault grid/list/dense views, audio record, AI voice; Home feed tabs and activity rail; Insights content and monthly chips and `?tab=aiChatbot`; Settings › Account sub-pages): These are out of this effort, except Phase 01's Gap-table feature rows, which their host Tracer page renders (cross-spec.md 20). This Phase builds each Tracer page's core read and the controls listed above.
- Authoring Control table rows and reasons: Phase 01. The tap note, `aria-describedby`, the Control sweep and the doc: Phase 04. This Phase only resolves ids through the minimal hook.
- Screenshots (desktop + phone × light + dark), the `verify-app --fanvue` mode and the Relay read side-effect check: Phase 05.
- The `fanvue` `PLATFORMS` row, its `lacks`, the linking fields and the Fanvue Add creator / OAuth consent card: owned by the Relay thread (tickets 06, 11). Adding them here would offer a Fanvue login that nothing serves.
- `PAGE_MAP` `/fanvue-manager` keys and the role-enforcement drift test's scan of `FANVUE_NAV`: owned by the Relay thread (ticket 12 §4). This Phase fixes the hrefs and labels they match.
- Any write to Fanvue (send, unsend, edit profile, upload, mark read): the plan's later writes planning run. Write controls render greyed Not wired or hidden.
- An "All creators" view and agency-level reads (`/v1/agencies/*`, `/v1/creators` lists): the plan's Agency scope is creator-only.
- Fanvue unread counts in the Platform switcher and roster: they need Fanvue accounts on the roster, which the Relay's poller provides (ticket 08). YAGNI until then.
- OF Manager chrome extras (pop out, fullscreen, reload, fan insights drawer, CreatorColumn, `?account=` popout): YAGNI for a read-only Manager.
- Fan-side routes (`/following`, `/subscriptions`, `/wallet`, `/feed` as a fan): not Creator pages.
- The dev-time switch to the Fixture provider is Phase 01's knob (cross-spec.md 8); Phase 05 decides how the throwaway stack feeds the Manager.

## Further Notes
- The Fanvue sidebar and switcher state come from the route, not from a `fanvue` Platform.
  ASSUMPTION: rung 4 (additive, nothing in `app/lib/platform.ts` moves) over rung 3 (Fansly is a `PLATFORMS` row). The decided read surface names the `fanvue` row as the Relay thread's (`relay-read-surface.md`, "Capabilities"), and its ripple (Add creator, login cards, wizard) is the Relay's linking work. Overturned when the Relay's row lands: `FANVUE_NAV` moves into `PLATFORM_NAV`, the switcher row becomes a plain Platform pick, and `sidebarFor` drops its route branch.
- Fanvue nav entries carry `permission:` aliases to their OnlyFans counterparts for now.
  ASSUMPTION: rung 3 (the Fansly Manager entries, `app/lib/nav.ts:263-276`). Aliases work with today's `PAGE_MAP` and leave the drift test (`service/tests/test_role_enforcement.py`, which scans only `ONLYFANS_NAV`) green whichever thread lands first. Overturned when the Relay adds the `/fanvue-manager` `PAGE_MAP` keys: those entries drop `permission:`, become Permission pages under their own hrefs and labels (the Contracts list), the Permission editor gains a Fanvue Manager group, and the drift scan includes `FANVUE_NAV`, all in that change.
- The `FanvueReads` React context is this Phase's.
  ASSUMPTION: rung 5 (the plan gives Phase 01 the interface and the Fixture provider, not the React wiring). Overturned if Phase 01's spec exports a provider or hook, which this Phase then uses as is.
- `FanvueReads` is an object of async read functions, so a test wraps one read by spreading the Fixture provider.
  ASSUMPTION: rung 5. Overturned by Phase 01's interface shape; only the test harness's wrapper changes.
- The read-error classifier (`fanvueReadState`) is this Phase's.
  ASSUMPTION: rung 5 (the shell and every page need the same split, and `RelayError.upstreamStatus` cannot hold `"reauth_required"`, `app/lib/relay.ts:26-27`). Overturned if Phase 01's adapter already returns typed refusals; the classifier then reads them.
- The Control resolver hook is created here only if Phase 03/04 have not built it, with Phase 04's exact semantics.
  ASSUMPTION: rung 4 (Phase 04's own ASSUMPTION puts the helper beside the Control table when no resolver exists, and this Phase lands first). Overturned by Phase 03 naming its resolver.
- The header's creator picker is the house `IfCreatorSelect`, whose avatar reads `/users/me` through the app's account-avatar hook. That is the same Read surface route, but it is not reached through `FanvueReads`, so the no-fetch check covers Manager page bodies and the identity block, not the picker.
  ASSUMPTION: rung 3 (the Fansly Manager's picker, `FanslyManagerPage.tsx`). Overturned if Phase 04's sweep counts the shell picker, then the picker gets a names-only `IfSelect`.
- The Home earnings card reads `/payouts/stats`, and Insights earnings reads `/earnings/chart` + `/admin/stats/revenue`.
  ASSUMPTION: rung 5 (the decided earnings routes, one per view). Overturned by Phase 01's fixtures showing another route carries the period total.
- A section whose read is refused `501` shows greyed with its reason, not the error state.
  ASSUMPTION: rung 2 (the Relay's decided contract "grey or hide that control", relayed by the coordinator). Overturned if the owner wants refusals shown as errors.
- The Home period options are last 7 and 30 days, and the Insights default range is the last 30 days.
  ASSUMPTION: rung 6 (coin flip among sensible defaults; the app's revenue pages default to 30 days). Overturned by an owner preference.
- The landing is a client page picking the first allowed entry, not a `next.config` redirect.
  ASSUMPTION: rung 3 (`app/app/fansly-manager/page.tsx`, which needs the flags and grants only the client has).
- The `useFlags` no-data default for `fanvue_manager` stays false, even though the feature ships on.
  ASSUMPTION: rung 3 (`app/components/shell/useFlags.ts:5` for `fansly_manager`; only an unanswered or failed applied-settings read uses it, and the Relay's answer defaults true). Overturned if the owner wants a failed settings read to show the Manager.
- The "Fanvue Manager" group icon is a lucide icon, not a Fanvue mark. The only Fanvue mark is the existing house tile in the switcher (HEADER rule).
- No identity values: every test name, handle, avatar and id is synthetic and comes from the Fixture provider (Gap table rule; leak-check maps nothing because nothing is real).
