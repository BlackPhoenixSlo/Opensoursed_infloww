# Release 1: what works, what is off

Draft. Not signed yet.

Release 1 splits the agency's Creators across several Relays (Cells).
OnlyFans, Fansly, Fanvue and Privacy run in Cells.

Measured in the [10b container drill](../../deploy/fleet/tests/platforms-in-containers.sh) on founder on 2026-12-14 at `e704067e83` (exit 0). All 27 checks passed with zero guarded off-host attempts and zero double sends. The drill covered connection, inbox, fixture DMs and replay after carve, move, restore and simulated failover.
The replay probe boots a sibling Relay using the destination's DB, sessions, proxy registry and placement. The destination's Compose `.env` and `override.yml` are outside the replay check.

Most of the app works as today.
1 parts are switched off and 12 work with a gap.

## Switched off (1)

**Bulk login queue**
Pasting many logins at once is off: the list names new Creators, who have no Cell yet (ticket 141).

## Works with a gap (12)

**Bio pages (link-in-bio sites)**
Bio sites load from the Control cell at the app's /p address, and edits land there. Vault photos come from the Creator's Cell. A bio site's own web address (custom domain) does not load yet.

**Reads across every Creator**
Reads every Cell at once. A Cell that is down or errors leaves its part out, flagged partial. Roster counts keep a failed Cell's last known counts. Exports still download, marked partial in the file name and the first row. Long lists page across Cells and offer Retry. When a Creator moves between Cells, the sales and paid-message lists go on from the last row shown; the tips list starts again at page 1. A Cell that gains or loses a Creator reads back from the start for up to 5 pages, then is marked failed. A change in which Creators you may see starts the list again at page 1. In a long list a failed Cell stays marked until Retry. Chatting stats take clocked hours and rates per clocked hour from Control. If Control fails they show "—"; if a Cell fails, the rates are marked partial. The Fan Drawer's Spending Power and Chargeback Risk add up every Cell; a failed Cell keeps this Cell's numbers, flagged partial.

**S4S requests between Creators**
Requests, blocks and the schedule live on the Control cell; each Creator's Cell posts its own side once. Swaps between Creators on different Cells carry media too: at post time the poster's Cell streams the partner's media from the partner's Cell through the Control cell, after the partner's Cell rechecks its opt-in. If the Control cell or the partner's Cell is down during that fetch, the slot fails for good. Both Creators must be placed on a Cell: a request with media is refused (409) while either is not. Discovery and request previews come from each Creator's own Cell, and a finished slot shows Completed once its removal time passes.

**Online nudge**
Nudges when a fan comes online work; each keys on its queued job, so a crash never sends one twice. Bulk config edits name several Creators: a down Cell's Creators are marked missing.

**Remote login**
Logging in again a Creator already in the roster works. Logging in a new Creator is refused until ticket 141.

**Copy or import saved replies**
A copy reads the source replies from their Creator's Cell and writes them on each target Creator's Cell; if a Cell is down, its Creators are listed as not copied. Import from a file runs on the Creator's Cell.

**Split inbox**
Group edits save on each Creator's Cell; if a Cell is down, its Creators are listed as not saved. A new default is saved on Control and reaches every Cell with the next agency copy.

**Payroll and shift records**
Records, timesheets, and Recorded earnings include available Cell sales and flag earnings when a Cell is delayed. Shift history shows Cells with unavailable or delayed sales health. Moving sales to another Employee first checks each sale is unchanged. The result names each Creator: moved, already there, changed since (refresh), or unconfirmed (Retry is safe).

**Proxies**
The list reads every Cell; a down Cell's Creators show as "Cell down". Add proxies through a Creator to choose its Cell. Existing proxy rows test and delete on the Cell where they are stored.

2 app call sites wait on this.

**Connect a Creator (sessions)**
OnlyFans, Fansly and Privacy require a bound proxy. Fanvue may use one. Fansly and Privacy use their bound proxies for session import and provider traffic in Cells. After a Relay crash between binding the proxy and saving the session, the next start keeps the proxy if the session was saved and frees it if not.

**Mass messages**
OnlyFans works everywhere. Fansly, Fanvue and Privacy mass works only in the new Cells; the old ones still refuse it. In Cells, Fansly mass messages (send, schedule, premade and the runners) work per Creator through the send-ledger claim, like OnlyFans; a send needs an op id there, and a scheduled cancel takes no claim but checks the send permit. Fanvue sends only immediate broadcasts, each to a one-fan list whose fan has a Live-check grant; scheduling and cancel are a Fanvue platform limit and premade mass is not on its allowlist. Privacy sends through the same claim, five mass sends per Creator per UTC day counted in the Cell's own database; a send refused by the quota can retry the next UTC day. The quota row moves with the Creator on carve or move.

**Clock-event sales reassignment**
Control finds the Clock event's time on each Creator; each Creator's Cell moves its own sales and the result shows per Creator. A Cell that does not answer leaves its move unconfirmed; it may have applied, and Retry is safe.

## Works as today (46)

- Agency calls without a front-door route
- Public tracking links (/t/...)
- Shared stats links (/share/...)
- Auto clock-out
- Auto-reply
- Welcome-for-info message
- Follow-ups
- Send vault media to a fan (upload)
- Purchase follow-up
- Fanvue Creator link
- Fanvue webhook
- Translate
- Leak tracker
- Small tools
- API docs pages
- Creator list (roster)
- All inbox
- Feed posts and stories
- S4S profiles and promo posts
- Sign-in and security
- Team and access
- Shifts and clock-in
- Agency settings and alerts
- Chat with a fan
- Scheduled sends
- Priority mass
- Funnels
- Lifecycle messages
- Welcome message
- Full AI
- Automation rules
- Smart lists and OF lists
- Saved replies
- Vault library
- Customs
- Auto-follow
- Promotions and trials
- Tracking link stats
- Stats and reports per Creator
- Sales ingest
- Creator settings
- AI assistant
- Support chat
- OF profile, fans and streams
- Live updates
- Relay health and housekeeping

## To sign

Say "yes, Release 1 features signed" in the build chat.
We record your name, the date and the table's fingerprint
(short form: `a1a9c882fd5de319`).
Any change to the table needs a new yes.

## What is in each part

Generated from `service/cell_features.json` by
`scripts/cell_scope_scan.py --features`. Do not edit by hand.

<details><summary>Bulk login queue (off; 4 routes)</summary>

- `GET /admin/login/remote/queue`
- `GET /admin/login/remote/queue/{queue_id}`
- `POST /admin/login/remote/queue`
- `POST /admin/login/remote/queue/{queue_id}/cancel`

</details>

<details><summary>Bio pages (link-in-bio sites) (partial; 24 routes)</summary>

- `DELETE /admin/bio-pages/{pid}`
- `DELETE /admin/bio-pages/{pid}/avatar`
- `DELETE /admin/bio-pages/{pid}/background`
- `DELETE /admin/bio-pages/{pid}/domain`
- `DELETE /admin/bio-pages/{pid}/links/{lid}`
- `DELETE /admin/bio-pages/{pid}/links/{lid}/background`
- `GET /admin/bio-pages`
- `GET /admin/bio-pages/files/{collection}/{rid}/{filename}`
- `GET /admin/bio-pages/stock/{name}`
- `GET /admin/bio-pages/{pid}`
- `GET /fleet/vault-stills/{account_id}/{media_id}`
- `PATCH /admin/bio-pages/{pid}`
- `PATCH /admin/bio-pages/{pid}/links/{lid}`
- `POST /admin/bio-pages`
- `POST /admin/bio-pages/{pid}/avatar`
- `POST /admin/bio-pages/{pid}/avatar/vault`
- `POST /admin/bio-pages/{pid}/background`
- `POST /admin/bio-pages/{pid}/background/vault`
- `POST /admin/bio-pages/{pid}/domain/check`
- `POST /admin/bio-pages/{pid}/links`
- `POST /admin/bio-pages/{pid}/links/{lid}/background`
- `POST /admin/bio-pages/{pid}/links/{lid}/background/vault`
- `PUT /admin/bio-pages/{pid}/domain`
- `PUT /admin/bio-pages/{pid}/links/order`

</details>

<details><summary>Reads across every Creator (partial; 12 routes)</summary>

- `GET /admin/accounts/roster-counts`
- `GET /admin/fan-insights/{fan_id}`
- `GET /admin/full-ai/rules`
- `GET /admin/proxies`
- `GET /admin/rev/live`
- `GET /admin/screens/dashboard`
- `GET /admin/stats/attribution-coverage/recent`
- `GET /admin/stats/chatting-stats`
- `GET /admin/stats/per-employee`
- `GET /admin/users/llm-key-status`
- `GET /admin/users/{user_id}/accounts`
- `POST /admin/stats/xlsx`

</details>

<details><summary>S4S requests between Creators (partial; 18 routes, 2 jobs)</summary>

- `DELETE /admin/s4s/blocks/{profile_id}`
- `GET /admin/s4s/blocks`
- `GET /admin/s4s/discover`
- `GET /admin/s4s/requests`
- `GET /admin/s4s/requests/proposal`
- `GET /admin/s4s/schedule`
- `GET /fleet/s4s/media/{account_id}/{vault_media_id}`
- `GET /fleet/s4s/slots/{slot_id}/media/{vault_media_id}`
- `GET /fleet/s4s/stills/{account_id}/{vault_media_id}`
- `POST /admin/s4s/blocks`
- `POST /admin/s4s/requests`
- `POST /admin/s4s/requests/{request_id}/accept`
- `POST /admin/s4s/requests/{request_id}/cancel`
- `POST /admin/s4s/requests/{request_id}/decline`
- `POST /admin/s4s/requests/{request_id}/skip`
- `POST /admin/s4s/slots/{slot_id}/cancel`
- `POST /fleet/s4s/claim`
- `POST /fleet/s4s/sync`
- `automation:s4s_check`
- `s4s-sync`

</details>

<details><summary>Online nudge (partial; 4 routes, 2 jobs, 1 send kind)</summary>

- `GET /admin/nudge-config`
- `POST /admin/nudge-config/preview`
- `PUT /admin/nudge-config`
- `PUT /admin/nudge-config/bulk`
- `automation:nudge_online`
- `automation:nudge_online_fire`
- `nudge`

</details>

<details><summary>Remote login (partial; 5 routes)</summary>

- `GET /admin/login/remote/{job_id}`
- `POST /admin/login/remote/start`
- `POST /admin/login/remote/{job_id}/cancel`
- `POST /admin/login/remote/{job_id}/otp`
- `POST /admin/login/remote/{job_id}/retry`

</details>

<details><summary>Copy or import saved replies (partial; 3 routes)</summary>

- `GET /admin/saved-replies/import-template`
- `POST /admin/saved-replies/copy`
- `POST /admin/saved-replies/import`

</details>

<details><summary>Split inbox (partial; 4 routes)</summary>

- `GET /admin/split-inbox`
- `PATCH /admin/split-inbox`
- `PUT /admin/split-inbox`
- `PUT /admin/split-inbox/default`

</details>

<details><summary>Payroll and shift records (partial; 5 routes)</summary>

- `GET /admin/shifts/records`
- `GET /admin/shifts/timesheet`
- `POST /admin/ingest/transactions/attribute`
- `POST /admin/ingest/transactions/{tx_id}/attribute`
- `POST /admin/stats/shift-sales`

</details>

<details><summary>Proxies (partial; 9 routes, 4 jobs)</summary>

- `DELETE /admin/proxies/{label}`
- `POST /admin/proxies`
- `POST /admin/proxies/assign`
- `POST /admin/proxies/bulk`
- `POST /admin/proxies/{label}/test`
- `POST /admin/proxies/{label}/unbind`
- `POST /admin/proxy-pool/assign`
- `POST /admin/proxy-pool/unbind`
- `POST /fleet/proxy-bindings`
- `proxy-binding-inventory`
- `proxy-external-poll`
- `proxy-health-probe`
- `proxy-rebalance`

</details>

<details><summary>Connect a Creator (sessions) (partial; 16 routes, 4 jobs)</summary>

- `DELETE /admin/accounts/{account_id}`
- `DELETE /api/of/v2/sessions`
- `GET /api/of/live-window`
- `GET /api/of/v2/sessions`
- `PATCH /admin/accounts/{account_id}`
- `POST /admin/accounts/active`
- `POST /admin/accounts/{account_id}/active`
- `POST /admin/reload-session`
- `POST /admin/session/bootstrap`
- `POST /admin/session/fansly`
- `POST /admin/session/privacy`
- `POST /api/cell/reservations/handoff`
- `POST /api/of/live-window/session`
- `POST /fleet/accounts/left`
- `POST /fleet/reservations`
- `POST /fleet/reservations/takeover`
- `account-purge-resume`
- `creator-leave-resend`
- `pump-supervisor`
- `reservation-activation-retry`

</details>

<details><summary>Mass messages (partial; 19 routes, 3 jobs, 4 send kinds)</summary>

- `DELETE /admin/do-not-mass`
- `DELETE /api/of/v2/messages/queue/{queue_id}`
- `GET /admin/do-not-mass`
- `GET /admin/mass-composer-settings`
- `GET /admin/mass-messages`
- `GET /admin/paid-messages`
- `GET /api/of/v2/messages/queue`
- `GET /api/of/v2/messages/queue/buyers`
- `GET /api/of/v2/messages/queue/chart`
- `GET /api/of/v2/messages/queue/{queue_id:int}`
- `GET /api/of/v2/messages/templates`
- `POST /admin/do-not-mass`
- `POST /admin/mass-exclude/sync`
- `POST /admin/mass-messages/refresh`
- `POST /admin/messages/detect-mass`
- `POST /api/of/v2/messages/queue`
- `POST /api/of/v2/messages/queue/later`
- `PUT /admin/mass-composer-settings`
- `PUT /api/of/v2/messages/queue/{queue_id:int}`
- `automation:mass_premade`
- `automation:send_mass_message`
- `automation:unsend_messages`
- `manual_mass_schedule`
- `manual_mass_send`
- `mass_job`
- `mass_premade`

</details>

<details><summary>Clock-event sales reassignment (partial; 1 route)</summary>

- `GET /admin/shifts/clock-events/{clock_event_id}/sales-window`

</details>

<details><summary>Agency calls without a front-door route (works; no members)</summary>


</details>

<details><summary>Public tracking links (/t/...) (works; 5 routes, 2 jobs)</summary>

- `GET /fleet/public-keys/held`
- `GET /t/{slug}`
- `POST /fleet/public-keys`
- `POST /fleet/public-keys/release`
- `POST /t/{slug}/verify`
- `public-link-backfill`
- `tracking-click-classify`

</details>

<details><summary>Shared stats links (/share/...) (works; 4 routes)</summary>

- `DELETE /admin/link-shares/{share_id}`
- `GET /admin/link-shares`
- `GET /share/{key}/data`
- `POST /admin/link-shares`

</details>

<details><summary>Auto clock-out (works; no members)</summary>


</details>

<details><summary>Auto-reply (works; 2 routes, 1 job, 1 send kind)</summary>

- `GET /admin/autoreply-config`
- `PUT /admin/autoreply-config`
- `automation:autoreply`
- `autoreply`

</details>

<details><summary>Welcome-for-info message (works; 3 routes, 1 job, 2 send kinds)</summary>

- `GET /admin/welcome-chatter/results`
- `GET /admin/welcome-chatter/rules`
- `POST /admin/welcome-chatter/test/turn`
- `automation:welcome_chatter_for_info`
- `welcome_chatter`
- `welcome_closing_ppv`

</details>

<details><summary>Follow-ups (works; 1 job, 1 send kind)</summary>

- `automation:send_followup`
- `followup`

</details>

<details><summary>Send vault media to a fan (upload) (works; 5 routes, 1 job, 2 send kinds)</summary>

- `GET /api/of/v2/vault/upload/drive/list`
- `GET /api/of/v2/vault/upload/fan`
- `GET /api/of/v2/vault/upload/status`
- `POST /api/of/v2/vault/upload/batch`
- `POST /api/of/v2/vault/upload/batch/append`
- `vault-sweep`
- `vault_carrier`
- `vault_send`

</details>

<details><summary>Purchase follow-up (works; 2 routes, 1 job, 1 send kind)</summary>

- `GET /admin/purchase-followup-config`
- `PUT /admin/purchase-followup-config`
- `automation:purchase_followup`
- `purchase_followup`

</details>

<details><summary>Fanvue Creator link (works; 3 routes)</summary>

- `GET /admin/fanvue/link/{link_id}`
- `GET /admin/fanvue/oauth/callback`
- `POST /admin/fanvue/link/start`

</details>

<details><summary>Fanvue webhook (works; 1 route, 1 job)</summary>

- `POST /webhooks/fanvue`
- `fanvue-webhook-replay`

</details>

<details><summary>Translate (works; 1 route)</summary>

- `POST /admin/translate`

</details>

<details><summary>Leak tracker (works; 16 routes, 2 jobs)</summary>

- `DELETE /admin/leaks/watches/{account_id}`
- `GET /admin/leaks/all`
- `GET /admin/leaks/offer-video/{part}`
- `GET /admin/leaks/roster`
- `GET /admin/leaks/setup`
- `GET /admin/leaks/watches/{account_id}`
- `GET /admin/leaks/watches/{account_id}/leaks/{leak_id}/thumb`
- `GET /admin/leaks/watches/{account_id}/offer`
- `GET /fleet/leak-creators`
- `GET /fleet/leak-creators/{account_id}`
- `POST /admin/leaks/watches/{account_id}/offer-snooze`
- `POST /admin/leaks/watches/{account_id}/refresh`
- `POST /admin/leaks/watches/{account_id}/tracking`
- `POST /fleet/leak-watches/drop`
- `PUT /admin/leaks/key`
- `PUT /admin/leaks/watches/{account_id}`
- `leak-watch-sync`
- `leak-watch-tombstones`

</details>

<details><summary>Small tools (works; 5 routes)</summary>

- `GET /admin/full-ai/prepare-content/status`
- `GET /admin/vault-ai/standard-folders`
- `POST /admin/full-ai/prepare-content`
- `POST /admin/vault-ai/standard-folders/sync`
- `POST /admin/vault/cache/invalidate`

</details>

<details><summary>API docs pages (works; 8 routes)</summary>

- `GET /docs`
- `GET /docs/oauth2-redirect`
- `GET /openapi.json`
- `GET /redoc`
- `HEAD /docs`
- `HEAD /docs/oauth2-redirect`
- `HEAD /openapi.json`
- `HEAD /redoc`

</details>

<details><summary>Creator list (roster) (works; 1 route)</summary>

- `GET /admin/accounts`

</details>

<details><summary>All inbox (works; 3 routes)</summary>

- `GET /admin/chats/recent`
- `GET /admin/screens/inbox`
- `POST /admin/view-lease`

</details>

<details><summary>Feed posts and stories (works; 32 routes, 2 jobs, 4 send kinds)</summary>

- `DELETE /api/of/v2/posts/{post_id}`
- `DELETE /api/of/v2/posts/{post_id}/like`
- `DELETE /api/of/v2/posts/{post_id}/pin`
- `GET /api/of/v2/posts`
- `GET /api/of/v2/posts/bookmarks/all`
- `GET /api/of/v2/posts/buyers`
- `GET /api/of/v2/posts/chart`
- `GET /api/of/v2/posts/likes`
- `GET /api/of/v2/posts/search`
- `GET /api/of/v2/posts/stats`
- `GET /api/of/v2/posts/tagged-friend-users`
- `GET /api/of/v2/posts/tips`
- `GET /api/of/v2/posts/top`
- `GET /api/of/v2/posts/{post_id}`
- `GET /api/of/v2/posts/{post_id}/comments`
- `GET /api/of/v2/stories`
- `GET /api/of/v2/stories/archive`
- `GET /api/of/v2/stories/chart`
- `GET /api/of/v2/stories/highlights/{highlight_id}`
- `GET /api/of/v2/stories/top`
- `GET /api/of/v2/stories/viewers`
- `GET /api/of/v2/users/settings/story`
- `PATCH /api/of/v2/users/settings/story`
- `POST /api/of/v2/posts`
- `POST /api/of/v2/posts/{post_id}/archive`
- `POST /api/of/v2/posts/{post_id}/comments`
- `POST /api/of/v2/posts/{post_id}/like`
- `POST /api/of/v2/posts/{post_id}/pin`
- `POST /api/of/v2/stories`
- `POST /api/of/v2/stories/upload`
- `PUT /api/of/v2/posts/{post_id}`
- `PUT /api/of/v2/queue/posts/{post_id}`
- `automation:auto_posts`
- `automation:auto_stories`
- `feed_post`
- `manual_post`
- `manual_story`
- `story`

</details>

<details><summary>S4S profiles and promo posts (works; 8 routes, 1 job)</summary>

- `DELETE /admin/s4s/profiles/{account_id}/posts/{post_id}`
- `GET /admin/s4s/media/{media_id}`
- `GET /admin/s4s/profiles`
- `PATCH /admin/s4s/profiles/{account_id}/posts/{post_id}`
- `POST /admin/s4s/profiles/{account_id}/posts`
- `POST /admin/s4s/profiles/{account_id}/posts/{post_id}/primary`
- `PUT /admin/s4s/profiles/{account_id}`
- `PUT /admin/s4s/profiles/{account_id}/posts/{post_id}/media`
- `automation:s4s_post`

</details>

<details><summary>Sign-in and security (works; 30 routes)</summary>

- `GET /.well-known/oauth-authorization-server`
- `GET /.well-known/oauth-protected-resource`
- `GET /.well-known/oauth-protected-resource/admin/mcp`
- `GET /auth/2fa`
- `GET /auth/cells`
- `GET /auth/fleet/whois`
- `GET /auth/me`
- `GET /auth/oauth/authorize`
- `GET /auth/sessions`
- `GET /auth/system-diagnostics`
- `GET /chatter/invite/{token}`
- `POST /auth/2fa/activate`
- `POST /auth/2fa/disable`
- `POST /auth/2fa/init`
- `POST /auth/2fa/login`
- `POST /auth/2fa/recovery-codes`
- `POST /auth/actor`
- `POST /auth/login`
- `POST /auth/logout`
- `POST /auth/oauth/authorize`
- `POST /auth/oauth/register`
- `POST /auth/oauth/token`
- `POST /auth/register`
- `POST /auth/sessions/revoke-others`
- `POST /auth/sessions/{sid}/logout`
- `POST /auth/sign-in`
- `POST /auth/system-diagnostics`
- `POST /chatter/login`
- `POST /chatter/logout`
- `POST /chatter/register`

</details>

<details><summary>Team and access (works; 38 routes, 3 jobs)</summary>

- `DELETE /admin/chatters/invites/{token}`
- `DELETE /admin/employee-groups/{group_id}`
- `DELETE /admin/employees/{employee_id}`
- `DELETE /admin/impersonate`
- `DELETE /admin/users/{user_id}`
- `DELETE /admin/users/{user_id}/accounts/{account_id}`
- `GET /admin/audit`
- `GET /admin/chatters/invites`
- `GET /admin/chatters/{chatter_id}/access`
- `GET /admin/employee-groups`
- `GET /admin/employees`
- `GET /admin/employees/{employee_id}/access`
- `GET /admin/employees/{employee_id}/sessions`
- `GET /admin/users`
- `GET /admin/users/{user_id}/llm-keys`
- `GET /chatter/me`
- `GET /chatter/me/accounts`
- `GET /chatter/me/folder-access`
- `GET /fleet/agency-copy`
- `PATCH /admin/employee-groups/{group_id}`
- `PATCH /admin/employees/{employee_id}`
- `POST /admin/chatters/invite`
- `POST /admin/chatters/invites/{token}/resend`
- `POST /admin/chatters/link`
- `POST /admin/employee-groups`
- `POST /admin/employees`
- `POST /admin/employees/login`
- `POST /admin/employees/{employee_id}/2fa/reset`
- `POST /admin/employees/{employee_id}/password`
- `POST /admin/employees/{employee_id}/sessions/{sid}/logout`
- `POST /admin/impersonate`
- `POST /admin/users/{user_id}/accounts`
- `PUT /admin/chatters/{chatter_id}/account-access`
- `PUT /admin/chatters/{chatter_id}/folder-access`
- `PUT /admin/employee-groups/members`
- `PUT /admin/employees/{employee_id}/access`
- `PUT /admin/employees/{employee_id}/setup`
- `PUT /admin/users/{user_id}/llm-keys`
- `agency-copy-poll`
- `control-grant-gen`
- `grant-age-watch`

</details>

<details><summary>Shifts and clock-in (works; 14 routes, 2 jobs)</summary>

- `DELETE /admin/shifts/clock-events/{clock_event_id}`
- `GET /admin/shifts`
- `GET /admin/shifts/clock-events`
- `GET /admin/shifts/clock-status`
- `GET /admin/shifts/clocked-in`
- `GET /admin/shifts/me`
- `PATCH /admin/shifts/clock-events/{clock_event_id}`
- `PATCH /admin/shifts/{shift_id}`
- `POST /admin/shifts`
- `POST /admin/shifts/clock-heartbeat`
- `POST /admin/shifts/clock-in`
- `POST /admin/shifts/clock-out`
- `POST /admin/shifts/{shift_id}/cancel`
- `POST /fleet/creator-names`
- `clock-in-missed`
- `creator-names-to-control`

</details>

<details><summary>Agency settings and alerts (works; 32 routes, 2 jobs)</summary>

- `DELETE /admin/mcp`
- `DELETE /admin/owner-tokens/{token_id}`
- `DELETE /push/subscription`
- `GET /admin/agency-notifications`
- `GET /admin/ai-key-status`
- `GET /admin/mcp`
- `GET /admin/my-llm-keys`
- `GET /admin/owner-tokens`
- `GET /admin/sensitive-words`
- `GET /admin/sensitive-words/export`
- `GET /admin/sensitive-words/template`
- `GET /admin/settings/applied`
- `GET /admin/settings/{tab}`
- `GET /push/key`
- `POST /admin/agency-notifications/dismiss-all`
- `POST /admin/agency-notifications/read-all`
- `POST /admin/agency-notifications/{notification_id}/dismiss`
- `POST /admin/agency-notifications/{notification_id}/read`
- `POST /admin/mcp`
- `POST /admin/owner-tokens`
- `POST /admin/sensitive-words/add`
- `POST /admin/sensitive-words/delete`
- `POST /admin/sensitive-words/import`
- `POST /admin/sensitive-words/update`
- `POST /fleet/notices`
- `POST /fleet/push/prune`
- `POST /push/test`
- `PUT /admin/mcp`
- `PUT /admin/my-llm-keys`
- `PUT /admin/settings/{tab}`
- `PUT /push/native`
- `PUT /push/subscription`
- `bell-notices-to-control`
- `push-send`

</details>

<details><summary>Chat with a fan (works; 55 routes, 2 jobs, 4 send kinds)</summary>

- `DELETE /api/of/v2/chats/{chat_id}`
- `DELETE /api/of/v2/chats/{chat_id}/hide`
- `DELETE /api/of/v2/chats/{chat_id}/mark-as-read`
- `DELETE /api/of/v2/chats/{chat_id}/messages/pin`
- `DELETE /api/of/v2/chats/{chat_id}/mute`
- `DELETE /api/of/v2/messages/{message_id}`
- `DELETE /api/of/v2/messages/{message_id}/bookmark`
- `DELETE /api/of/v2/messages/{message_id}/like`
- `DELETE /api/of/v2/messages/{message_id}/pin/user/{user_id}`
- `GET /admin/auto-mute/status`
- `GET /admin/fan-replies/{account_id}`
- `GET /admin/fans/{account_id}/by-ids`
- `GET /admin/fans/{account_id}/spend-batch`
- `GET /admin/fans/{account_id}/{fan_id}`
- `GET /admin/fans/{account_id}/{fan_id}/insights`
- `GET /admin/fans/{account_id}/{fan_id}/ppv-history`
- `GET /admin/messages/{account_id}/{fan_id}`
- `GET /admin/messages/{account_id}/{fan_id}/attribution`
- `GET /admin/screens/chat`
- `GET /admin/unconfirmed-sends`
- `GET /api/of/v2/automation-restrict/{fan_id}`
- `GET /api/of/v2/chats`
- `GET /api/of/v2/chats/folders`
- `GET /api/of/v2/chats/unread-refresh`
- `GET /api/of/v2/chats/{chat_id}`
- `GET /api/of/v2/chats/{chat_id}/media`
- `GET /api/of/v2/chats/{chat_id}/media/{kind}`
- `GET /api/of/v2/chats/{chat_id}/messages`
- `GET /api/of/v2/chats/{chat_id}/messages/search`
- `GET /api/of/v2/chats/{chat_id}/pinned`
- `GET /api/of/v2/giphy/proxy/gifs/search`
- `GET /api/of/v2/giphy/proxy/gifs/trending`
- `GET /api/of/v2/labels`
- `GET /img`
- `PATCH /admin/fans/{account_id}/{fan_id}`
- `POST /admin/copilot/{account_id}/{fan_id}/suggest`
- `POST /admin/messages/{account_id}/{fan_id}/mark-read`
- `POST /admin/messages/{account_id}/{fan_id}/rescrape-now`
- `POST /admin/unconfirmed-sends/dismiss`
- `POST /admin/unconfirmed-sends/resolve`
- `POST /admin/unconfirmed-sends/retry`
- `POST /api/of/v2/chats/mark-as-read`
- `POST /api/of/v2/chats/{chat_id}/hide`
- `POST /api/of/v2/chats/{chat_id}/mark-as-read`
- `POST /api/of/v2/chats/{chat_id}/messages`
- `POST /api/of/v2/chats/{chat_id}/messages/scheduled`
- `POST /api/of/v2/chats/{chat_id}/mute`
- `POST /api/of/v2/labels`
- `POST /api/of/v2/labels/sort`
- `POST /api/of/v2/messages/{message_id}/bookmark`
- `POST /api/of/v2/messages/{message_id}/like`
- `POST /api/of/v2/messages/{message_id}/pin/user/{user_id}`
- `POST /api/of/v2/upload`
- `PUT /admin/fan-replies/{account_id}`
- `PUT /api/of/v2/messages/{message_id}/hide`
- `auto-mute-cadence`
- `automation:auto_mute_never_buyers`
- `composer`
- `composer_shim`
- `native_schedule`
- `restrict_ack`

</details>

<details><summary>Scheduled sends (works; 7 routes, 1 job, 2 send kinds)</summary>

- `DELETE /api/of/v2/scheduled-sends/{job_id}`
- `GET /api/of/v2/scheduled-sends`
- `GET /api/of/v2/schedules`
- `GET /api/of/v2/schedules/later/chat`
- `GET /api/of/v2/schedules/later/post`
- `POST /api/of/v2/scheduled-sends`
- `PUT /api/of/v2/schedules/{schedule_id}/publish`
- `automation:scheduled_send`
- `publish_now`
- `scheduled_send`

</details>

<details><summary>Priority mass (works; 4 routes, 1 job, 1 send kind)</summary>

- `GET /admin/priority-mass/runs`
- `POST /admin/priority-mass/runs`
- `POST /admin/priority-mass/runs/{run_id}/cancel`
- `POST /admin/priority-mass/runs/{run_id}/resume`
- `automation:priority_mass`
- `priority_mass`

</details>

<details><summary>Funnels (works; 8 routes, 1 job, 1 send kind)</summary>

- `DELETE /admin/funnels/{funnel_id}`
- `DELETE /admin/funnels/{funnel_id}/media/{account_id}`
- `GET /admin/funnels`
- `GET /admin/funnels/{funnel_id}`
- `GET /admin/funnels/{funnel_id}/media/{account_id}`
- `POST /admin/funnels`
- `PUT /admin/funnels/{funnel_id}`
- `PUT /admin/funnels/{funnel_id}/media/{account_id}`
- `automation:reply_mass_funnel`
- `funnel`

</details>

<details><summary>Lifecycle messages (works; 3 routes, 4 jobs, 2 send kinds)</summary>

- `GET /admin/lifecycle-message-config`
- `GET /admin/lifecycle-message-config/buyers`
- `PUT /admin/lifecycle-message-config`
- `automation:birthday_message`
- `automation:expired_message`
- `automation:expiry_message`
- `automation:resubscribe_message`
- `lifecycle`
- `lifecycle_initial`

</details>

<details><summary>Welcome message (works; 1 job, 1 send kind)</summary>

- `automation:send_welcome`
- `send_welcome`

</details>

<details><summary>Full AI (works; 19 routes, 2 jobs, 2 send kinds)</summary>

- `GET /admin/clara/bot-decisions`
- `GET /admin/clara/bot-health`
- `GET /admin/clara/fan-chat`
- `GET /admin/full-ai/config`
- `GET /admin/full-ai/mode`
- `GET /admin/full-ai/revenue`
- `GET /admin/full-ai/test/session`
- `GET /admin/full-ai/today`
- `POST /admin/full-ai/config/rollback`
- `POST /admin/full-ai/config/save`
- `POST /admin/full-ai/persona/draft`
- `POST /admin/full-ai/test/photo`
- `POST /admin/full-ai/test/settle`
- `POST /admin/full-ai/test/turn`
- `POST /admin/full-ai/test/unsend`
- `PUT /admin/full-ai/config/audience`
- `PUT /admin/full-ai/config/checkpoint`
- `PUT /admin/full-ai/config/draft`
- `PUT /admin/full-ai/mode`
- `automation:full_ai_chat`
- `full-ai-catchup-boot`
- `full_ai_live`
- `full_ai_ppv`

</details>

<details><summary>Automation rules (works; 12 routes, 6 jobs)</summary>

- `DELETE /admin/automation-rules/{rule_id}`
- `GET /admin/automation-rules`
- `GET /admin/cell/restore-gap`
- `GET /admin/system/automations`
- `GET /admin/system/runs`
- `PATCH /admin/automation-rules/{rule_id}`
- `POST /admin/automation-rules`
- `POST /admin/automation-rules/switch`
- `POST /admin/automation-rules/{rule_id}/run-now`
- `POST /admin/automation/enqueue`
- `POST /admin/cell-holds/release`
- `POST /admin/cell/restore-gap/confirm`
- `automation-exec`
- `automation:apply_profiles`
- `automation:gen_info`
- `automation:process_old_fans`
- `automation:scrape_chats`
- `automation:scrape_fan`

</details>

<details><summary>Smart lists and OF lists (works; 20 routes, 1 job)</summary>

- `DELETE /admin/smart-lists/{list_id}`
- `DELETE /api/of/v2/lists/{list_id}`
- `DELETE /api/of/v2/lists/{list_id}/users`
- `DELETE /api/of/v2/lists/{list_id}/users/{user_id}`
- `GET /admin/smart-lists`
- `GET /admin/smart-lists/{list_id}/resolve`
- `GET /api/of/v2/lists`
- `GET /api/of/v2/lists/{list_id}`
- `GET /api/of/v2/lists/{list_id}/posts`
- `GET /api/of/v2/lists/{list_id}/users`
- `PATCH /admin/smart-lists/{list_id}`
- `PATCH /api/of/v2/lists/{list_id}`
- `PATCH /api/of/v2/lists/{list_id}/pin-chat`
- `POST /admin/smart-lists`
- `POST /admin/smart-lists/preview`
- `POST /admin/smart-lists/{list_id}/activate`
- `POST /admin/smart-lists/{list_id}/deactivate`
- `POST /api/of/v2/lists`
- `POST /api/of/v2/lists/users`
- `POST /api/of/v2/lists/{list_id}/users/{user_id}`
- `automation:smart_list_sync`

</details>

<details><summary>Saved replies (works; 16 routes)</summary>

- `DELETE /admin/saved-replies/{reply_id}`
- `GET /admin/saved-replies`
- `GET /admin/saved-replies/fan-sent`
- `GET /admin/saved-replies/overview`
- `GET /admin/saved-replies/sequences`
- `GET /admin/saved-replies/stats`
- `POST /admin/saved-replies`
- `POST /admin/saved-replies/bulk`
- `POST /admin/saved-replies/copy-source`
- `POST /admin/saved-replies/delete`
- `POST /admin/saved-replies/fill/apply`
- `POST /admin/saved-replies/fill/plan`
- `POST /admin/saved-replies/fill/undo`
- `POST /admin/saved-replies/relabel`
- `POST /admin/saved-replies/sent`
- `PUT /admin/saved-replies/{reply_id}`

</details>

<details><summary>Vault library (works; 69 routes, 1 job)</summary>

- `DELETE /admin/vault-ai/category-icons/{category}`
- `DELETE /admin/vault-ai/internal-folders/{folder_id}`
- `DELETE /admin/vault-ai/of-folders/{list_id}`
- `GET /admin/vault-ai/cache/summary`
- `GET /admin/vault-ai/category-icons`
- `GET /admin/vault-ai/collect/status`
- `GET /admin/vault-ai/describe-all/plan`
- `GET /admin/vault-ai/describe-all/status`
- `GET /admin/vault-ai/download`
- `GET /admin/vault-ai/download/info`
- `GET /admin/vault-ai/download/resign`
- `GET /admin/vault-ai/duplicates`
- `GET /admin/vault-ai/flags-accuracy`
- `GET /admin/vault-ai/flags-all/status`
- `GET /admin/vault-ai/flags-review`
- `GET /admin/vault-ai/folder-plan`
- `GET /admin/vault-ai/folder-prices`
- `GET /admin/vault-ai/harvest-keywords/status`
- `GET /admin/vault-ai/image`
- `GET /admin/vault-ai/internal-folders`
- `GET /admin/vault-ai/items`
- `GET /admin/vault-ai/of-folders`
- `GET /admin/vault-ai/pack-candidates`
- `GET /admin/vault-ai/poster`
- `GET /admin/vault-ai/settings`
- `GET /admin/vault-ai/tag-facets`
- `GET /admin/vault-ai/thumb`
- `GET /admin/vault/fan-history`
- `GET /admin/vault/media-stats`
- `GET /admin/vault/used-media`
- `GET /admin/vault/wall-media`
- `GET /api/of/v2/vault/lists`
- `GET /api/of/v2/vault/media`
- `GET /api/of/v2/vault/media/{media_id}`
- `PATCH /admin/vault-ai/items/{media_id}`
- `POST /admin/vault-ai/category-icons/{category}`
- `POST /admin/vault-ai/check-drift`
- `POST /admin/vault-ai/collect`
- `POST /admin/vault-ai/collect/continue`
- `POST /admin/vault-ai/collect/stop`
- `POST /admin/vault-ai/describe`
- `POST /admin/vault-ai/describe-all`
- `POST /admin/vault-ai/duplicates/hide`
- `POST /admin/vault-ai/flags-all`
- `POST /admin/vault-ai/flags-review/grade`
- `POST /admin/vault-ai/folder-plan/apply`
- `POST /admin/vault-ai/folder-prices`
- `POST /admin/vault-ai/folders/from-tags`
- `POST /admin/vault-ai/folders/{folder_id}/publish`
- `POST /admin/vault-ai/harvest-keywords`
- `POST /admin/vault-ai/internal-folders`
- `POST /admin/vault-ai/internal-folders/{folder_id}/add`
- `POST /admin/vault-ai/internal-folders/{folder_id}/remove`
- `POST /admin/vault-ai/internal-folders/{folder_id}/rename`
- `POST /admin/vault-ai/internal-folders/{folder_id}/reorder`
- `POST /admin/vault-ai/items/{media_id}/hide`
- `POST /admin/vault-ai/of-folders`
- `POST /admin/vault-ai/of-folders/sort`
- `POST /admin/vault-ai/of-folders/{list_id}/add`
- `POST /admin/vault-ai/of-folders/{list_id}/remove`
- `POST /admin/vault-ai/of-folders/{list_id}/rename`
- `POST /admin/vault-ai/pack-triage`
- `POST /admin/vault-ai/reorder`
- `POST /admin/vault-ai/search-of`
- `POST /admin/vault-ai/sync`
- `POST /admin/vault/fan-history/sync`
- `POST /admin/vault/sends`
- `POST /admin/vault/sends/backfill`
- `PUT /admin/vault-ai/settings`
- `vault-collect`

</details>

<details><summary>Customs (works; 5 routes, 1 job)</summary>

- `GET /admin/customs`
- `GET /admin/customs/context`
- `GET /admin/customs/order`
- `POST /admin/customs/brief`
- `POST /admin/customs/clear`
- `automation:customs_watch`

</details>

<details><summary>Auto-follow (works; 2 routes, 1 job)</summary>

- `GET /admin/auto-follow/records`
- `GET /admin/auto-follow/stats`
- `automation:auto_follow`

</details>

<details><summary>Promotions and trials (works; 22 routes, 1 job)</summary>

- `DELETE /admin/promotions/{mirror_id}`
- `DELETE /admin/trial-links/{mirror_id}`
- `DELETE /api/of/v2/promotions/{promo_id}`
- `DELETE /api/of/v2/trials/{trial_id}`
- `GET /admin/promotions`
- `GET /admin/trial-links`
- `GET /api/of/v2/promotions`
- `GET /api/of/v2/promotions/chart`
- `GET /api/of/v2/promotions/claims`
- `GET /api/of/v2/promotions/stats`
- `GET /api/of/v2/trials`
- `GET /api/of/v2/trials/chart`
- `GET /api/of/v2/trials/claims`
- `GET /api/of/v2/trials/share-access`
- `GET /api/of/v2/trials/stats`
- `PATCH /admin/promotions/{mirror_id}`
- `POST /admin/promotions`
- `POST /admin/trial-links`
- `POST /api/of/v2/promotions`
- `POST /api/of/v2/promotions/{promo_id}/finish`
- `POST /api/of/v2/trials`
- `POST /api/of/v2/trials/share-access`
- `automation:promo_reactivate`

</details>

<details><summary>Tracking link stats (works; 26 routes, 1 job)</summary>

- `DELETE /admin/of-tracking-links/{campaign_id}`
- `DELETE /admin/tracking-links/{link_id}`
- `DELETE /api/of/v2/campaigns/share-access`
- `DELETE /api/of/v2/campaigns/{campaign_id}`
- `GET /admin/link-metrics/fans`
- `GET /admin/of-tracking-links`
- `GET /admin/of-tracking-links/earnings`
- `GET /admin/of-tracking-links/{campaign_id}/fans`
- `GET /admin/of-tracking-links/{campaign_id}/lifetime`
- `GET /admin/promo-list`
- `GET /admin/tracking-links`
- `GET /admin/tracking-links/summary`
- `GET /admin/tracking-links/{link_id}/analytics`
- `GET /api/of/v2/campaigns`
- `GET /api/of/v2/campaigns/chart`
- `GET /api/of/v2/campaigns/claimers`
- `GET /api/of/v2/campaigns/share-access`
- `GET /api/of/v2/campaigns/stats`
- `PATCH /admin/tracking-links/{link_id}`
- `POST /admin/of-tracking-links`
- `POST /admin/tracking-links`
- `POST /api/of/v2/campaigns`
- `POST /api/of/v2/campaigns/share-access`
- `PUT /admin/link-meta`
- `PUT /admin/link-meta/batch`
- `PUT /admin/promo-list`
- `link-figures-prewarm`

</details>

<details><summary>Stats and reports per Creator (works; 55 routes, 3 jobs)</summary>

- `GET /admin/backup/sales/disconnected`
- `GET /admin/backup/sales/{kind}.csv`
- `GET /admin/left-creators/backup/{kind}.csv`
- `GET /admin/left-creators/sales`
- `GET /admin/left-creators/{account_id}/sales.csv`
- `GET /admin/reports/catalogue`
- `GET /admin/reports/files/{file_id}`
- `GET /admin/stats/attribution-coverage`
- `GET /admin/stats/automation-runs`
- `GET /admin/stats/chat-export`
- `GET /admin/stats/chat-export/pull`
- `GET /admin/stats/chat-export/thread`
- `GET /admin/stats/fan-report`
- `GET /admin/stats/grok-calls`
- `GET /admin/stats/grok-cost`
- `GET /admin/stats/per-automation`
- `GET /admin/stats/per-fan-data`
- `GET /admin/stats/per-model`
- `GET /admin/stats/referrals`
- `GET /admin/stats/revenue`
- `GET /admin/stats/sales-records`
- `GET /admin/tips-list`
- `GET /admin/top-tippers`
- `GET /api/of/v2/earnings/chart`
- `GET /api/of/v2/fans-activity/list`
- `GET /api/of/v2/init`
- `GET /api/of/v2/insights/fan-retention`
- `GET /api/of/v2/insights/spending`
- `GET /api/of/v2/payments/referrals/balance`
- `GET /api/of/v2/payouts/balances`
- `GET /api/of/v2/payouts/chargebacks`
- `GET /api/of/v2/payouts/chargebacks/chart`
- `GET /api/of/v2/payouts/chargebacks/ratio`
- `GET /api/of/v2/payouts/chart`
- `GET /api/of/v2/payouts/check-receive`
- `GET /api/of/v2/payouts/download-approved-invoice`
- `GET /api/of/v2/payouts/referrals/chart`
- `GET /api/of/v2/payouts/requests`
- `GET /api/of/v2/payouts/requests/referral`
- `GET /api/of/v2/payouts/stats`
- `GET /api/of/v2/payouts/transactions`
- `GET /api/of/v2/streaks`
- `GET /api/of/v2/streaks/top`
- `GET /api/of/v2/users/me/profile/stats`
- `GET /api/of/v2/users/me/stats/messages/direct`
- `GET /api/of/v2/users/me/stats/messages/group`
- `GET /api/of/v2/users/me/stats/overview`
- `GET /api/of/v2/users/me/stats/today-activity`
- `GET /api/of/v2/users/me/stats/top/post`
- `GET /api/of/v2/users/me/stats/top/{kind}`
- `PATCH /api/of/v2/payouts/requests`
- `POST /admin/reports/files`
- `POST /admin/reports/run`
- `POST /admin/stats/chat-export/pull`
- `POST /api/of/v2/payouts/requests`
- `model-card-refresh`
- `of-new-subs`
- `of-stats-daily`

</details>

<details><summary>Sales ingest (works; 7 routes, 2 jobs)</summary>

- `GET /admin/ingest/transactions/health`
- `GET /admin/ingest/transactions/orphan-tips`
- `GET /admin/ingest/transactions/sales-needing-attribution`
- `POST /admin/ingest/transactions/{account_id}/pause`
- `POST /admin/ingest/transactions/{account_id}/resume`
- `POST /admin/ingest/transactions/{account_id}/run`
- `POST /admin/roster/{account_id}/crawl`
- `tx-ingest-fast-poll`
- `tx-ingest-supervisor`

</details>

<details><summary>Creator settings (works; 9 routes)</summary>

- `GET /admin/account-config`
- `GET /admin/of-consent/{account_id}`
- `GET /admin/ofm-writes/{account_id}`
- `GET /admin/style-config`
- `GET /api/of/ofm-writes`
- `PUT /admin/account-config`
- `PUT /admin/of-consent/{account_id}`
- `PUT /admin/ofm-writes/{account_id}`
- `PUT /admin/style-config`

</details>

<details><summary>AI assistant (works; 10 routes)</summary>

- `GET /admin/assistant/do-caps`
- `GET /admin/assistant/history`
- `GET /admin/ultra/plans/{plan_id}`
- `POST /admin/assistant/ask`
- `POST /admin/assistant/draft`
- `POST /admin/assistant/edit/apply`
- `POST /admin/ultra/plans`
- `POST /admin/ultra/plans/{plan_id}/cancel`
- `POST /admin/ultra/plans/{plan_id}/ok`
- `POST /admin/ultra/plans/{plan_id}/pick`

</details>

<details><summary>Support chat (works; 21 routes)</summary>

- `GET /admin/support/photos/{photo_id}`
- `GET /admin/support/thread`
- `GET /admin/support/unread`
- `GET /support`
- `GET /support/api/instance/photos/{photo_id}`
- `GET /support/api/instance/thread`
- `GET /support/api/instance/unread`
- `GET /support/api/photos/{photo_id}`
- `GET /support/api/threads`
- `GET /support/api/threads/{thread_id}`
- `POST /admin/support/messages`
- `POST /admin/support/messages/upload`
- `POST /admin/support/read`
- `POST /support/api/instance/messages`
- `POST /support/api/instance/messages/upload`
- `POST /support/api/instance/read`
- `POST /support/api/login`
- `POST /support/api/logout`
- `POST /support/api/summarise`
- `POST /support/api/threads/{thread_id}/reply`
- `POST /support/api/threads/{thread_id}/reply/upload`

</details>

<details><summary>OF profile, fans and streams (works; 66 routes, 1 job)</summary>

- `DELETE /api/of/v2/streams/obs/key`
- `DELETE /api/of/v2/streams/users/{user_id}/block`
- `DELETE /api/of/v2/subscriptions/bundles/{bundle_id}`
- `DELETE /api/of/v2/users/links/{link_id}`
- `DELETE /api/of/v2/users/social/buttons/{button_id}`
- `DELETE /api/of/v2/users/{user_id}/block`
- `DELETE /api/of/v2/users/{user_id}/restrict`
- `GET /api/of/v2/countries`
- `GET /api/of/v2/release-forms`
- `GET /api/of/v2/release-forms/mentions`
- `GET /api/of/v2/streams/chart`
- `GET /api/of/v2/streams/feed`
- `GET /api/of/v2/streams/top`
- `GET /api/of/v2/streams/users/blocked`
- `GET /api/of/v2/streams/viewers`
- `GET /api/of/v2/subscribers`
- `GET /api/of/v2/subscribers/online-ids`
- `GET /api/of/v2/subscriptions/bundles`
- `GET /api/of/v2/subscriptions/count/all`
- `GET /api/of/v2/subscriptions/subscribers/chart`
- `GET /api/of/v2/subscriptions/subscribers/latest`
- `GET /api/of/v2/subscriptions/subscribers/top`
- `GET /api/of/v2/users/links`
- `GET /api/of/v2/users/list`
- `GET /api/of/v2/users/me`
- `GET /api/of/v2/users/me/profile/views/qr`
- `GET /api/of/v2/users/me/referrals`
- `GET /api/of/v2/users/me/settings`
- `GET /api/of/v2/users/me/start-date-model`
- `GET /api/of/v2/users/notifications`
- `GET /api/of/v2/users/notifications/count`
- `GET /api/of/v2/users/notifications/money`
- `GET /api/of/v2/users/performers-search`
- `GET /api/of/v2/users/search`
- `GET /api/of/v2/users/settings/notifications/{transport}`
- `GET /api/of/v2/users/social/buttons`
- `GET /api/of/v2/users/{user_id_or_username}`
- `GET /api/of/v2/users/{user_id}/posts`
- `GET /api/of/v2/users/{user_id}/posts/photos`
- `GET /api/of/v2/users/{user_id}/posts/videos`
- `GET /api/of/v2/users/{user_id}/stories`
- `GET /api/of/v2/users/{user_id}/stories/highlights`
- `GET /api/of/v2/users/{user_id}/streams`
- `PATCH /api/of/v2/release-forms/toggle-show`
- `PATCH /api/of/v2/users/me`
- `PATCH /api/of/v2/users/me/reply-on-subscribe`
- `PATCH /api/of/v2/users/me/settings/security`
- `PATCH /api/of/v2/users/settings/notifications`
- `POST /api/of/v2/guests`
- `POST /api/of/v2/streams`
- `POST /api/of/v2/streams/users/{username}/block`
- `POST /api/of/v2/subscriptions/bundles`
- `POST /api/of/v2/users/me/profile-image`
- `POST /api/of/v2/users/notifications/read`
- `POST /api/of/v2/users/{user_id}/block`
- `POST /api/of/v2/users/{user_id}/restrict`
- `PUT /api/of/v2/subscriptions/bundles/{bundle_id}`
- `PUT /api/of/v2/subscriptions/{user_id}`
- `PUT /api/of/v2/subscriptions/{user_id}/custom-name`
- `PUT /api/of/v2/subscriptions/{user_id}/discount`
- `PUT /api/of/v2/subscriptions/{user_id}/note`
- `PUT /api/of/v2/users/links`
- `PUT /api/of/v2/users/me/settings/security`
- `PUT /api/of/v2/users/me/settings/security/blocked-countries`
- `PUT /api/of/v2/users/me/settings/security/blocked-ips`
- `PUT /api/of/v2/users/social/buttons`
- `online-ids-warm`

</details>

<details><summary>Live updates (works; 1 route, 6 jobs)</summary>

- `GET /events`
- `badge-reads`
- `boot-warm`
- `chat-sweep-cadence`
- `owe-verify`
- `persist-worker`
- `shared-refresher`

</details>

<details><summary>Relay health and housekeeping (works; 37 routes, 13 jobs)</summary>

- `DELETE /admin/errors`
- `GET /`
- `GET /admin/_debug/relay-cache-stats`
- `GET /admin/automation-kinds`
- `GET /admin/coalesce/stats`
- `GET /admin/errors`
- `GET /admin/errors/groups`
- `GET /admin/events/stats`
- `GET /admin/img-cache/disk`
- `GET /admin/img-cache/stats`
- `GET /admin/perflog/recent`
- `GET /admin/priority-lanes/stats`
- `GET /admin/secrets`
- `GET /admin/storyboard/stats`
- `GET /admin/streams`
- `GET /admin/system/switches`
- `GET /admin/system/throughput`
- `GET /api/cell/hold`
- `GET /database`
- `GET /fleet/system-diagnostics`
- `GET /health`
- `GET /img/by-hash/{h}`
- `GET /img/scrub`
- `GET /lanes-panel`
- `GET /lanes-panel/config`
- `GET /lanes-panel/restart`
- `GET /livez`
- `GET /readyz`
- `POST /admin/errors`
- `POST /admin/perflog/ingest`
- `POST /database/login`
- `POST /database/logout`
- `POST /img/scrub/cancel`
- `POST /lanes-panel/config`
- `POST /lanes-panel/restart`
- `PUT /admin/secrets`
- `PUT /admin/system/switches/{name}`
- `audit-retention-evictor`
- `error-groups-flush`
- `img-cache-evictor`
- `of-learned-words`
- `payload-size-cap`
- `perflog-evictor`
- `relay-cache-stats`
- `runtime-switches-load`
- `send-ops-sibling-recover`
- `sqlite-optimize`
- `storyboard-evictor`
- `throughput-flush`
- `wal-trim`

</details>
