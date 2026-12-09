# Phase 03 — Page inventory

**Objective.** Every In-scope route outside the six tracer paths resolves to one Manager page (a read page, a hub, or a greyed page) or to a documented hide. The read pages are built from the app's own components, render on the Fixture provider in every checklist state, and get each control's status from the Control table. One route-table test proves the whole inventory.

## Problem Statement
After Phase 02 an operator has five Fanvue Manager pages. The other Fanvue creator pages from `docs/fanvue-mirror-routes.md`, such as queue, mass messages, lists, notifications, tracking links, earnings, settings and My AI, do not exist. A link or typed URL to one of them gives a 404 with no reason. The operator cannot tell which of these Inflowwww shows, which Fanvue's API cannot back, which are only not built yet, and which are not creator pages at all.

## Solution
The 121 remaining doc paths each get one disposition in a static **Route inventory** (the 110 manifest routes, the 15 `/my-ai/*` rewrites and the 2 query views make 127 paths; the six tracer paths belong to Phase 02):
- **Read page**: 15 patterns. Each one reads only routes listed in the decided Read surface (`.scratch/fanvue-manager-ui/relay-read-surface.md`, Relay ticket 12: typed OF-shaped `/api/of/v2/*` and `/admin/*` routes only, no passthrough). Each read page carries the checklist states on fixtures. Its write controls render greyed Not wired.
- **Hub**: 6 pages (`/settings`, `/myprofile/edit`, `/settings/notifications`, `/settings/privacy-and-safety`, `/settings/creator`, `/settings/payouts`). A hub lists its child pages, each with its Control status. Hidden children are left out. Hub entries come from the inventory, not from a hand-kept list.
- **Greyed page** (56: 35 Lacks, 21 Not wired): a creator page with no listed read. It shows the page header and one empty state that names the reason: a **Lacks reason** when the Official API cannot back it, or **Not wired** when the API has it but the Relay has no route yet or it is a write. No imitation controls are drawn.
- **Alias** (18 paths): a doc path whose page is another page (the Fanvue rewrites, plus routes Fanvue documents as the same UI). It resolves to its target's page and status.
- **Hidden** (25): fan-side, agency, developer, app store, Fanvue-site-only and explainer routes. There is no nav or hub entry, and the URL is a 404. Each one is documented with a reason in the inventory.

## User Stories
**Inventory and routing**
1. As an operator, I want every Fanvue creator page from the route inventory to open under `/fanvue-manager/…`, so that a link never dead-ends.
2. As an operator, I want a page Inflowwww cannot show to open with the reason it is greyed, so that I know whether Fanvue's API lacks it or Inflowwww has not built it yet.
3. As an operator, I want fan-side, agency, developer, app-store and Fanvue-site-only pages to be absent rather than greyed, so that the Manager holds only creator management.
4. As an operator, I want Fanvue's alternate paths (the `/my-ai/*` rewrites and `/settings/connect-management`) to land on the page they stand for, so that I never see two copies of one page.
5. As an operator, I want my own profile at `/fanvue-manager/profile`, so that a Fanvue handle never collides with a Manager section.
6. As an operator, I want a malformed day, an unknown notification type or an unknown section to give a 404, so that a typo never renders a broken page.
7. As a maintainer, I want one test to fail when a doc route has no disposition, an alias has no target, a hide has no reason, or a read page has no body, so that the inventory cannot drift from `docs/fanvue-mirror-routes.md`.

**Hubs**
8. As an operator, I want `/settings`, `/settings/notifications`, `/settings/creator`, `/settings/payouts`, `/settings/privacy-and-safety` and `/myprofile/edit` to list their child pages, each with its status (read, greyed with reason), so that I can see the whole area at a glance.
9. As an operator, I want each settings and profile-edit page to link back to its hub, so that I can move between siblings on phone and desktop.

**Profile**
10. As an operator, I want the profile page to show the creator's identity from `/users/me`, with the Posts and Media tabs greyed Not wired, so that I can see whose profile it is and that posts are still to come.
11. As an operator, I want profile info (`/myprofile/edit/profile-info`) and account info (`/settings/account/info`) to show the `/users/me` fields read-only, with Save greyed Not wired, so that I can check what Fanvue holds without risking an edit.

**Content and queue**
12. As an operator, I want `/queue` to show a month calendar of scheduled posts and mass messages from `/schedules` and `/messages/queue`, with previous/next month and an All / Posts / Messages filter, so that I can see what will go out.
13. As an operator, I want a calendar day to open `/queue/<yyyy-MM-dd>`, where a past day lists what went out and a future day lists what is scheduled, so that I can check one day.
14. As an operator, I want the edit and delete controls on queue items greyed Not wired, so that nothing in the queue changes from Inflowwww in this effort.
15. As an operator, I want create post, create story, single post, post edit, post tips, story, drops, media links and media collaborators to open as greyed pages, so that I know they exist and why they are empty.

**Chat and mass messages**
16. As an operator, I want `/mass-messages` to list mass messages from `/messages/queue` with their counts, a Sent / Scheduled filter, a date range and newest/oldest sort, so that I can review past and upcoming blasts.
17. As an operator, I want Unsend on a mass message greyed Not wired, so that history stays untouched.
18. As an operator, I want the mass-message composer (`/messages/new`) and automated messages (list and editor) to open as greyed Not wired pages, so that I know they are not built yet. The automated-messages reason must say that Fanvue's own automated messages may still send alongside Inflowwww's welcome.

**Lists**
19. As an operator, I want `/lists` to list the creator's lists from `/lists`, with a type filter, a name search and a sort, so that I can find a list.
20. As an operator, I want a smart (built-in) or custom list to open its members from `/lists/{id}/users`, with Load more, so that I can see who is in it.
21. As an operator, I want an unknown list id to show "list not found" rather than an error, so that a stale link reads as stale.
22. As an operator, I want Create list, Rename, Delete, member actions and the smart-list builder (and its preview) greyed, so that lists stay read-only; Fanvue's saved smart lists are dynamic lists, which the Official API lacks, so `/lists/smart/{uuid}` and the builder grey `platform_lacks:dynamic_lists`.

**Insights**
23. As an operator, I want `/insights/top-spenders` to list top spenders from `/subscriptions/subscribers/top`, with the period and sort the route supports, so that I can see who spends most.
24. As an operator, I want account health and AI-chatbot fans to open as greyed pages, so that I see these gaps instead of a hole. Account health is Not wired. AI-chatbot fans has a Lacks reason.

**Notifications**
25. As an operator, I want `/notifications/<type>` to show the creator's notifications from `/users/notifications`, with the 12 type tabs (all, comments, follows, likes, purchases, subscriptions, tips, polls, promotions, account-health, payouts, at-risk) and unread counts from `/count`, so that I can read notifications by kind.
26. As an operator, I want mark-read greyed with its Lacks reason, so that I know Fanvue's API cannot mark notifications read.

**Growth, links and promotions**
27. As an operator, I want `/tracking-links` to list tracking links from `/admin/of-tracking-links`, with a sort, a date range and a details dialog per link, so that I can compare link performance.
28. As an operator, I want Create and Edit link greyed Not wired, and an `of_available:false` answer to show an empty state with its reason, so that a missing upstream reads as a reason and not as zero links.
29. As an operator, I want growth links, campaigns, seasonal promotions, creator promotions, checkout links (and new), and affiliate links (and browse) to open as greyed pages, so that I see each gap with its reason.

**My AI and others**
30. As an operator, I want `/my-ai` and every `/my-ai/*` path to land on one greyed page. Its Lacks reason must say that Fanvue's My AI chatbot has no API and may reply alongside Inflowwww's AI, so that I know to check it on Fanvue.
31. As an operator, I want connect-manager and Fanvue rewards to open as greyed pages, and the app store, developer portal, rewards explainer and creator onboarding to be absent, so that only creator-relevant gaps take space.

**Settings**
32. As an operator, I want `/settings/payouts/earnings-and-payouts` to show earnings from `/admin/stats/revenue`, `/payouts/stats` and `/earnings/chart`, with a chart, a source filter and a date range, and the Payouts tab and payout drawer greyed with their Lacks reason, so that I can see what the creator earned.
33. As an operator, I want the earnings list to show revenue rows with timeframe and type chips, so that I can scan single earnings.
34. As an operator, I want each settings page with no read to open greyed: password, delete account, 2FA, linked accounts, third-party apps, all six notification settings, block by country, blocked users, creator profile, subscription and promotions, experience actions, comment controls, payout history, methods, reports, request, security, VAT, refer-a-friend. That way I see each one with its reason.
35. As an operator, I want `/settings/creator/tracking-links` to open the tracking links page, so that the setting and the list are one place.

**States, controls and data**
36. As an operator, I want every read page to show, on its read: a loading skeleton, populated data, an empty state, an error with Retry, a greyed state with the Lacks reason on a `501 platform_lacks:` answer, and a relink state on `502 reauth_required`, so that every outcome reads plainly.
37. As an operator, I want Retry to refetch without forcing an upstream refresh, and pages not to refresh on mount, so that browsing never burns the creator's 200-points-a-minute budget.
38. As an operator, I want every greyed control to be focusable, `aria-disabled`, and to carry its reason as its accessible description and tooltip, so that the reason is reachable by keyboard, mouse and screen reader.
39. As an operator, I want pages to follow the app's light and dark tokens and to fit a phone width without sideways scroll, so that the Manager looks like the rest of Inflowwww.
40. As a maintainer, I want multi-state views (tab, filter, sort, range, paging) to run through one pure reducer with a pure query builder and vitest tables, so that the read parameters are provable without a browser (CLAUDE.md).
41. As a maintainer, I want no Manager page to call the Relay directly or to hold a mutation, so that read-only is structural.
42. As a maintainer, I want every control a Phase 03 page renders to have its row in the Control table, so that Phase 04's completeness test passes for these pages.
43. As an operator, I want the Manager nav to gain Profile, Queue, Mass messages, Lists, Notifications, Tracking links and Earnings, plus My AI and Create shown greyed, so that the main areas are one click away and the two most-asked gaps are visible.

## Implementation Decisions
- **Owns.**
  - **Route inventory**: the Manager page registry itself, in Phase 02's `fanvueManagerRoute` module (one table; `.scratch/fanvue-manager-ui/cross-spec.md`). It maps every doc path pattern (127, tracer rows included as `tracer`) to a disposition.
  - **Inventory lookup**: matches a Manager path (section plus path segments, plus query for the two query views) to its inventory row. Param validators: `isoDay` is `yyyy-MM-dd` and a real date; the notification type is one of the 12; ids are non-empty. Prototype keys are refused.
  - **Hub page** and **Greyed page**: generic bodies driven by the inventory.
  - **Read state** wrapper: reused from Phase 02's `ReadFrame` (cross-spec.md); not rebuilt here.
  - **List view reducer**: `fanvueListView`, with its pure query builders.
  - The read-page bodies, by family: profile (profile, profile info), content (queue, queue day), chat (mass messages), lists (lists, list members), insights (top spenders), notifications, growth (tracking links), settings (account info, earnings and payouts, earnings list).
  - Additive enrichments to Phase 01's Fixture provider for those reads (it already answers every read), and the Control table rows for every control these pages render.
  - The Phase 03 nav entries.
- **Interfaces.**
  - A **Route inventory** row is `{ pattern, family, kind: "tracer" | "read" | "hub" | "greyed" | "alias" | "hidden", title, reason?, aliasOf?, hub? }`. `greyed` carries the Control-table key for its reason: the route's own `nav#<route>` row, whose status must agree with the row's `kind` (cross-spec.md). `hidden` carries a plain reason string (maintainer-facing, never rendered). `alias` carries `aliasOf`, which must be a non-alias row. `hub` names the parent hub.
  - The lookup returns the row plus parsed params, or `null` (a 404). Phase 02's `[section]/[[...path]]` page turns `hidden` and `null` into `notFound()`, an `alias` into a `redirect()` that keeps `?creator=`, and `read`/`hub`/`greyed` into the body.
  - A read-page body is a component taking `{ accountId, params }`. It gets its reads through the `FanvueReads` interface (Phase 01), never through `relay` directly.
  - The bodies are keyed by inventory pattern in one map. Phase 02's resolver looks them up there, the same way the Fansly Manager keeps `BODIES` keyed by href.
- **Schema.** None. No DB, no migrations.
- **Contracts.**
  - Reads used, all from the decided Read surface, each through a `FanvueReads` method:
    - `/users/me`
    - `/schedules`
    - `/messages/queue`
    - `/lists`
    - `/lists/{id}/users`
    - `/subscriptions/subscribers/top`
    - `/users/notifications` and `/users/notifications/count`
    - `/admin/of-tracking-links`
    - `/admin/stats/revenue`
    - `/payouts/stats`
    - `/earnings/chart`
  - Ids in Manager paths are the BigInteger aliases the reads return. Only the creator id is a UUID, and it travels as `?creator=`.
  - Every read handles `501 platform_lacks:<reason>` (render the lacks state with the refusal text verbatim, as Phase 01's `readFailure` returns it) and `502` with `upstream_status:"reauth_required"` (render the relink state linking to Manage creators).
  - TanStack queries use a `staleTime` of at least 30 s and never send `refresh: true` on mount. Retry is a plain refetch.
- **Disposition rule** (ADR-0081 applied per page):
  - A page is `read` when a listed Read surface route backs its main content.
  - A page with no listed route is `greyed` when it is a creator-management page an operator could expect. Its reason is a Lacks reason when the Official API has no endpoint for it (`.scratch/fanvue-manager-ui/api-gap.md` §A/§B), and Not wired when the API has it but the Relay has no route, or when it is a write.
  - A page is `hidden` when it has no sensible disabled state: fan-side, agency, developer portal, app store, Fanvue-site preferences (cookies, language, help links), explainers whose content would be Fanvue's own copy, and one-time onboarding wizards.
  - Doc paths that are Fanvue rewrites, or that Fanvue documents as the same UI, are `alias`.
- **Greyed pages draw no imitation controls.** We know Fanvue's controls only from i18n key names, and drawing them with no values would be invented UI. A greyed page is one control (the page itself) in the Control table.
- **Hidden routes stay out of every surface.** A `hidden` route is never in nav or a hub, and it renders `notFound()`. A greyed page's nav or hub entry is greyed with the same reason.
- **Reuse.**
  - From the app UI kit: `InflowwPageHeader`, `IfBody`, `EmptyState` (`kind="error"` with `onRetry`), `TableSkeleton`, `IF_TABLE`, `IfTabs`, `IfSegmented`, `IfRangePicker`, `IfModal`, `IfPager`, `Badge`.
  - From the stats charts: `LineChart`, `ChartAxes` and `ChartMessage` for the earnings chart.
  - From messages: `FanAvatar` for spender and member rows.
  - Hook-bound pages (`TrackingLinksList`, `MassMessagesSection`, `NotificationsPage`, `LinksListFrame`) are not reused. They fetch OF routes through their own hooks, and they carry OF copy (`LinksListFrame.tsx:348` "OnlyFans not reachable").
  - The Fansly Built pages (`FanslyScheduled`, `FanslyEarnings`, `FanslyNotifications`, `FanslyLists`) are layout precedent only, because they call `relay` directly. No mirror chrome or frame is used.
- **Reducer.** `fanvueListView` holds `{ tab, filter, search, sort, range, cursor }`.
  - Its actions are `setTab | setFilter | setSearch | setSort | setRange | more | reset`. Every change except `more` clears `cursor`.
  - The pure `rangeValid` follows DateRangePicker's rules: from ≤ to, span ≤ 1 year.
  - Each list page has a pure `buildQuery(state)` that returns the read's parameters, and a refused range sends no read.
  - Used by queue, mass messages, lists, list members, top spenders, notifications (cursor only, tab from path), tracking links, earnings and payouts, and the earnings list.
  - Single toggles (dialog open) stay `useState`.
- **Notification types.** The type tabs map to the OF-shaped notification `type` values the Shim emits, through one pure table in the notifications family.
- **Phone.** Tables become stacked rows below the app's `sm` breakpoint, as `IF_TABLE` pages already do. Calendars become a day list. Hub lists are single-column.
- **Nav.** Phase 03 adds children to Phase 02's Fanvue nav group, each with `flag: "fanvue_manager"` and a `permission:` alias to its nearest OnlyFans Manager counterpart, as Phase 02's entries do until the Relay's `PAGE_MAP` keys land (cross-spec.md):
  - Profile, Queue, Mass messages, Lists, Notifications (`/notifications/all`), Tracking links, Earnings (`/settings/payouts/earnings-and-payouts`).
  - Create and My AI, shown greyed.

  Everything else is reached through hubs, page links and the insights tracer page.

### Route table (121 non-tracer doc paths)
Read pages carry these base states on fixtures: loading, populated, empty, error+Retry, lacks (501) and relink (502). The "extra" column lists anything beyond them. Greyed and alias rows have one state.

| doc path | family | disposition | read / reason | extra states and controls |
|---|---|---|---|---|
| `/{username}` | profile | read at `/profile` | `/users/me` | Posts and Media tabs greyed (Not wired); drops card greyed (Lacks); no empty |
| `/myprofile/edit` | profile | hub | — | children below |
| `/myprofile/edit/profile-info` | profile | read | `/users/me` | fields read-only; Save greyed (Not wired); no empty |
| `/myprofile/edit/social-media` | profile | greyed (lacks) | no social-links endpoint | — |
| `/myprofile/edit/intro-video` | profile | greyed (lacks) | no intro-video endpoint | — |
| `/myprofile/edit/gender` | profile | greyed (lacks) | no gender endpoint | — |
| `/myprofile/creator-onboarding` | profile | hidden | one-time Fanvue wizard, no disabled state | — |
| `/create` | content | greyed (not wired) | posting is a write | — |
| `/create/story` | content | greyed (not wired) | stories are a write | — |
| `/post/{postUuid}` | content | greyed (not wired) | no posts read on the Read surface | — |
| `/post/{postUuid}/edit` | content | greyed (not wired) | write | — |
| `/post/{postUuid}/tips` | content | greyed (not wired) | no post-tips read | — |
| `/story/{storyUuid}` | content | greyed (not wired) | no stories read | — |
| `/queue` | content | read | `/schedules`, `/messages/queue` | month grid, prev/next, All/Posts/Messages filter; item edit/delete greyed |
| `/queue/{isoDay}` (past and future rows) | content | read | same, one day | past = sent, future = scheduled; bad day → 404 |
| `/drops` | content | greyed (lacks) | no drops endpoint | — |
| `/drops/new` | content | greyed (lacks) | no drops endpoint | — |
| `/drops/contents` | content | greyed (lacks) | no drops endpoint | — |
| `/media-links` | content | greyed (not wired) | API has media-links; Relay has no route | — |
| `/media/{mediaUuid}/collaborators` | content | greyed (lacks) | no collaborators endpoint | — |
| `/messages/new` | chat | greyed (not wired) | mass send is a write | — |
| `/mass-messages` | chat | read | `/messages/queue` | Sent/Scheduled filter, date range, sort, Load more; Unsend greyed |
| `/settings/creator/automated-messages` | chat | greyed (not wired) | API has it; no Relay route; reason names the double-send risk | — |
| `/settings/creator/automated-messages/{automatedMessage}` | chat | greyed (not wired) | as above | — |
| `/lists` | lists | read | `/lists` | type filter, search, sort; row menu, Create list and New smart list greyed |
| `/lists/{smartList}` | lists | read | `/lists/{id}/users` | Load more; not-found state; member menu greyed |
| `/lists/custom/{uuid}` | lists | read | `/lists/{id}/users` | as above |
| `/lists/smart/{uuid}` | lists | greyed (lacks) | dynamic list; never a `/lists` row, its read answers 501 `platform_lacks:dynamic_lists` | — |
| `/lists/smart/new` | lists | greyed (lacks) | dynamic-list builder, `platform_lacks:dynamic_lists` | — |
| `/lists/smart/new/preview` | lists | greyed (lacks) | as above | — |
| `/insights/top-spenders` | insights | read | `/subscriptions/subscribers/top` | period + sort |
| `/insights/ai-chatbot-fans` | insights | greyed (lacks) | My AI has no API | — |
| `/insights?tab=aiChatbot` | insights | tracer (Phase 02 insights) | tab's status is a Control table row: greyed (lacks) | — |
| `/account-health` | insights | greyed (not wired) | API twin route exists; no Relay route | — |
| `/notifications/{type}` (12 values) | notifications | read | `/users/notifications`, `/count` | 12 type tabs, Load more; mark-read greyed (lacks); unknown type → 404 |
| `/tracking-links` | growth | read | `/admin/of-tracking-links` | sort, date range, details dialog; Create/Edit greyed; `of_available:false` → empty with reason |
| `/growth/links` | growth | greyed (lacks) | no endpoint identified | — |
| `/growth/campaigns` | growth | greyed (lacks) | no endpoint identified | — |
| `/growth/campaigns/{id}` | growth | greyed (lacks) | as above | — |
| `/promotions` | growth | greyed (not wired) | API has promotions; no Relay route | — |
| `/creator-promotions` | growth | greyed (not wired) | API has price/free trials/promotions; no Relay route | — |
| `/checkout/links` | growth | greyed (not wired) | API has checkout links; no Relay route | — |
| `/checkout/links/new` | growth | greyed (not wired) | write | — |
| `/affiliate-links` | growth | greyed (lacks) | no affiliate endpoint | — |
| `/affiliate-links/browse` | growth | greyed (lacks) | as above | — |
| `/agency-tracking` | agency | hidden | agency scope | — |
| `/agency-tracking/links` | agency | hidden | agency scope | — |
| `/agency-tracking/events` | agency | hidden | agency scope | — |
| `/my-ai` | my-ai | greyed (lacks) | My AI has no API; may reply alongside Inflowwww's AI | — |
| `/my-ai/personality`, `/chat`, `/call`, `/voice`, `/voice/design`, `/voice/clone`, `/chat/manage-fans`, `/chat/upsell-content`, `/chat/bundles`, `/chat/reply-delay`, `/chat/active-hours`, `/chat/follow-ups`, `/chat/extra-instructions`, `/chat/sell-exclusions`, `/chat/writing-style` (15 rewrites) | my-ai | alias → `/my-ai` | Fanvue rewrites to `/my-ai?tab=` | — |
| `/my-ai/scripts` | my-ai | alias → `/my-ai` | same gap | — |
| `/apps` | other | hidden | app store; consents happen on Fanvue | — |
| `/apps/installed` | other | hidden | as above | — |
| `/apps/{appUuid}` | other | hidden | as above | — |
| `/connect-manager` | other | greyed (lacks) | creator-side agency connections not in the API | — |
| `/settings/connect-management` | other | alias → `/connect-manager` | doc: same UI | — |
| `/fanvue-rewards` | other | greyed (lacks) | rewards are webhook-only | — |
| `/fanvue-rewards/how-it-works` | other | hidden | explainer; its content would be Fanvue's copy | — |
| `/wallet` | fan | hidden | fan-side | — |
| `/dev` | other | hidden | developer portal | — |
| `/feed` | fan | hidden | fan-side | — |
| `/following` | fan | hidden | fan-side | — |
| `/subscriptions` | fan | hidden | fan-side | — |
| `/settings` | settings | hub | — | sections: account, notifications, privacy, creator, payouts, refer-a-friend |
| `/settings/account/info` | settings | read | `/users/me` | read-only fields; edits greyed (not wired); no empty |
| `/settings/account/change-my-password` | settings | greyed (lacks) | no password over the API (§5.1.10) | — |
| `/settings/account/delete-my-account` | settings | greyed (lacks) | no endpoint | — |
| `/settings/account/enable-two-factor-authentication` | settings | greyed (lacks) | no endpoint | — |
| `/settings/account/linked-accounts` | settings | greyed (lacks) | no endpoint | — |
| `/settings/account/third-party-apps` | settings | greyed (lacks) | no endpoint | — |
| `/settings/notifications` | settings | hub | — | 5 greyed children |
| `/settings/notifications/email` | settings | greyed (lacks) | no notification-preference endpoint | — |
| `/settings/notifications/email-preferences` | settings | greyed (lacks) | as above | — |
| `/settings/notifications/marketing` | settings | greyed (lacks) | as above | — |
| `/settings/notifications/push` | settings | greyed (lacks) | as above | — |
| `/settings/notifications/site` | settings | greyed (lacks) | as above | — |
| `/settings/privacy-and-safety` | settings | hub | — | children below |
| `/settings/privacy-and-safety/block-by-country` | settings | greyed (lacks) | no geo-block endpoint | — |
| `/settings/privacy-and-safety/blocked-users` | settings | greyed (not wired) | API twin blocks route; no Relay route | — |
| `/settings/privacy-and-safety/cookies` | settings | hidden | Fanvue-site cookie consent | — |
| `/settings/creator` | settings | hub | — | children below (+ automated messages) |
| `/settings/creator/creator-profile` | settings | greyed (lacks) | no endpoint identified | — |
| `/settings/creator/subscription-and-promotions` | settings | greyed (not wired) | API has price/promotions; no Relay route | — |
| `/settings/creator/experience-actions` | settings | greyed (not wired) | API has experiences; no Relay route | — |
| `/settings/creator/comment-controls` | settings | greyed (lacks) | no endpoint | — |
| `/settings/creator/tracking-links` | settings | alias → `/tracking-links` | one tracking-links page | — |
| `/settings/payments` | fan | hidden | fan-side | — |
| `/settings/payments/history` | fan | hidden | fan-side | — |
| `/settings/payments/subscriptions` | fan | hidden | fan-side | — |
| `/settings/payments/wallet` | fan | hidden | fan-side | — |
| `/settings/payouts` | settings | hub | — | children below |
| `/settings/payouts/earnings-and-payouts` | settings | read | `/admin/stats/revenue`, `/payouts/stats`, `/earnings/chart` | chart, source filter, date range; Payouts tab and payout drawer greyed (lacks) |
| `/settings/payouts/earnings-and-payouts/list` | settings | read | `/admin/stats/revenue` | timeframe chips, type chips, Load more |
| `/settings/payouts/history` | settings | greyed (lacks) | payout history is webhook-only (gap row 36) | — |
| `/settings/payouts/methods` | settings | greyed (lacks) | no endpoint | — |
| `/settings/payouts/reports` | settings | greyed (lacks) | no report endpoint | — |
| `/settings/payouts/request` | settings | greyed (lacks) | no payout-request endpoint | — |
| `/settings/payouts/security` | settings | greyed (lacks) | no endpoint | — |
| `/settings/payouts/vat` | settings | greyed (lacks) | no endpoint | — |
| `/settings/refer-a-friend` | settings | greyed (not wired) | API earnings carry referrals; no Relay route | — |
| `/settings/manager` | agency | hidden | agency scope | — |
| `/settings/manager/roles/new` | agency | hidden | agency scope | — |
| `/settings/manager/roles/{roleUuid}` | agency | hidden | agency scope | — |
| `/settings/dashboard` | agency | hidden | agency scope | — |
| `/settings/leaderboard` | agency | hidden | agency scope | — |
| `/settings/language` | settings | hidden | Fanvue-site UI language | — |
| `/settings/help-and-support` | settings | hidden | Fanvue help links | — |

Tracer rows, owned by Phase 02 and listed in the inventory as `tracer`: `/home`, `/messages`, `/messages?chat={chatUuid}`, `/insights`, `/vault`, `/settings/account`.

## Testing Decisions
- **Seam 1: Route inventory** (pure, vitest). The test reads `docs/fanvue-mirror-routes.md`, parses the Creator routes table, substitutes a sample value for each param (a real `isoDay`, each of the 12 notification types, an alias id) and runs every row through the inventory lookup. It asserts:
  - every row resolves to a non-null disposition;
  - `alias` targets are non-alias rows;
  - every `hidden` has a non-empty reason;
  - every `greyed` names a Control table key that has a reason;
  - every `read` and `hub` pattern has a body;
  - every hub child exists, and no hidden child is listed;
  - nav entries point only at `read`, `hub` or `greyed` rows.

  It also checks that a bad `isoDay`, an unknown notification type, `__proto__`/`constructor`, and sample out-of-scope routes (`/signin`, `/discover`, `/checkout/x`, `/payment-success`) resolve to `null`. Prior art: `app/lib/fansly-mirror-route.test.ts` (parses with `readFileSync`, rejects prototype keys).
- **Seam 2: one RTL file per family** (profile, content, chat, lists, insights, notifications, growth, settings). Each one renders the bodies with the Fixture provider set to each scenario (populated, empty, error, never-resolving, 501 lacks, 502 reauth). It asserts visible text and roles only:
  - the skeleton while loading;
  - the empty text;
  - Retry, which calls the read a second time;
  - the lacks reason text;
  - the relink link;
  - every greyed control is `aria-disabled` and describes its reason;
  - each read was requested with the parameters the view's `buildQuery` gives after user events (tab click, filter, range, sort, Load more);
  - no `refresh: true` is sent.
- **Seam 3: generic greyed and hub bodies.** One table-driven RTL test runs over every `greyed` and `hub` inventory row. It checks the title, the reason or the children's statuses, and that the fixture records no reads. This covers the 62 greyed and hub pages in one file.
- **Seam 4: reducer tables.** `fanvueListView` gets action sequences and the expected state and `buildQuery` output, including range refusal and the cursor reset. Prior art: `app/components/chat/fanDrawerForm.test.ts`.
- Prior art for page bodies with relay fixtures: `app/components/fansly-manager/FanslyManagerPage.test.tsx`.

## Acceptance
```sh
cd repo/app
nice -n 10 pnpm exec vitest run lib/fanvueManagerRoute.test.ts components/fanvue-manager
nice -n 10 pnpm typecheck
nice -n 10 pnpm exec eslint components/fanvue-manager lib/fanvueManagerRoute.ts
cd ..
# read-only and Read-surface-only: no direct relay, fetch or mutation in Manager pages
! grep -rnE 'relay\.(get|post|put|patch|delete)|useMutation|fetch\(|refresh: ?true' app/components/fanvue-manager --include='*.ts' --include='*.tsx' | grep -v '\.test\.'
# no Fanvue assets or hosts, no mirror markup, no hard-coded colours
! grep -rniE 'fanvue\.com|FanslyMirror|OfMirror|ofMirror' app/components/fanvue-manager app/lib/fanvueManagerRoute.ts
! grep -rnE '(bg|text|border|fill|stroke)-\[#' app/components/fanvue-manager
# no passthrough route left from the provisional surface
! grep -rn '/api/fanvue/' app/components/fanvue-manager app/lib/fanvueManagerRoute.ts
python3 scripts/comment_budget.py --check
# manual: on the local app in this worktree (Phase 01's Fixture knob or Phase 05's verify-app Fanvue mode), open one read page per family (queue, mass-messages, lists, top-spenders, notifications/all, tracking-links, earnings-and-payouts) plus /my-ai and /settings on desktop and phone in light; confirm no sideways scroll and the greyed reasons are readable.
```

## Depends on
- **Phase 01**: the `FanvueReads` interface and the Fixture provider (with per-read scenarios: populated, empty, error, pending, 501, 502), the methods for the reads listed under Contracts, and the Control table with its Capability presentation lookup. Phase 03 adds its fixtures and Control table rows additively.
- **Phase 02**: the `/fanvue-manager/[section]/[[...path]]` resolver that consumes the Route inventory, the shell, the creator picker and identity, the `fanvue_manager` flag, the nav group, greyed rendering of nav entries, and the insights tracer page (which owns the `aiChatbot` tab control).
- **External**: Relay ticket 12's decided Read surface, and Relay ticket 11's `capabilityPresentation` and `platform_lacks:` texts. Until they land, pages run on fixtures only.

## Out of Scope
- All writes, and the composer, dialog and editor controls behind them (post, story, mass message, list builder, link create, unsend, mark-read): the plan makes this effort read-only, and writes are a later planning run.
- Posts, stories, media links, automated messages, account health, blocks, promotions, checkout, experiences and referral reads: they have no route on the decided Read surface. Each page flips from greyed to read when the Relay lists the route.
- Fan-retention and spending: the routes are only "coming", and they back insights views owned by Phase 02's tracer page.
- Fan-side and agency pages: the effort is creator-only (plan Constraints). They are documented hides.
- Fanvue's own per-page states (the route doc's i18n state counts: poll, emoji, caption assistant, PWA dialogs): the doc decides which pages exist, never how they look (plan Goal). Ours are the checklist states.
- Imitation controls on greyed pages: there is nothing to read, so we would be inventing UI.
- Unplanned query views (`/settings/payouts/history?payout=`, `/dev?tab=api`, `/dev/apps/<id>?tab=webhooks`, `/<handle>?dropDay=`, `/shorts/<id>?episode=`): the route doc marks them "not planned".
- The desktop + phone × light + dark screenshot matrix: Phase 05 covers the tracer pages, and Phase 03 adds only the manual sample above.
- The completeness test over all controls, and the not-yet list: Phase 04.

## Further Notes
Aligned with the decided Read surface (coordinator, 2026-11-30): the provisional `/api/fanvue/v1` passthrough is gone, so every page whose only source was a Fanvue-only read is now greyed.

ASSUMPTION: the Route inventory is a Phase 03 data module that Phase 02's resolver reads (rung 4: additive, one table). Overturned if Phase 02 owns the route table, in which case these rows are appended to it unchanged.

ASSUMPTION: own profile lives at `/fanvue-manager/profile`, not `/fanvue-manager/{username}` (rung 5: a handle would shadow every section). This deviates from the glossary's path rule for this one route. Overturned if Phase 02's resolver reserves a different profile path.

ASSUMPTION: Lacks versus Not wired on greyed pages is graded from `api-gap.md` §A's endpoint groups (rung 3: the glossary's definitions). Rows marked "no endpoint identified" (growth links, campaigns, creator profile, social links, intro video, gender, seasonal promotions) are inferred. Overturned by the Relay's `docs/fanvue-read-surface.md` built/lacks table, which then only changes reason keys.

ASSUMPTION: a greyed page's reason text lives in the Control table, taken from `capabilityPresentation` where a Relay Capability exists (notifications read, payout history) and owned locally otherwise (rung 5). Overturned if Relay ticket 11 adds page-level Capabilities.

ASSUMPTION: hubs show every non-hidden child, even when all children are greyed, as `/settings/notifications` does (rung 5). Overturned if Phase 04's review prefers collapsing an all-greyed hub into one greyed page.

ASSUMPTION: the earnings list reads per-row revenue from `/admin/stats/revenue` (rung 3: `FanslyEarnings` reads that route). Overturned if its Fanvue Shim answer has no rows, in which case the list becomes greyed (Not wired).

ASSUMPTION: notification type tabs filter on the OF-shaped `type` values the Fanvue Shim emits. A type the Shim never emits shows its empty state (rung 5). Overturned when Relay ticket 12's contract doc names the mapping.

ASSUMPTION: list members for smart (built-in) and custom lists share one body over `/lists/{id}/users`, with the two doc paths told apart by the list row's `type` (`smart` → `/lists/{smartList}`, `custom` → `/lists/custom/{uuid}`), never by id shape: every list id (custom, smart, vault folder) is a 15–16 digit integer alias; id shape says nothing about type (Relay owner ruling, rung 2). Overturned if the Shim answers built-in lists elsewhere.

ASSUMPTION: the Read state wrapper and the greyed-control primitive are shared with Phase 02's tracer pages. If Phase 02 lands neither, Phase 03 owns both in the Manager components (rung 4). Overturned by Phase 02's spec naming its own.

ASSUMPTION: the nav gains seven read entries plus greyed Create and My AI, and every other page is reached through hubs (rung 5). Overturned if the owner wants a flatter nav.

ASSUMPTION: module and file names (`app/components/fanvue-manager/<family>/`; the inventory in `app/lib/fanvueManagerRoute.ts` per cross-spec.md) follow the Fansly Manager layout (rung 3). The Acceptance paths change with them if Phase 02 picks other names.
