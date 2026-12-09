# Fanvue Manager controls

Generated from `app/lib/fanvueControls.ts`; do not edit by hand. Regenerate: `cd app && pnpm exec vitest run lib/fanvueControlDoc -u`.

## Totals

| Status | Controls |
| --- | --- |
| Wired | 113 |
| Greyed, Lacks | 82 |
| Greyed, Not wired | 36 |
| Hidden | 28 |
| Total | 259 |

## Pages

### `/home` · Home · tracer

wired 4 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/home` | Home | wired |  |
| `/home#period` | Earnings period | wired |  |
| `/home#unread` | Unread notifications count | wired |  |
| `/home#full-ai-mode` | Full AI mode | wired |  |

### `/feed` · Feed · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/feed` | Feed | hidden | fan-side page; the Manager is creator-only |

### `/{username}` · Profile · read

wired 1 · greyed, lacks 2 · greyed, not wired 2 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/{username}` | Profile | wired |  |
| `/{username}#verified` | Verified badge | greyed (Lacks) | platform_lacks:verified_badge |
| `/{username}#posts` | Posts tab | greyed (Not wired, park relay) | no Relay route yet: posts |
| `/{username}#media` | Media tab | greyed (Not wired, park relay) | no Relay route yet: posts |
| `/{username}#drops` | Drops card | greyed (Lacks) | platform_lacks:drops |

### `/myprofile/edit` · Edit profile · hub

wired 1 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/myprofile/edit` | Edit profile | wired |  |

### `/myprofile/edit/profile-info` · Profile info · read

wired 1 · greyed, lacks 2 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/myprofile/edit/profile-info` | Profile info | wired |  |
| `/myprofile/edit/profile-info#location` | Location | greyed (Lacks) | platform_lacks:profile_location |
| `/myprofile/edit/profile-info#website` | Website | greyed (Lacks) | platform_lacks:profile_website |
| `/myprofile/edit/profile-info#save` | Save profile info | greyed (Not wired, park writes) | read-only for now |

### `/myprofile/edit/social-media` · Social links · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/myprofile/edit/social-media` | Social links | greyed (Lacks) | platform_lacks:profile_settings |

### `/myprofile/edit/intro-video` · Intro video · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/myprofile/edit/intro-video` | Intro video | greyed (Lacks) | platform_lacks:profile_settings |

### `/myprofile/edit/gender` · Gender · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/myprofile/edit/gender` | Gender | greyed (Lacks) | platform_lacks:profile_settings |

### `/myprofile/creator-onboarding` · Onboarding · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/myprofile/creator-onboarding` | Onboarding | hidden | one-time onboarding wizard with no disabled state |

### `/create` · New post · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/create` | New post | greyed (Not wired, park writes) | read-only for now |

### `/create/story` · New story · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/create/story` | New story | greyed (Not wired, park writes) | read-only for now |

### `/post/{postUuid}` · Post · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/post/{postUuid}` | Post | greyed (Not wired, park relay) | no Relay route yet: posts |

### `/post/{postUuid}/edit` · Edit post · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/post/{postUuid}/edit` | Edit post | greyed (Not wired, park writes) | read-only for now |

### `/post/{postUuid}/tips` · Post tips · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/post/{postUuid}/tips` | Post tips | greyed (Not wired, park relay) | no Relay route yet: post tips |

### `/story/{storyUuid}` · Story · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/story/{storyUuid}` | Story | greyed (Not wired, park relay) | no Relay route yet: stories |

### `/vault` · Vault · tracer

wired 13 · greyed, lacks 1 · greyed, not wired 2 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/vault` | Vault | wired |  |
| `/vault#grid` | Vault grid | wired |  |
| `/vault#folders` | Vault folders | wired |  |
| `/vault#upload` | Upload | wired |  |
| `/vault#delete` | Delete media | greyed (Not wired, park writes) | read-only for now |
| `/vault#folder-create` | New folder | wired |  |
| `/vault#folder-rename` | Rename folder | wired |  |
| `/vault#folder-delete` | Delete folder | wired |  |
| `/vault#select` | Select media | wired |  |
| `/vault#media-add` | Add to folder | wired |  |
| `/vault#media-remove` | Remove from folder | wired |  |
| `/vault#ai-reading` | AI reading on tiles | wired |  |
| `/vault#ai-details` | AI details and tag edit | wired |  |
| `/vault#hide` | Remove from vault | greyed (Lacks) | platform_lacks:hide_vault_media |
| `/vault#ai-folders` | AI folders | wired |  |
| `/vault#ai-folders-apply` | Create AI folders as Platform folders | greyed (Not wired, park writes) | read-only for now |

### `/queue` · Queue · read

wired 4 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/queue` | Queue | wired |  |
| `/queue#month` | Previous and next month | wired |  |
| `/queue#filter` | Posts or messages filter | wired |  |
| `/queue#calendar` | Queue calendar days | wired |  |

### `/queue/{isoDay}` · Queue day · read

wired 1 · greyed, lacks 0 · greyed, not wired 2 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/queue/{isoDay}` | Queue day | wired |  |
| `/queue/{isoDay}#edit` | Edit scheduled item | greyed (Not wired, park writes) | read-only for now |
| `/queue/{isoDay}#delete` | Delete scheduled item | greyed (Not wired, park writes) | read-only for now |

### `/drops` · Drops · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/drops` | Drops | greyed (Lacks) | platform_lacks:drops |

### `/drops/new` · New drop · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/drops/new` | New drop | greyed (Lacks) | platform_lacks:drops |

### `/drops/contents` · Drop contents · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/drops/contents` | Drop contents | greyed (Lacks) | platform_lacks:drops |

### `/media-links` · Media links · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/media-links` | Media links | greyed (Not wired, park relay) | no Relay route yet: media links |

### `/media/{mediaUuid}/collaborators` · Media collaborators · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/media/{mediaUuid}/collaborators` | Media collaborators | greyed (Lacks) | Fanvue has no tagged users (platform_lacks:tagged_users) |

### `/messages` · Messages · tracer

wired 6 · greyed, lacks 3 · greyed, not wired 0 · hidden 2

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/messages` | Messages | wired |  |
| `/messages#inbox` | Inbox list | wired |  |
| `/messages#filter-unread` | Unread filter | wired |  |
| `/messages#filter-list` | List filter | wired |  |
| `/messages#filter-online` | Online filter | greyed (Lacks) | platform_lacks:chat_filter |
| `/messages#search` | Fan search | wired |  |
| `/messages#filter-tips` | Tips filter | hidden | Fanvue has no tips filter |
| `/messages#filter-priority` | Priority filter | hidden | Fanvue has no priority filter |
| `/messages#mark-all-read` | Mark all read | wired |  |
| `/messages#row-price` | Last message price and tip mark | greyed (Lacks) | platform_lacks:chat_row_price |
| `/messages#cannot-send` | Can't-message notice | greyed (Lacks) | platform_lacks:send_eligibility |

### `/messages?chat={chatUuid}` · Chat · tracer

wired 12 · greyed, lacks 11 · greyed, not wired 3 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/messages?chat={chatUuid}` | Chat | wired |  |
| `/messages?chat={chatUuid}#thread` | Thread | wired |  |
| `/messages?chat={chatUuid}#mark-read` | Mark read | wired |  |
| `/messages?chat={chatUuid}#mark-unread` | Mark unread | wired |  |
| `/messages?chat={chatUuid}#send` | Send | wired |  |
| `/messages?chat={chatUuid}#composer` | Message box | wired |  |
| `/messages?chat={chatUuid}#ppv-price` | PPV price | greyed (Not wired, park writes) | read-only for now |
| `/messages?chat={chatUuid}#message-price` | Message price and tip mark | greyed (Lacks) | platform_lacks:message_price |
| `/messages?chat={chatUuid}#locked-text` | Locked text | greyed (Lacks) | Fanvue has no locked text (platform_lacks:locked_text) |
| `/messages?chat={chatUuid}#tag-users` | Tag creators | greyed (Lacks) | Fanvue has no tagged users (platform_lacks:tagged_users) |
| `/messages?chat={chatUuid}#gif-search` | GIF search | greyed (Lacks) | Fanvue has no GIF search (platform_lacks:gif_search) |
| `/messages?chat={chatUuid}#react` | React | greyed (Lacks) | platform_lacks:message_react |
| `/messages?chat={chatUuid}#like` | Like | greyed (Lacks) | platform_lacks:message_react |
| `/messages?chat={chatUuid}#pin` | Pin message | greyed (Lacks) | Fanvue has no message pinning (platform_lacks:pin_message) |
| `/messages?chat={chatUuid}#block` | Block | greyed (Lacks) | Not yet checked on Fanvue (not_built:block) |
| `/messages?chat={chatUuid}#restrict` | Restrict | greyed (Lacks) | Fanvue has no restrict (platform_lacks:restrict) |
| `/messages?chat={chatUuid}#notes` | Fan notes | greyed (Not wired, park writes) | read-only for now |
| `/messages?chat={chatUuid}#nickname` | Nickname | greyed (Not wired, park writes) | read-only for now |
| `/messages?chat={chatUuid}#follow` | Follow | greyed (Lacks) | Fanvue has no follow (platform_lacks:follow) |
| `/messages?chat={chatUuid}#unfollow` | Unfollow | greyed (Lacks) | Fanvue has no follow (platform_lacks:follow) |
| `/messages?chat={chatUuid}#translate` | Translate message | wired |  |
| `/messages?chat={chatUuid}#copilot` | AI Copilot | wired |  |
| `/messages?chat={chatUuid}#script-suggest` | Script step suggestion | wired (plugin-gated: scripts; hidden in builds without it) |  |
| `/messages?chat={chatUuid}#ai-profile` | Fan AI profile | wired |  |
| `/messages?chat={chatUuid}#fan-insights` | Fan insights | wired |  |
| `/messages?chat={chatUuid}#fan-ai-toggle` | Fan AI panel toggle (phone) | wired |  |

### `/messages/new` · New mass message · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/messages/new` | New mass message | greyed (Not wired, park writes) | read-only for now |

### `/mass-messages` · Mass messages · read

wired 6 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/mass-messages` | Mass messages | wired |  |
| `/mass-messages#send` | Mass send | greyed (Not wired, park writes) | read-only for now |
| `/mass-messages#history` | Mass history | wired |  |
| `/mass-messages#filter` | Sent or scheduled filter | wired |  |
| `/mass-messages#range` | Mass messages date range | wired |  |
| `/mass-messages#sort` | Mass messages sort | wired |  |
| `/mass-messages#unsend` | Unsend mass message | wired |  |

### `/settings/creator/automated-messages` · Automated messages · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/creator/automated-messages` | Automated messages | greyed (Not wired, park relay) | no Relay route yet: automated messages; Fanvue's own automated messages may send alongside our welcome automation |

### `/settings/creator/automated-messages/{automatedMessage}` · Automated message · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/creator/automated-messages/{automatedMessage}` | Automated message | greyed (Not wired, park relay) | no Relay route yet: automated messages; Fanvue's own automated messages may send alongside our welcome automation |

### `/lists` · Lists · read

wired 9 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/lists` | Lists | wired |  |
| `/lists#list` | Lists list | wired |  |
| `/lists#open` | Open list | wired |  |
| `/lists#filter` | List type filter | wired |  |
| `/lists#search` | List name search | wired |  |
| `/lists#sort` | Lists sort | wired |  |
| `/lists#create` | Create list | wired |  |
| `/lists#new-smart` | New smart list | greyed (Lacks) | platform_lacks:dynamic_lists |
| `/lists#rename` | Rename list | wired |  |
| `/lists#delete` | Delete list | wired |  |

### `/lists/{smartList}` · Smart list · read

wired 2 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/lists/{smartList}` | Smart list | wired |  |
| `/lists/{smartList}#members` | Smart list members | wired |  |

### `/lists/custom/{uuid}` · Custom list · read

wired 4 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/lists/custom/{uuid}` | Custom list | wired |  |
| `/lists/custom/{uuid}#members` | Custom list members | wired |  |
| `/lists/custom/{uuid}#members-add` | Add members | wired |  |
| `/lists/custom/{uuid}#remove` | Remove from list | wired |  |

### `/lists/smart/{uuid}` · Dynamic list · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/lists/smart/{uuid}` | Dynamic list | greyed (Lacks) | platform_lacks:dynamic_lists |

### `/lists/smart/new` · New dynamic list · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/lists/smart/new` | New dynamic list | greyed (Lacks) | platform_lacks:dynamic_lists |

### `/lists/smart/new/preview` · Dynamic list preview · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/lists/smart/new/preview` | Dynamic list preview | greyed (Lacks) | platform_lacks:dynamic_lists |

### `/following` · Following · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/following` | Following | hidden | fan-side page; the Manager is creator-only |

### `/subscriptions` · Subscriptions · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/subscriptions` | Subscriptions | hidden | fan-side page; the Manager is creator-only |

### `/insights` · Insights · tracer

wired 8 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/insights` | Insights | wired |  |
| `/insights#tiles` | Earnings tiles | wired |  |
| `/insights#charts` | Charts | wired |  |
| `/insights#tabs` | Insights tabs | wired |  |
| `/insights#range` | Insights date range | wired |  |
| `/insights#top-spenders` | Top spenders tab table | wired |  |
| `/insights#retention` | Fan retention | wired |  |
| `/insights#refunds` | Refunds and chargebacks | wired |  |

### `/insights?tab=aiChatbot` · AI chatbot insights · tracer

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/insights?tab=aiChatbot` | AI chatbot insights | greyed (Lacks) | platform_lacks:my_ai |

### `/insights/top-spenders` · Top spenders · read

wired 4 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/insights/top-spenders` | Top spenders | wired |  |
| `/insights/top-spenders#table` | Top spenders table | wired |  |
| `/insights/top-spenders#period` | Top spenders period | wired |  |
| `/insights/top-spenders#sort` | Top spenders sort | wired |  |

### `/insights/ai-chatbot-fans` · AI chatbot fans · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/insights/ai-chatbot-fans` | AI chatbot fans | greyed (Lacks) | platform_lacks:my_ai |

### `/account-health` · Account health · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/account-health` | Account health | greyed (Not wired, park relay) | no Relay route yet: account health |

### `/notifications/{type}` · Notifications · read

wired 4 · greyed, lacks 1 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/notifications/{type}` | Notifications | wired |  |
| `/notifications/{type}#list` | Notification feed | wired |  |
| `/notifications/{type}#mark-read` | Mark notifications read | hidden | Fanvue has no notification read marking |
| `/notifications/{type}#tabs` | Notification type tabs | wired |  |
| `/notifications/{type}#payouts` | Payout notifications | greyed (Lacks) | platform_lacks:notifications_payout |
| `/notifications/{type}#unread` | Unread notification counts | wired |  |

### `/tracking-links` · Tracking links · read

wired 5 · greyed, lacks 0 · greyed, not wired 2 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/tracking-links` | Tracking links | wired |  |
| `/tracking-links#list` | Tracking links list | wired |  |
| `/tracking-links#sort` | Tracking links sort | wired |  |
| `/tracking-links#range` | Tracking links date range | wired |  |
| `/tracking-links#details` | Tracking link details | wired |  |
| `/tracking-links#create` | Create tracking link | greyed (Not wired, park writes) | read-only for now |
| `/tracking-links#edit` | Edit tracking link | greyed (Not wired, park writes) | read-only for now |

### `/growth/links` · Growth links · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/growth/links` | Growth links | greyed (Lacks) | platform_lacks:growth_campaigns |

### `/growth/campaigns` · Campaigns · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/growth/campaigns` | Campaigns | greyed (Lacks) | platform_lacks:growth_campaigns |

### `/growth/campaigns/{id}` · Campaign · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/growth/campaigns/{id}` | Campaign | greyed (Lacks) | platform_lacks:growth_campaigns |

### `/promotions` · Promotions · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/promotions` | Promotions | greyed (Not wired, park relay) | no Relay route yet: promotions |

### `/creator-promotions` · Price and promotions · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/creator-promotions` | Price and promotions | greyed (Not wired, park relay) | no Relay route yet: promotions |

### `/checkout/links` · Checkout links · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/checkout/links` | Checkout links | greyed (Not wired, park relay) | no Relay route yet: checkout links |

### `/checkout/links/new` · New checkout link · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/checkout/links/new` | New checkout link | greyed (Not wired, park writes) | read-only for now |

### `/affiliate-links` · Affiliate links · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/affiliate-links` | Affiliate links | greyed (Lacks) | platform_lacks:affiliate |

### `/affiliate-links/browse` · Affiliate offers · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/affiliate-links/browse` | Affiliate offers | greyed (Lacks) | platform_lacks:affiliate |

### `/agency-tracking` · Pixel tracking · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/agency-tracking` | Pixel tracking | hidden | agency-admin page; the Manager is scoped to one creator |

### `/agency-tracking/links` · Pixel links · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/agency-tracking/links` | Pixel links | hidden | agency-admin page; the Manager is scoped to one creator |

### `/agency-tracking/events` · Pixel events · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/agency-tracking/events` | Pixel events | hidden | agency-admin page; the Manager is scoped to one creator |

### `/my-ai` · My AI · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai` | My AI | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/personality` · My AI personality · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/personality` | My AI personality | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/chat` · My AI chat · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/chat` | My AI chat | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/call` · My AI call · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/call` | My AI call | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/voice` · My AI voice · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/voice` | My AI voice | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/voice/design` · My AI voice design · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/voice/design` | My AI voice design | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/voice/clone` · My AI voice clone · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/voice/clone` | My AI voice clone | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/chat/manage-fans` · My AI fans · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/chat/manage-fans` | My AI fans | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/chat/upsell-content` · My AI upsells · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/chat/upsell-content` | My AI upsells | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/chat/bundles` · My AI bundles · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/chat/bundles` | My AI bundles | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/chat/reply-delay` · My AI reply delay · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/chat/reply-delay` | My AI reply delay | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/chat/active-hours` · My AI hours · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/chat/active-hours` | My AI hours | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/chat/follow-ups` · My AI follow-ups · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/chat/follow-ups` | My AI follow-ups | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/chat/extra-instructions` · My AI instructions · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/chat/extra-instructions` | My AI instructions | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/chat/sell-exclusions` · My AI exclusions · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/chat/sell-exclusions` | My AI exclusions | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/chat/writing-style` · My AI style · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/chat/writing-style` | My AI style | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/my-ai/scripts` · My AI scripts · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/my-ai/scripts` | My AI scripts | greyed (Lacks) | platform_lacks:my_ai; Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI |

### `/apps` · Apps · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/apps` | Apps | hidden | app store; consents happen on the platform |

### `/apps/installed` · Installed apps · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/apps/installed` | Installed apps | hidden | app store; consents happen on the platform |

### `/apps/{appUuid}` · App · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/apps/{appUuid}` | App | hidden | app store; consents happen on the platform |

### `/connect-manager` · Agency connections · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/connect-manager` | Agency connections | greyed (Lacks) | platform_lacks:agency_connect |

### `/fanvue-rewards` · Rewards · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/fanvue-rewards` | Rewards | greyed (Lacks) | platform_lacks:rewards |

### `/fanvue-rewards/how-it-works` · Rewards explainer · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/fanvue-rewards/how-it-works` | Rewards explainer | hidden | explainer whose content would be the platform's own copy |

### `/wallet` · Wallet · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/wallet` | Wallet | hidden | fan-side page; the Manager is creator-only |

### `/dev` · Developer portal · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/dev` | Developer portal | hidden | developer portal, not a creator page |

### `/settings` · Settings · hub

wired 1 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings` | Settings | wired |  |

### `/settings/account` · Account · tracer

wired 1 · greyed, lacks 0 · greyed, not wired 3 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/account` | Account | wired |  |
| `/settings/account#name` | Edit display name | greyed (Not wired, park writes) | read-only for now |
| `/settings/account#handle` | Edit handle | greyed (Not wired, park writes) | read-only for now |
| `/settings/account#avatar` | Change avatar | greyed (Not wired, park writes) | read-only for now |

### `/settings/account/info` · Account info · read

wired 1 · greyed, lacks 3 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/account/info` | Account info | wired |  |
| `/settings/account/info#online-status` | Online status visibility | greyed (Lacks) | platform_lacks:online_visibility |
| `/settings/account/info#tips` | Tips on or off | greyed (Lacks) | platform_lacks:tips_toggle |
| `/settings/account/info#earning` | Earning enabled | greyed (Lacks) | platform_lacks:can_earn |
| `/settings/account/info#save` | Save account info | greyed (Not wired, park writes) | read-only for now |

### `/settings/account/change-my-password` · Password · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/account/change-my-password` | Password | greyed (Lacks) | platform_lacks:account_security |

### `/settings/account/delete-my-account` · Delete account · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/account/delete-my-account` | Delete account | greyed (Lacks) | platform_lacks:account_security |

### `/settings/account/enable-two-factor-authentication` · Two-factor · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/account/enable-two-factor-authentication` | Two-factor | greyed (Lacks) | platform_lacks:account_security |

### `/settings/account/linked-accounts` · Linked accounts · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/account/linked-accounts` | Linked accounts | greyed (Lacks) | platform_lacks:account_security |

### `/settings/account/third-party-apps` · App consents · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/account/third-party-apps` | App consents | greyed (Lacks) | platform_lacks:account_security |

### `/settings/notifications` · Notification settings · hub

wired 1 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/notifications` | Notification settings | wired |  |

### `/settings/notifications/email` · Email notifications · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/notifications/email` | Email notifications | greyed (Lacks) | platform_lacks:notification_settings |

### `/settings/notifications/email-preferences` · Email preferences · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/notifications/email-preferences` | Email preferences | greyed (Lacks) | platform_lacks:notification_settings |

### `/settings/notifications/marketing` · Marketing notifications · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/notifications/marketing` | Marketing notifications | greyed (Lacks) | platform_lacks:notification_settings |

### `/settings/notifications/push` · Push notifications · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/notifications/push` | Push notifications | greyed (Lacks) | platform_lacks:notification_settings |

### `/settings/notifications/site` · On-site notifications · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/notifications/site` | On-site notifications | greyed (Lacks) | platform_lacks:notification_settings |

### `/settings/privacy-and-safety` · Privacy · hub

wired 1 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/privacy-and-safety` | Privacy | wired |  |

### `/settings/privacy-and-safety/block-by-country` · Country blocking · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/privacy-and-safety/block-by-country` | Country blocking | greyed (Lacks) | platform_lacks:privacy_settings |

### `/settings/privacy-and-safety/blocked-users` · Blocked fans · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/privacy-and-safety/blocked-users` | Blocked fans | greyed (Not wired, park relay) | no Relay route yet: blocks |

### `/settings/privacy-and-safety/cookies` · Cookies · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/privacy-and-safety/cookies` | Cookies | hidden | a preference of the platform's own website, not of the creator account |

### `/settings/creator` · Creator settings · hub

wired 1 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/creator` | Creator settings | wired |  |

### `/settings/creator/creator-profile` · Creator profile · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/creator/creator-profile` | Creator profile | greyed (Lacks) | platform_lacks:profile_settings |

### `/settings/creator/subscription-and-promotions` · Subscription price · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/creator/subscription-and-promotions` | Subscription price | greyed (Not wired, park relay) | no Relay route yet: subscription price |

### `/settings/creator/experience-actions` · Experience pricing · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/creator/experience-actions` | Experience pricing | greyed (Not wired, park relay) | no Relay route yet: experiences |

### `/settings/creator/comment-controls` · Comment controls · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/creator/comment-controls` | Comment controls | greyed (Lacks) | platform_lacks:comment_controls |

### `/settings/creator/tracking-links` · Tracking links setting · alias

wired 1 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/creator/tracking-links` | Tracking links setting | wired |  |

### `/settings/payments` · Payments · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/payments` | Payments | hidden | fan-side page; the Manager is creator-only |

### `/settings/payments/history` · Payment history · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/payments/history` | Payment history | hidden | fan-side page; the Manager is creator-only |

### `/settings/payments/subscriptions` · Subscription billing · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/payments/subscriptions` | Subscription billing | hidden | fan-side page; the Manager is creator-only |

### `/settings/payments/wallet` · Payment wallet · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/payments/wallet` | Payment wallet | hidden | fan-side page; the Manager is creator-only |

### `/settings/payouts` · Payouts · hub

wired 1 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/payouts` | Payouts | wired |  |

### `/settings/payouts/earnings-and-payouts` · Earnings and payouts · read

wired 6 · greyed, lacks 2 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/payouts/earnings-and-payouts` | Earnings and payouts | wired |  |
| `/settings/payouts/earnings-and-payouts#payout-history` | Payout history | greyed (Lacks) | platform_lacks:payout_history |
| `/settings/payouts/earnings-and-payouts#payout-drawer` | Payout details | greyed (Lacks) | platform_lacks:payout_history |
| `/settings/payouts/earnings-and-payouts#source` | Earnings source filter | wired |  |
| `/settings/payouts/earnings-and-payouts#range` | Earnings date range | wired |  |
| `/settings/payouts/earnings-and-payouts#tiles` | Earnings by kind | wired |  |
| `/settings/payouts/earnings-and-payouts#chart` | Earnings chart | wired |  |
| `/settings/payouts/earnings-and-payouts#statement` | Earnings totals by month | wired |  |

### `/settings/payouts/earnings-and-payouts/list` · Earnings list · read

wired 4 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/payouts/earnings-and-payouts/list` | Earnings list | wired |  |
| `/settings/payouts/earnings-and-payouts/list#timeframe` | Earnings timeframe | wired |  |
| `/settings/payouts/earnings-and-payouts/list#type` | Earnings type | wired |  |
| `/settings/payouts/earnings-and-payouts/list#rows` | Earnings rows | wired |  |

### `/settings/payouts/history` · Payout history · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/payouts/history` | Payout history | greyed (Lacks) | platform_lacks:payout_history |

### `/settings/payouts/methods` · Payout methods · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/payouts/methods` | Payout methods | greyed (Lacks) | platform_lacks:payout_settings |

### `/settings/payouts/reports` · Payout reports · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/payouts/reports` | Payout reports | greyed (Lacks) | platform_lacks:payout_settings |

### `/settings/payouts/request` · Request payout · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/payouts/request` | Request payout | greyed (Lacks) | platform_lacks:payout_settings |

### `/settings/payouts/security` · Payout security · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/payouts/security` | Payout security | greyed (Lacks) | platform_lacks:payout_settings |

### `/settings/payouts/vat` · Tax · greyed

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/payouts/vat` | Tax | greyed (Lacks) | platform_lacks:payout_settings |

### `/settings/refer-a-friend` · Referrals · greyed

wired 0 · greyed, lacks 0 · greyed, not wired 1 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/refer-a-friend` | Referrals | greyed (Not wired, park relay) | no Relay route yet: referral earnings |

### `/settings/connect-management` · Agency connections · alias

wired 0 · greyed, lacks 1 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/connect-management` | Agency connections | greyed (Lacks) | platform_lacks:agency_connect |

### `/settings/manager` · Agency team · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/manager` | Agency team | hidden | agency-admin page; the Manager is scoped to one creator |

### `/settings/manager/roles/new` · New role · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/manager/roles/new` | New role | hidden | agency-admin page; the Manager is scoped to one creator |

### `/settings/manager/roles/{roleUuid}` · Role · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/manager/roles/{roleUuid}` | Role | hidden | agency-admin page; the Manager is scoped to one creator |

### `/settings/dashboard` · Agency dashboard · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/dashboard` | Agency dashboard | hidden | agency-admin page; the Manager is scoped to one creator |

### `/settings/leaderboard` · Chatter leaderboard · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/leaderboard` | Chatter leaderboard | hidden | agency-admin page; the Manager is scoped to one creator |

### `/settings/language` · Language · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/language` | Language | hidden | a preference of the platform's own website, not of the creator account |

### `/settings/help-and-support` · Help links · hidden

wired 0 · greyed, lacks 0 · greyed, not wired 0 · hidden 1

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/settings/help-and-support` | Help links | hidden | a preference of the platform's own website, not of the creator account |

### `/automations` · My Automations · tracer

wired 1 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/automations` | My Automations | wired |  |

### Manager nav, our own pages

wired 6 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `nav#/full-ai-chatter` | Full AI Chat | wired |  |
| `nav#/growth/auto-mass` | Auto Mass | wired |  |
| `nav#/growth/auto-post` | Auto Post | wired |  |
| `nav#/growth/auto-story` | Auto Story | wired |  |
| `nav#/growth/auto-funnel` | Auto Funnel | wired |  |
| `nav#/growth/gen-info` | Gen-Info | wired |  |

### Shell

wired 3 · greyed, lacks 0 · greyed, not wired 0 · hidden 0

| Id | Label | Status | Reason |
| --- | --- | --- | --- |
| `shell#creator` | Creator picker | wired |  |
| `shell#retry` | Retry | wired |  |
| `shell#manage-creators` | Manage creators | wired |  |

## Not yet

Every Not wired control, grouped by what unparks it.

### `writes`: later writes planning run (20)

| Id | Page | Label | Reason |
| --- | --- | --- | --- |
| `nav#/create` | `nav` | New post | read-only for now |
| `nav#/create/story` | `nav` | New story | read-only for now |
| `nav#/post/{postUuid}/edit` | `nav` | Edit post | read-only for now |
| `nav#/messages/new` | `nav` | New mass message | read-only for now |
| `nav#/checkout/links/new` | `nav` | New checkout link | read-only for now |
| `/myprofile/edit/profile-info#save` | `/myprofile/edit/profile-info` | Save profile info | read-only for now |
| `/settings/account/info#save` | `/settings/account/info` | Save account info | read-only for now |
| `/messages?chat={chatUuid}#ppv-price` | `/messages?chat={chatUuid}` | PPV price | read-only for now |
| `/messages?chat={chatUuid}#notes` | `/messages?chat={chatUuid}` | Fan notes | read-only for now |
| `/messages?chat={chatUuid}#nickname` | `/messages?chat={chatUuid}` | Nickname | read-only for now |
| `/mass-messages#send` | `/mass-messages` | Mass send | read-only for now |
| `/queue/{isoDay}#edit` | `/queue/{isoDay}` | Edit scheduled item | read-only for now |
| `/queue/{isoDay}#delete` | `/queue/{isoDay}` | Delete scheduled item | read-only for now |
| `/vault#delete` | `/vault` | Delete media | read-only for now |
| `/vault#ai-folders-apply` | `/vault` | Create AI folders as Platform folders | read-only for now |
| `/settings/account#name` | `/settings/account` | Edit display name | read-only for now |
| `/settings/account#handle` | `/settings/account` | Edit handle | read-only for now |
| `/settings/account#avatar` | `/settings/account` | Change avatar | read-only for now |
| `/tracking-links#create` | `/tracking-links` | Create tracking link | read-only for now |
| `/tracking-links#edit` | `/tracking-links` | Edit tracking link | read-only for now |

### `relay`: a Relay read not landed yet (named in the reason) (16)

| Id | Page | Label | Reason |
| --- | --- | --- | --- |
| `nav#/post/{postUuid}` | `nav` | Post | no Relay route yet: posts |
| `nav#/post/{postUuid}/tips` | `nav` | Post tips | no Relay route yet: post tips |
| `nav#/story/{storyUuid}` | `nav` | Story | no Relay route yet: stories |
| `nav#/media-links` | `nav` | Media links | no Relay route yet: media links |
| `nav#/settings/creator/automated-messages` | `nav` | Automated messages | no Relay route yet: automated messages; Fanvue's own automated messages may send alongside our welcome automation |
| `nav#/settings/creator/automated-messages/{automatedMessage}` | `nav` | Automated message | no Relay route yet: automated messages; Fanvue's own automated messages may send alongside our welcome automation |
| `nav#/account-health` | `nav` | Account health | no Relay route yet: account health |
| `nav#/promotions` | `nav` | Promotions | no Relay route yet: promotions |
| `nav#/creator-promotions` | `nav` | Price and promotions | no Relay route yet: promotions |
| `nav#/checkout/links` | `nav` | Checkout links | no Relay route yet: checkout links |
| `nav#/settings/privacy-and-safety/blocked-users` | `nav` | Blocked fans | no Relay route yet: blocks |
| `nav#/settings/creator/subscription-and-promotions` | `nav` | Subscription price | no Relay route yet: subscription price |
| `nav#/settings/creator/experience-actions` | `nav` | Experience pricing | no Relay route yet: experiences |
| `nav#/settings/refer-a-friend` | `nav` | Referrals | no Relay route yet: referral earnings |
| `/{username}#posts` | `/{username}` | Posts tab | no Relay route yet: posts |
| `/{username}#media` | `/{username}` | Media tab | no Relay route yet: posts |
