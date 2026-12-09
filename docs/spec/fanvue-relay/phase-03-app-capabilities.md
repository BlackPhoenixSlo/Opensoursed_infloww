# Phase 03 — App Capabilities

**Objective.** For a Creator on any Platform, every control whose Capability the Platform lacks or has not proven is greyed with a reason or hidden, as set once per Capability in `CAP_MODE`. The app's reasons match the Relay's refusals through the Reason-parity fixture, and no greyed or hidden control can send a field the Relay would refuse. Plan: `.scratch/fanvue-relay/map.md` Phase order step 3; ticket 11 `## Answer`; ADR-0054, ADR-0056 (amended 2026-11-30), ADR-0085; CONTEXT "Capability mode", "Unproven capability", "Reason-parity fixture".

## Problem Statement
A chatter working a Fanvue Creator sees the OnlyFans toolbar: pin, like, restrict, chat search, lock text, tag creators, GIFs, auto-follow, stories and ready-made masses. Each one either answers a bare 501 ("pin message: not on this platform") or, for the Composer, silently carries a locked-text or tag field into a send the Relay refuses. A Fansly chatter has the opposite problem: pin, restrict, block, chat search and discount are hidden, so the chatter cannot tell the control exists or why it is missing. Today the app has no "exists, not yet checked" state, so a Capability that is only Blocked looks the same as one the Platform will never have. The error copy also says "OnlyFans" whatever the Platform ("This account's OnlyFans session expired", "Blocked on OnlyFans", an `onlyfans.com/<user>` profile link). A Fanvue Creator whose grant is dead or missing a scope has no "Reconnect Fanvue" path.

## Solution
Each Capability has one Capability mode. Action buttons grey with a reason in their tooltip, and passive panels, filters and reads hide. The mode is the same on every Platform. The reason depends on the Platform and the Capability. "{Platform} has no {thing}" means the Platform lacks it. "Not yet checked on {Platform}" means it is an Unproven capability, one whose methods are still Blocked or held for a Live check. On an all-accounts scope a control shows when any account in scope can do it, and the accounts that can't are excluded silently. When none can, it greys or hides with a reason naming each Platform. The Composer drops locked text and tags from the payload when the Creator's Platform lacks them, so a carried-over draft never 501s. Errors name the Creator's Platform and offer "Reconnect Fanvue" for a dead grant or a missing scope. The profile link uses the Platform's own host. Fansly's visible change, its pin, restrict, block, chat search and discount going from hidden to greyed, lands as its own commit on `feat/fanvue-relay`.

## User Stories
1. As a chatter on a Fanvue Creator, I want the pin and like buttons on a message greyed with "Fanvue has no message pinning" / "Fanvue has no message likes", and double-clicking a bubble not to like it, so that I know why they don't work.
2. As a chatter on a Fanvue Creator, I want restrict and delete chat in the chat actions menu greyed with Fanvue's has-no reason, and hide chat to follow delete chat's mode, so that I never fire a refused action.
3. As a chatter on a Fanvue Creator, I want block greyed with "Not yet checked on Fanvue" while Fanvue's block methods are Blocked, so that I can tell it may come later.
4. As a chatter on a Fanvue Creator, I want the chat header's search button greyed with "Fanvue has no in-thread message search", so that I don't open a search that returns 501.
5. As a chatter on a Fanvue Creator, I want the avatar menu's discount entry greyed with "Not yet checked on Fanvue", so that the gap is visible but not clickable.
6. As a chatter on a Fanvue Creator, I want the mass-message entry in the fan list header and in the Create message pop-up greyed with "Not yet checked on Fanvue" until a Live-check grant lights it for owner rows, so that mass sends behave as they do on Fansly (a chatter's roster row carries no `live_check`, so a chatter stays grey, as on Fansly today: `useAccountRow.ts:24`, `useCan.test.tsx:132-137`).
7. As a chatter on a Fanvue Creator, I want the Composer's lock-text and tag-creators controls greyed with Fanvue's has-no reasons, and the GIF picker greyed with "Fanvue has no GIF search", so that I don't build a message the Relay refuses or open a search that 501s.
8. As a chatter, I want the Composer to drop `locked_text` and `tagged_users` from the send payload when the Creator's Platform lacks them, so that a draft carried over from an OnlyFans Creator never 501s.
9. As an operator on a Fanvue Creator, I want the auto-follow list rows and the auto-follow enable and preview controls greyed with "Fanvue has no follow", so that no preview calls `get_user` per fan for a kind that refuses.
10. As an operator on a Fanvue Creator, I want the auto-stories switch, the ready-made mass and auto-post switches, and the post composer and post-edit entry points greyed with "Not yet checked on Fanvue", so that I see what is planned and cannot start it.
11. As a chatter on a Fanvue Creator, I want the tips, priority filters, rich text and notifications-read controls hidden, so that panels with no sensible disabled state don't clutter the view.
12. As a chatter on a Fanvue Creator, I want fan activity hidden while PURCHASE_LINKAGE is unlifted, so that no empty purchase panel looks like a fan who never bought.
13. As a chatter, I want chat media, mass history, native templates, vault remove, mark unread, filter folders and subscriber chart to stay hidden wherever their Platform lacks them, so that only action buttons change.
14. As a chatter on an all-accounts scope with OnlyFans and Fanvue Creators, I want a control shown when any account in scope can do it, with the accounts that can't excluded silently (as mass senders already are), so that one Fanvue Creator never greys OnlyFans work.
15. As a chatter on an all-accounts scope where no account can do something, I want the control greyed or hidden by its Capability mode with a reason naming each Platform, so that I know which Platforms lack it.
16. As a chatter whose Creator roster is empty or still loading, I want the decision to fall back to the sidebar Platform the way `scopeCan` and `useCanOrFallback` already do, so that an OnlyFans user sees no flicker.
17. As a chatter on a Fansly Creator, I want pin, restrict, block, chat search and discount greyed instead of hidden, with Fansly's reasons, so that I can see the control and why it is off.
18. As a chatter on a Fansly Creator, I want lock text and tag creators greyed with "Fansly has no locked text" / "Fansly has no tagged users" (Fansly already refuses them at send), so that I stop building refused PPVs.
19. As a chatter on a Fansly Creator, I want the other new Capabilities Fansly's Shim already refuses (stories, delete chat) greyed with Fansly's reason, so that the drift between app and Relay stays at zero.
20. As a chatter on an OnlyFans Creator, I want nothing to change: every Capability shows, and the payload and copy are unchanged, so that the main platform is untouched.
21. As a chatter, I want a 501 `platform_lacks:<method>` refusal shown as the matching Capability's reason for the Creator's Platform, and a "<what>: not on this platform" refusal to name the Platform, so that the refusal reads the same as the tooltip.
22. As a chatter on a Fanvue Creator whose grant is dead (`reauth_required`) or missing a scope, I want load errors to say "Reconnect Fanvue", so that I know relinking is the fix, not waiting.
23. As a chatter, I want load errors ("is busy", "timed out", "session expired", "no longer has this") to name the Creator's Platform, so that a Fanvue error never says OnlyFans.
24. As a chatter, I want the chat list not to retry a 501, so that a refused read isn't fetched twice.
25. As a chatter on a Fanvue or Fansly Creator, I want the restrict, block and delete confirmations and status lines to name the Creator's Platform, and the copy-profile-link action to use the Platform's profile host, so that I never copy an `onlyfans.com` link for a Fanvue fan.
26. As a developer, I want one `CAP_MODE` table covering every Capability, with a vitest that fails on a missing entry, so that a new Capability must choose grey or hide.
27. As a developer, I want each Platform row to list its Unproven capabilities as a subset of its lacks, so that the kind is data, not code.
28. As a developer, I want the Relay drift test to map each new Capability to its Relay methods, send fields or automation kinds, so that a Capability is lacked in the app exactly when the Relay refuses it.
29. As a developer, I want the drift test to check each lacked Capability's kind against the Shim's markers over the methods its control needs together, its required set (an Unsupported or missing required method means lacks; only Blocked or Live-check required methods mean unproven; `mass_message`'s required set is `send_mass_message` alone, since history is `mass_history` and scheduling keeps its own per-operation gate), so that "has no" never covers something that is only unproven.
30. As a developer, I want a Reason-parity fixture the Relay test writes and the app test reads, so that the app's method map, kinds and Fanvue reasons can't drift from the Shim's refusal strings.
31. As a developer, I want a `useCapability(accountId, cap, {fallback})` hook that returns the presentation, so that call sites stop composing `useCan` with ad-hoc copy.
32. As a developer, I want grey sites to render `disabled` with `title` set to the reason and hide sites to stay absent, each pinned by a component test, so that a refactor can't silently flip a mode.
33. As a developer, I want the platform-branch scan to stay green, with no literal `"fanvue"` comparisons in components, so that new Platforms are only rows.
34. As the owner, I want AI controls on a Fanvue Creator shown exactly as on OnlyFans, so that the 2026-11-30 reversal ("all AI automations run on Fanvue exactly as on OF/Fansly") holds in the UI.
35. As an operator editing a lifecycle automation (welcome, expiry, resubscribe, purchase follow-up) on a Fanvue Creator, I want a non-blocking notice that if Fanvue's own message for that trigger is on, ours skips for that fan, so that a `native_automation:<trigger>` skip from Phase 02 is not a surprise.

## Implementation Decisions
- **Owns.**
  - The app Platform table module (`platform`): the Capability list, Platform rows, `can`/`canAccount`/`scopeCan`/`canMethod`.
  - A new Capability presentation module beside it (`capabilityPresentation`).
  - The `useCan` hook module.
  - The refusal-text module (`refusalText`) and, in the Relay client module, `describeLoadError`'s 501 branch and "Insufficient scopes" match plus `chatListRetry`. Phase 01 owns `describeLoadError`'s label param and `reauth_required` branch.
  - The Composer draft module (`buildSendArgs`).
  - The load-error call sites that pass the Creator's Platform label to `describeLoadError` / `refusalText`: FanList (`FanList.tsx:816`), MessageList (`MessageList.tsx:148,240`) and the chat send-failure line.
  - The lifecycle notice: `nativeAutomationNotice()` in `lifecycleForm.ts` and its banner in the lifecycle editor (ticket 11 §7).
  - The grey call sites: ChatSurface (pin, like) and MessageBubble's double-click like (`MessageBubble.tsx:84-97`), ChatActionsMenu (restrict, block, delete chat, hide chat, profile link, platform copy), ChatHeader (search), AvatarMenu (discount), FanListHeader and CreateMessagePopUp (mass), Composer and ComposerToolbar (lock, tag, GIF), AutoFollowList and the auto-follow page (follow), AutoStoriesTab (stories), ReadyMadePanel (ready-made mass, auto post), and the post composer and post-edit entry points (posts).
  - Relay side, test-only: the Platform table Drift test (its map and rules; Phase 01 owns the `loginDefault` "consent" widening) and the new Reason-parity fixture it writes.
  - Fanvue Shim side, strings only: the Fanvue Shim's Unsupported reason strings, aligned to the app's reasons (see Contracts). No `SEND_REFUSALS` change.
- **Interfaces.**
  - `CAPABILITIES` gains 9 Capabilities: `like_message`, `delete_chat`, `locked_text`, `tagged_users`, `gif_search`, `follow`, `posts`, `stories`, `ready_made_mass`. No `ai` Capability (owner reversal 2026-11-30).
  - Each `PLATFORMS` row gains `unproven: readonly Capability[]`, which must be a subset of its `lacks`. OnlyFans' is empty.
  - Each `PLATFORMS` row gains `nativeTriggers: readonly LifecycleTrigger[]`, the lifecycle triggers its Platform can answer natively (Phase 02's `native_automation:<trigger>` skip). Empty for OnlyFans and Fansly.
  - Trimmed shapes (the decision, not the code):
    ```ts
    type CapMode = "grey" | "hide";
    const CAP_MODE: Record<Capability, CapMode>;
    type CapKind = "lacks" | "unproven" | "unknown";       // unknown = unregistered Platform
    type Presentation = { mode: "show" } | { mode: CapMode; kind: CapKind; reason: string };
    capabilityPresentation(platform: AccountPlatform, cap: Capability): Presentation; // no null: the caller decides loading, so unknown only ever means an unregistered Platform
    accountPresentation(a: Pick<AccountMeta, "platform" | "live_check">, cap: Capability): Presentation; // honours Live-check lights
    scopePresentation(accounts, fallbackPlatforms, cap): Presentation;
    const CAP_RELAY_METHODS: Partial<Record<Capability, readonly string[]>>;
    capForRefusal(code: string): Capability | null;       // "platform_lacks:<name>[:…]" → cap
    profileUrl(row: PlatformRow, username: string): string;
    useCapability(accountId, cap, opts?: { fallback?: boolean }): Presentation;
    refusalText(err: unknown, platform?: AccountPlatform): string;
    isPlatformLacks(err: unknown): boolean;
    describeLoadError(error, notFound?, platformLabel = "OnlyFans"): string;
    nativeAutomationNotice(platform: AccountPlatform | null, trigger: LifecycleTrigger): string | null;
    ```
  - `can`, `canAccount`, `accountCan`, `scopeCan`, `canMethod`, `useCan` and `useCanOrFallback` keep their signatures and answers. Hide sites keep calling them. `capabilityPresentation` returns `{mode:"show"}` exactly when `can`/`canAccount` is true.
- **Schema.** None. No table or migration.
- **Contracts.**
  - **Mode table** (rung 2, ticket 11 §1). Grey: `pin_message`, `like_message`, `restrict`, `block`, `delete_chat`, `chat_search`, `mass_message`, `discount`, `native_welcome`, `locked_text`, `tagged_users`, `gif_search`, `follow`, `posts`, `stories`, `ready_made_mass`. Hide: `filter_tips`, `filter_priority`, `filter_folders`, `rich_text`, `notifications_read`, `fan_activity`, `subscriber_chart`, `chat_media`, `mass_history`, `native_templates`, `vault_remove`, `mark_unread`.
  - **Reason wording.** Kind lacks reads "{label} has no {noun}", except `native_welcome`, which reads "This app can't read {label}'s welcome settings" (the Shims mark the settings read Unsupported, which says nothing about whether the Platform has a welcome). Kind unproven reads "Not yet checked on {label}". An unregistered Platform reads "This Creator's platform isn't recognised". Each Capability has one fixed noun in the presentation module, e.g. `pin_message` "message pinning", `chat_search` "in-thread message search", `discount` "per-fan subscription discount", `like_message` "message likes", `locked_text` "locked text", `tagged_users` "tagged users", `gif_search` "GIF search", `follow` "follow", `delete_chat` "chat delete". A scope where no account can joins each distinct Platform's reason with "; ".
  - **Relay map.** `CAP_RELAY_METHODS` has one entry per Capability, holding three kinds of Relay name:
    - **Shim methods** (the drift test's `CAP_METHODS` plus the new ones): `like_message` → `like_message`; `delete_chat` → `delete_chat`, `hide_chat` (one control family: "Hide chats follows delete_chat", and they are separate Shim methods); `follow` → `follow_user`, `unfollow_user`; `posts` → `create_post`; `stories` → `create_story`, `post_story`; `gif_search` → `gif_search`, `gif_trending` (the picker's own Relay routes, `server.py:4905-4915`; Fansly builds both, `fansly_shim.py:1314-1318`; Fanvue's API has no GIF search, research/01 row "gif search/trending | GAP").
    - **Send fields** (checked against the Shim's `SEND_REFUSALS`): `locked_text` → `locked_text`; `tagged_users` → `tagged_users`. Sending a GIF by id is not a Capability: Phase 02 builds it in Fanvue's `send_message` (`gif` param).
    - **Automation kinds** (checked against the Verdict tables): `ready_made_mass` → `mass_premade`. The kind is a Capability-level answer: a kind with one `same` branch lights its control, and the other branches still refuse at the Relay before effects (ADR-0056), shown through `refusalText` (e.g. Fansly `mass_premade` drip/folder, `_kind_verdicts_mass_premade.py:8-16`).
    - `rich_text`, `filter_tips`, `filter_priority` and `filter_folders` stay app-only and have no entry.
  - **Drift rules** (extends ADR-0054's Drift test). The rule for whether a Capability is in a row's `lacks` depends on what its map entry holds:
    - Methods: as today, in `lacks` iff any mapped Shim method is refused (`test_platform_table_drift.py:143`). ADR-0054 and CONTEXT "Drift test" now say "any" too, matching the code and its partial-Capability cases (amended in the plan review).
    - Send fields: in `lacks` iff the Shim's `send_refusal` returns a truthy refusal for that field set truthy (and none for a plain text send); key presence alone does not count.
    - Kinds: in `lacks` iff no branch of any mapped kind in that Platform's Verdict table is `same`.
    - For a method Capability in `lacks`, it is listed in `unproven` iff no method in its required set classifies `unsupported` or `missing`. The required set is every mapped method unless overridden; the one override is `mass_message` → `send_mass_message`.
    - Send-field Capabilities are always kind lacks.
    - The kind of an automation-kind Capability is declared in the app and recorded in the fixture, not derived. The declaration follows the refusal the Relay gives: a kind refused through a registry Lack is `lacks`, one refused only as Blocked or held for a Live check is `unproven`.
  - **Reason-parity fixture.** A JSON file under the app's lib fixtures (`platform-reasons.json`). The drift test writes it with `--write-golden` (house precedent: the route-order golden) and fails when the committed copy differs from what it would write. It holds:
    - the method / send-field / kind map;
    - per non-OnlyFans Platform and per Capability, `{kind: "can"|"lacks"|"unproven", relay: [<refusal reason or code>, …]}`.
    - The app test asserts four things against it:
      - `CAP_RELAY_METHODS` equals the fixture's map;
      - every row's kind per Capability equals the fixture's kind;
      - for Fanvue, every lacks Capability's Unsupported reason string in the fixture equals the app's reason exactly;
      - `capForRefusal("platform_lacks:" + name)` returns the Capability for every mapped name.
  - **Fanvue Shim strings.** This Phase rewrites each Fanvue Unsupported reason to the app's exact "Fanvue has no {noun}" sentence. Fansly's existing strings are not edited (`test_fansly_unsupported_writes.py:183` pins them).
  - **What the wire actually carries.** A route gated by `refuse_if_platform_lacks` replaces the Shim's prose with "<what>: not on this platform" (`side_effect_gate.py:394-399`), so the Shim's sentence reaches the app only through send refusals, automation run reasons and the fixture. The prose parity above therefore pins the Shim's own marker text; the route-level answer the chatter sees is pinned by the `refusalText` rows ("<what>: not on {label}") and by the manual real-route check in Acceptance (detail, displayed text and zero effects together).
  - **Error copy.**
    - `refusalText(err, platform)` maps the 501 detail as follows. With no platform given it behaves exactly as today.
      - A `platform_lacks:` detail whose name `capForRefusal` resolves becomes that Capability's reason.
      - A "<what>: not on this platform" detail becomes "<what>: not on {label}".
      - Anything else is unchanged.
    - `isPlatformLacks` is true for a `RelayError` with status 501 or a detail starting `platform_lacks:`.
    - `describeLoadError` gets the label at every Platform-named call site. Phase 01 already reads `body.detail.error == "reauth_required"` as "Reconnect {label}"; this Phase adds the prose "Insufficient scopes" as a second match only, and a 501 reads the `refusalText`.
    - `chatListRetry` returns false on 501.
  - **Copy and links in ChatActionsMenu.** Every "on OnlyFans" string reads `PLATFORM_NAME` for the account's Platform. The profile link is `profileUrl(row, username)`, which uses `row.profileHost` and falls back to `onlyfans.com` only for OnlyFans' row, whose `profileHost` stays null so AddCreatorModal is unchanged.
- **Grey rendering.**
  - A grey site renders its own control with `disabled` and `title={reason}`, keeps its label, and attaches no handler effect. A menu row in the house menu parts uses the same disabled + title pair.
  - A hide site renders nothing, as today.
  - Pin is a grey action but its passive half stays hidden: the pinned-message bar and its `useChatPinned` fetch keep their `useCan(accountId, "pin_message")` gate (`ChatSurface.tsx:398-399`), so a greyed pin never fetches pinned messages that 501.
  - Like greys both the toolbar button and MessageBubble's double-click handler.
  - The lock-text toggle, when greyed, still shows its draft state, so a chatter carrying a locked draft sees it is on and will go out unlocked.
  - While a Creator row is loading:
    - with `{fallback: true}`, `useCapability` answers from the fallback Platform, the same rule as `useCanOrFallback`;
    - without it, the mode is `hide`, so nothing flashes (ADR-0054).
  - The native welcome site already disables "after the platform's welcome" with its own copy (`delayedWelcomeForm`); it keeps that copy and gains no tooltip.
- **Composer payload drop.**
  - `buildSendArgs` takes the Creator's Capability answers for `locked_text` and `tagged_users`.
  - When `locked_text` is false it omits `lockedText` from the args, so a priced message sends with unlocked text. When `tagged_users` is false it omits `taggedUsers`.
  - The draft reducer is not changed: the draft keeps the fields, so switching back to an OnlyFans Creator restores them.
  - The drop happens in `buildSendArgs`, upstream of both wire paths in `useSendMessage` (`:48-63` send, `:247-267` schedule). Those paths then send `locked_text: false` and an empty or absent `tagged_users`, which no Shim refuses (`send_refusal` tests truthiness, `fansly_shim.py:838`).
  - `gif_search` false greys the GIF picker only. A draft already holding a GIF keeps its chip and sends it by id, including the trailing-GIF sends (`Composer.tsx:219`), because Phase 02 builds Fanvue's `gif` send.
  - The lifecycle notice: `nativeAutomationNotice(platform, trigger)` returns "If {label}'s own {trigger message} is on, this one skips for that fan." when the trigger is in the row's `nativeTriggers`, else null. The lifecycle editor shows it as a non-blocking banner; it gates nothing. Fanvue's `nativeTriggers` are the triggers Phase 02's native skip covers (welcome, expiry, resubscribe, purchase follow-up).
- **Mixed scope.** `scopePresentation` returns `show` if any account in scope can. If none can, it returns `CAP_MODE[cap]` with the joined reasons. With an empty roster it uses the fallback Platforms, as `scopeCan` does. Mass senders keep `massSenders`' silent exclusion.
- **Commit split.** Both commits land on `feat/fanvue-relay`; there are no PRs (owner decision #2).
  - **Commit 1, "Fansly hidden→grey".** Contents:
    - `CAP_MODE` over the existing 19 Capabilities plus `locked_text` and `tagged_users`, which ticket 11 §1 groups with the Fansly change, with their send-field drift map;
    - the `unproven` field on every row, with Fansly `unproven` = block, chat_media, mass_message, notifications_read and fan_activity (the drift rule over Fansly's markers: `unblock_user`, `chat_media`, `notifications_read` and `transactions` are Blocked, the mass methods are held dark behind the UI Live check; chat_media, notifications_read and fan_activity are hide Capabilities, so only their kind changes);
    - the presentation module and `useCapability`;
    - the grey sites for pin, restrict, block, chat_search, mass_message, discount, lock text and tag creators, and the Composer drop;
    - the platform test rewrites for these.
    - Its message lists each Fansly control that changes.
  - **Commit 2.** Contents:
    - the other 8 new Capabilities and their drift maps;
    - the Fanvue `lacks`/`unproven` membership;
    - the fixture and the Fanvue Shim strings;
    - the remaining grey sites;
    - the 501 load-error copy and its label call sites, the profile link and the lifecycle notice.
    - Fansly's `stories` and `delete_chat` grey with it, because those Capabilities are born there.
- **Fanvue membership target** (ticket 11 §2). Lacks: `pin_message`, `like_message`, `restrict`, `chat_search`, `filter_tips`, `filter_priority`, `rich_text`, `notifications_read`, `locked_text`, `tagged_users`, `gif_search`, `follow`, `delete_chat`. Unproven: `block`, `mass_message`, `discount`, `posts`, `stories`, `ready_made_mass`, `fan_activity`. `native_welcome` is a lack, because the Shim marks `my_settings` Unsupported; its reason says the app can't read Fanvue's welcome settings, not that Fanvue has none. The Drift test against the Fanvue Shim as it stands decides membership, and is re-run (with `--write-golden`) once Phase 02's markers land, which settles final membership: a Capability the Shim refuses that is not on this list joins `unproven` if its required methods are only Blocked, or `lacks` otherwise. Each lack's openapi citation lives on the Shim's Unsupported marker reason or its parity-status row, not in the app.
- **AI.** No `ai` Capability, and no AI control is greyed or hidden on Fanvue (owner reversal 2026-11-30, relayed by the coordinator).

## Testing Decisions
The seams, highest first:
- **App Platform table + presentation (vitest, pure).**
  - Tables in the existing platform test, rewritten at the lines that pin 19 Capabilities, Fansly's 18 lacks and the two-key `PLATFORM_NAME` / key list (`:13`, `:21-22`, `:43`, `:64`, the `granted` capability list).
  - New rows:
    - `CAP_MODE` keys equal `CAPABILITIES`;
    - per (Platform, Capability) the presentation mode/kind/reason for OnlyFans (all show), Fansly (has-no vs not-yet-checked), Fanvue (lacks vs unproven) and an unregistered Platform;
    - `unproven ⊆ lacks` for every row;
    - scope cases: OnlyFans+Fanvue (show), Fansly+Fanvue with none able (joined reason), empty roster (fallback);
    - Live-check grant lighting a Fanvue `mass_message` (show) and leaving other Capabilities untouched;
    - the Reason-parity fixture assertions;
    - `CAPABILITIES` holds no AI Capability and no AI control's gate reads one (story 34);
    - `nativeAutomationNotice` per (Platform, trigger): Fanvue's native triggers give the sentence, every other pair null.
- **`useCapability` on the real query cache (vitest, hook).** Beside `useCan.test.tsx`, without mocking `useCan`: owner row with a Fanvue `mass_message` grant (show), chatter row with a stray grant (grey), unresolved Creator with and without `fallback`, loaded empty roster.
- **Refusal and load-error copy (vitest, pure).**
  - Existing `refusalText` and relay tests gain rows:
    - `platform_lacks:pin_message` on Fanvue, `platform_lacks:locked_text` on Fansly, "pin message: not on this platform" on Fanvue;
    - no platform → unchanged;
    - `describeLoadError` with label Fanvue on a 501, and "Insufficient scopes" (the `parseResponse`-built `reauth_required` case is Phase 01's test);
    - `chatListRetry` false on 501.
  - FanList and MessageList tests render a Fanvue Creator's load error and assert "Fanvue", never "OnlyFans".
- **Composer payload (vitest, pure).** The existing composer-draft test gains `buildSendArgs` rows: locked text and tags dropped when lacked, kept when able; a priced draft without lock still carries price and previews; a GIF id kept whatever `gif_search` says. The existing `ComposerSendWhileUploading` relay-body test gains a Fanvue row asserting the wire body (send and schedule) carries no truthy `locked_text` or non-empty `tagged_users`.
- **Relay Drift test (pytest harness).** The existing Platform table drift test gains:
  - the three map kinds;
  - the kind check;
  - the fixture golden;
  - seeded fake cases mirroring today's: send-field lacked but not refused, kind lacked while a branch is `same`, unproven over an Unsupported method, a Blocked method's Capability missing from `unproven`, fixture stale.
- **Component tests.** The existing per-component tests mock `useCan`/`useCapability` on a hoisted Platform (prior art: ChatHeader test lines 2-5).
  - They assert that each grey site, on a Fanvue (and for commit 1, Fansly) Creator, renders its control disabled with the reason as `title`, and on OnlyFans renders it enabled.
  - They assert that a sample of hide sites (tips filter, rich text, notifications read, fan activity, the pinned bar with no `useChatPinned` fetch) stays absent.
  - MessageBubble: double-click on a Fanvue Creator fires no like request.
  - Auto-follow: on a Fanvue Creator the preview issues no `get_user` request (relay mock call count 0).
  - ChatActionsMenu on Fansly and Fanvue: the restrict/block confirmation and status text name the Platform, and the copy-profile-link action writes `https://<profileHost>/<username>` to the clipboard.
  - The lifecycle editor on a Fanvue Creator shows the notice for a native trigger and on OnlyFans shows none.
  - Files: ChatHeader, ChatActionsMenu (via ChatHeader's menu), ChatSurface, AvatarMenu, FanListHeader, CreateMessagePopUp, ComposerToolbar / ComposerLockText, AutoFollowList, AutoStoriesTab, ReadyMadePanel autoMass/autoPost, and PostComposer.
- Prior art: `app/lib/platform.test.ts`, `service/tests/test_platform_table_drift.py`, `service/tests/test_route_order.py` (`--write-golden`), `app/components/chat/ChatHeader.test.tsx`, `app/components/growth/LifecycleMessageEditor.test.ts` (a switch disabled with a not-on-this-platform reason), `app/components/growth/scriptFillState.test.ts` (`refusalText` table), `app/components/chat/composerDraft.test.ts`, the reducer template `app/components/chat/fanDrawerForm.ts` + test.

## Acceptance
```sh
set -e
cd "$(git rev-parse --show-toplevel)"
venv/bin/python service/tests/test_platform_table_drift.py
cp app/lib/__fixtures__/platform-reasons.json /tmp/platform-reasons.before.json
venv/bin/python service/tests/test_platform_table_drift.py --write-golden
cmp app/lib/__fixtures__/platform-reasons.json /tmp/platform-reasons.before.json
venv/bin/python service/tests/test_platform_kind_verdicts.py
venv/bin/python service/tests/test_fansly_unsupported_writes.py
(cd app && pnpm exec vitest run lib/platform lib/capabilityPresentation lib/refusalText lib/relay components/chat components/compose components/growth components/settings components/automations components/shell hooks)
(cd app && pnpm exec tsc --noEmit)
python3 scripts/comment_budget.py --check
git log --format=%s origin/main..HEAD | grep -E '^feat\(fanvue-relay\): Fansly/Fanvue pin, restrict, block, chat search.* render grey .*\(62\)$'
nice -n 10 scripts/run-tests.sh
# manual: verify-app skill on the local throwaway stack with one seeded Fanvue Creator, one Fansly Creator and one OnlyFans Creator on an all-accounts scope: screenshots (desktop + phone) of the chat toolbar, chat actions menu, Composer toolbar, auto-follow page and lifecycle editor, trigger + settled state, showing a grey action, a hidden panel and a working OnlyFans control. Then call one greyed control's route directly on the Fanvue Creator and record together: the 501 detail, the text the app shows for it, and zero effects (Fanvue fake write log unchanged, no new claim / MassRun / send row), as test_fansly_unsupported_writes.py:288-301 does for restrict.
```

## Depends on
- **Phase 01 — Connection + read surface.** It provides:
  - the Fanvue `PLATFORMS` row (relink, `loginDefault` "consent", `sessionPrompt` "none", `bindsProxy` false, `profileHost` fanvue.com, logo) and the drift loader's "consent" widening;
  - the Fanvue registry entry with its Backend and Shim, so the Drift test and fixture have a Fanvue Shim to classify;
  - the all-Blocked Verdict table;
  - the `reauth_required` refusal as `{detail: {error: "reauth_required", message}}` with a missing scope mapped to it (ticket 04 §8), and `describeLoadError`'s label param and branch that read it.
- **Phase 02 — Inbound + writes (soft; this Phase runs alongside it in Wave 2).** Commit 1 and commit 2 need only Phase 01 to build and test; Phase 02 settles what the Drift test re-derives. It provides the Fanvue Shim write methods and their final Unsupported / Blocked / Live-check markers and `SEND_REFUSALS` (ticket 04 G5), which settle Fanvue's final lacks/unproven membership; the GIF-by-id send; and the `native_automation:<trigger>` skip whose trigger list fills Fanvue's `nativeTriggers` (its Out of Scope hands the UI warning to this Phase).

## Out of Scope
- An `ai` Capability and hiding AI controls on Fanvue: the owner reversed "no AI on Fanvue" on 2026-11-30 (coordinator relay). AI shows as on OnlyFans.
- A per-run "this fan was skipped because Fanvue's native message is on" view. The lifecycle notice is static per (Platform, trigger); the app has no skip-reason view today (`git grep -Ei 'skip_?reason' -- app` finds nothing).
- Per-branch greying inside one automation kind (Fansly ready-made drip/folder): the Relay refuses those branches before effects and `refusalText` shows the reason.
- Operation-level mass gating (a schedule-only grant): `massSenders` and the mass composer keep today's per-operation behaviour; `mass_message` stays one Capability.
- Editing Fansly's Shim reason strings ("Fansly has no restrict" and the rest): pinned by Fansly tests and not needed, because parity for Fansly is checked on kind, not prose.
- Lifting any Fanvue Lack or Blocked row: that is Phase 02 / Phase 04 work through ADR-0069/0070 evidence. This Phase only presents the current state.
- A Relay-served Capability catalog: rejected by ADR-0054.
- Per-method greying (like on but unlike off, block on but unblock off): one Capability is one control, as block spans block + unblock today.
- Changing `lifecycleRefusal`'s "not on this platform" copy: ticket 11 §6 names only `refusalText`, `describeLoadError` and ChatActionsMenu.
- The Fanvue Manager (`/fanvue-manager/*`): the Manager thread owns it.
- PRs, merges, deploys and public-sync: owner decision #2, local branch only.

## Further Notes
ASSUMPTION: the coordinator's 2026-11-30 relay of the owner's reversal counts as a human's written instruction (rung 2), so it removes the `ai` Capability that the brief and owner decision #2 named. Overturned by a later owner message restoring "no AI on Fanvue", which would add one `ai` row (hide) to `CAP_MODE`.

ASSUMPTION: `like_message` maps only to the Relay's `like_message`, not `unlike_message`, so Fansly's working like stays shown although Fansly's unlike is Blocked (rung 2: ticket 11's Fansly change list omits like; rung 4: one map edit undoes it). Overturned if the owner wants like to follow block's both-directions rule. Fansly's like would then grey "Not yet checked on Fansly". Until then a liked Fansly message's toggle sends the Blocked unlike (`useToggleMessageFlag.ts:36-49`) and its 501 shows through `refusalText`, as today.

ASSUMPTION: the post-edit entry point and the auto-post switch gate on `posts` (`create_post`). Fansly's `edit_post`/`save_queued_post` are Blocked (`fansly_shim.py:2397-2400`) while `create_post` works, so mapping them into `posts` would grey Fansly's working composer; Fansly post edit keeps today's 501 through `refusalText` (rung 4, rung 5). Overturned by a separate `post_edit` Capability, one row.

ASSUMPTION: `ready_made_mass` is held to the Relay through the Verdict tables (lacked iff no branch of its kinds is `same`), and its kind is declared in the app rather than derived (rung 3: the Verdict tables are the Relay's per-kind truth; rung 5). Overturned if the drift test cannot import the Verdict modules cheaply, which would make it app-only with no drift.

ASSUMPTION: the drift rules make Fansly grey stories and delete chat too, beyond ticket 11's Fansly list, because Fansly's Shim already refuses `create_story`/`post_story` and `delete_chat` (rung 1: `fansly/fansly_shim.py` UNBUILT). Overturned if the owner wants those hidden on Fansly, which is a one-row `CAP_MODE` change that applies to every Platform.

ASSUMPTION: Fansly's ungranted `mass_message` goes from hidden to grey "Not yet checked on Fansly" in commit 1, because `mass_message` is a grey Capability and the Live check is pending (rung 2: ticket 11 §1 lists mass_message as grey). Overturned with the same `CAP_MODE` edit.

ASSUMPTION: reason parity is checked on exact prose for Fanvue and on kind only for Fansly (rung 4: Fansly's strings are pinned and some are not "has no …" sentences, e.g. the delete-chat and settings ones). Overturned if the owner wants Fansly strings rewritten, which is a Fansly-only commit editing `test_fansly_unsupported_writes.py`.

ASSUMPTION: a mixed scope where no account can joins each Platform's reason with "; " (rung 5). Overturned by a copy preference.

ASSUMPTION: Phase 01's dead-grant / missing-scope refusals answer `{detail: {error: "reauth_required", message}}` (rung 2: ticket 04 §8, ticket 05; Phase 01's error table now says so, plan review). Overturned only if Phase 01 changes that table, which changes one Phase 01 branch.

ASSUMPTION: the lifecycle notice is static per (Platform, trigger) and worded conditionally ("If Fanvue's own … is on") so it never claims the trigger is on, because the app cannot read whether Fanvue's native trigger is on without a new route (rung 2: ticket 11 §7 "non-blocking banner"; rung 5). Overturned by a Relay read of Fanvue's native settings, which would let the banner show only when the trigger is on.

ASSUMPTION: grey sites use `disabled` + `title` as ticket 11 §5 says, not the house `NotWiredMenuRow` aria-disabled + click-to-explain pattern (rung 2 over rung 3). Overturned if phone users can't read the reason: the phone has no hover, so `title` is invisible there, and the fix is reusing that row's click-note.

ASSUMPTION: this Phase runs alongside Phase 02 in Wave 2 instead of after it (rung 2: owner "UI first"; rung 4: commits only edit app code and test-only Relay files, and the Drift test re-derives Fanvue membership whenever Phase 02's markers change). If it lands first, Fanvue's `nativeTriggers` lists Phase 02's four planned triggers and the static notice ships, and a GIF chip on Fanvue answers its 501 through `refusalText` until Phase 02's GIF send. Overturned if Phase 02 renames a marker reason so the parity fixture must be rewritten twice; then this Phase waits for Phase 02's marker commit.

## Review
codex (gpt via `codex exec`, reasoning high), 2026-12-01. Blind call on the plan workspace, then draft call. Note: the workspace held no `docs/spec/`, yet the draft call cited the Phase 01/02 specs (the read-only sandbox can read outside `-C`); their citations were checked against the real files before use.

Blind call:
- B1 Fanvue is a disabled "Coming soon" switcher row and the Relay registers only OnlyFans/Fansly (`PlatformSwitcher.tsx:82-100`, `platforms.py:74-83`) — **reject**: Phase 01 provides the row and registry entry (Depends on).
- B2 pin is a grey action but the pinned bar and its fetch must stay gated (`ChatSurface.tsx:398-399`, `useChatPinned.ts`) — **accept**: Grey rendering now keeps the bar and `useChatPinned` on `useCan`.
- B3 a Relay-served catalog or Shim reflection as source of truth — **reject**: ADR-0054 picks the static table; Out of Scope already names it.
- B4 the glossary says "every" mapped method, the drift code says "any"; controls bundle distinct operations (mass send/schedule/history, block/unblock, hide/delete chat, post read/write) — **partial**: "any" kept because it is the code (`test_platform_table_drift.py:143`), with the ADR/glossary wording flagged stale; `hide_chat` joins `delete_chat`'s map; mass and block stay one Capability per Out of Scope.
- B5 mixed scope needs operation-level sender filtering (schedule-only grant) — **reject**: `massSenders` and the mass composer already filter per operation and this Phase does not touch them; now recorded in Out of Scope.
- B6 the fallback lights OnlyFans controls while a Creator is unresolved; cold vs loaded-empty roster — **partial**: the fallback is intended (D7 comment `useCan.ts:17`, ADR-0054 no-flash) and stays; a hook test on the real query cache now pins both cases.
- B7 cover restored drafts, trailing GIFs, both schedule paths and the mass/post builders — **partial**: the drop sits in `buildSendArgs` upstream of both wire paths, with a wire-body test; GIFs are no longer dropped; the post composer clears tags on Creator switch (`postComposerReducer.ts:62`); mass is grey on Fanvue, and once lit a tagged mass is refused by the Relay before effects.
- B8 dropping locked text changes a paid message, so stop for review — **reject**: ticket 11 §5 orders the drop (rung 2); the greyed lock toggle now still shows its on state, so the chatter sees the text will go out unlocked.
- B9 the app parser flattens `{error:"reauth_required", message}` to the message, so a regex never sees the code (`relay.ts:131-132`) — **accept**: `describeLoadError` reads `body.detail.error`, tested with a body that goes through `parseResponse`.
- B10 the app currently retries a 501 — **reject**: already covered by `chatListRetry` false on 501.
- B11 grey reasons must work by keyboard and touch (`InfoTip.tsx:64-89`) — **partial**: `disabled` + `title` kept per ticket 11 §5 (rung 2); the existing grey-rendering ASSUMPTION names the phone fix.
- B12 decide the native-automation warning explicitly — **accept**: see D1.
- B13 test at the real Relay route with zero upstream writes — **accept**: the manual check now records detail, displayed text and zero effects together on a mixed-scope stack.
- B14 falsifiers (enabled action refused, grey action succeeds, refusal after a write, split app/Relay commits) — **partial**: the first three are what the new manual check looks for; the last is ADR-0054's own ASSUMPTION.

Draft call:
- D1 Phase 03 drops ticket 11 §7's banner while Phase 02's Out of Scope hands the UI warning to Phase 03 (`phase-02…:263`) — **accept**: `nativeAutomationNotice()` plus a lifecycle-editor banner, driven by a new `nativeTriggers` row field; story 35.
- D2 the GIF decision breaks Phase 02: GIF search/trending are their own Shim methods (`server.py:4905-4915`) and Phase 02 builds the `gif` send (`phase-02…:101`) — **accept**: `gif_search` maps to `gif_search`/`gif_trending`, no `SEND_REFUSALS` change, GIF chips still send.
- D3 the "any" rule contradicts ADR-0054's "every"; like keeps a hole because Fansly's unlike is Blocked (`useToggleMessageFlag.ts:36-49`) — **partial**: "any" follows the code and the ADR wording is flagged for amendment; like stays shown on Fansly as today, with the unlike's 501 shown through `refusalText` (ASSUMPTION extended).
- D4 the commit split moves lock/tag out of the Fansly change ticket 11 groups them with — **partial**: lock/tag move into commit 1; the extra Fansly greys (stories, delete chat, mass) stay because the drift rules derive them, and they are already flagged.
- D5a `posts → create_post` lights post edit and auto-post where `edit_post`/`save_queued_post` refuse — **partial**: mapping them into `posts` would grey Fansly's working composer (`fansly_shim.py:2397-2400`), so posts stays `create_post` and a new ASSUMPTION names the `post_edit` escape.
- D5b `hide_chat` and `delete_chat` are separate Shim methods — **accept**: both are now in `delete_chat`'s map.
- D5c with the any-`same` rule, Fansly `mass_premade` lights while drip/folder refuse — **reject**: per-branch greying is out of scope (now stated); those branches refuse before effects (ADR-0056).
- D6 Fansly `unproven` misses `chat_media` and `fan_activity`, both Blocked (`fansly_shim.py:2375-2376`) — **accept**: commit 1 lists all four.
- D8 Phase 01 does not widen the drift loader for "consent" (`test_platform_table_drift.py:97-98`; Phase 01 runs it "unchanged"), and the missing-scope → `reauth_required` mapping is implicit — **accept**: this Phase widens the loader if it is missing, and Depends on now requires the structured code with missing scope mapped to it.
- D9 chatter rows carry no `live_check` (`useAccountRow.ts:24`, `useCan.test.tsx:132-137`), so story 6's grant never lights for chatters — **accept**: story 6 says owner rows only, and the hook test covers chatters.
- D10 `useSendMessage` re-adds `locked_text: false` and `tagged_users: []` — **partial**: harmless because `send_refusal` tests truthiness (`fansly_shim.py:838`); a wire-body test was still added.
- D11 FanList/MessageList pass no or OnlyFans copy, and send failures bypass `refusalText` — **accept**: these call sites are now under Owns, with FanList/MessageList tests.
- D12 menu tests must assert confirmation, status and clipboard — **accept**.
- D13 hook mocks bypass real roster loading and grants — **accept**: `useCapability` test on the real query cache.
- D14 the hide sample omits fan activity — **accept**: fan activity and the pinned bar are added.
- D15 the bubble's double-click like, the auto-follow `get_user` preview and the AI comparison are untested — **accept**: all three have tests (AI as a table assertion that no Capability gates AI).
- D16 the gate swaps Shim prose for "<what>: not on this platform" (`side_effect_gate.py:394-399`), so fixture prose parity says nothing about the wire — **partial**: the Shim prose rewrite stays per ticket 11 §3; the spec now says what the wire carries and pins it with `refusalText` rows and the real-route manual check.
- D17 the manual 501 check has no zero-effect assertion — **accept**.
- D18 the branch grep misses multi-line/`switch` forms; `git grep '['` aborts under `!`; the commit check reads only subjects — **partial**: the shell grep is dropped in favour of the existing vitest scan (`platform.test.ts:96-99`, run by `vitest run lib/platform`). The `[` abort is rejected: the spec's regex is balanced, measured by running it with `fansly`, which exited 0 with no fatal error. The subject check stays as a marker only. Amended at ticket 73: the grep matches the subject ticket 62 shipped (6bbe5179af, no "fansly hidden" phrase), and `lib/capabilityPresentation` joins the vitest line because its table pins each Fansly grey.

Six-hats (plan review, 2026-12-01):
- White: drift wording "every" in ADR-0054:5 and CONTEXT vs the code's "any". **accept**: both amended to "any"; the stale note here is gone.
- Red: the banner says "Fanvue can send its own message" even when the trigger is off. **partial**: the banner stays static (no route reads native trigger state; Phase 02's skip reads it at run time), but now says "If {label}'s own {trigger message} is on, this one skips for that fan."
- Black: dead-grant shape differs between Phase 01 and this Phase. **accept**: Phase 01's table now answers `{detail: {error:"reauth_required"}}`, which this Phase already read; Depends on and the ASSUMPTION say so.
- Black: `describeLoadError` and the drift "consent" widening owned twice. **accept**: Phase 01 owns the label param, the `reauth_required` branch and its `parseResponse` test, and the widening; this Phase keeps only the 501 branch, "Insufficient scopes", the call sites and their tests. The conditional widening (Owns, rule, commit 1, test seed, Depends on) is removed.
- Green: run this Phase before or alongside Phase 02. **accept**: Wave 2 with Phase 02; Phase 02 is a soft dependency, the Drift test re-runs after its markers land (new ASSUMPTION). Codex D8's conditional widening is superseded.
