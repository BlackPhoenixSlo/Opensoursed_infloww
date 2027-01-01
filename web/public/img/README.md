# Product shots

## 2026-10-23: demo-agency shots (landing set refreshed 2027-01-01)

161 files: 23 screens x 7 sizes, named `<screen>.webp`
(1280x800), `-640` (640x400), `-phone` (390x844), `-phone-780` (780x1688),
`-phone-1170` (1170x2532, the phone shot at 3x), `-combo` (1440x900, the phone
shot at ~24% width over the desktop shot's bottom-right, 5px dark ring,
rounded corners, soft shadow, solid page background) and `-combo-720`
(720x450). All screens were regenerated on 2027-01-01 from `public/main`
(clock anchor 2026-12-31 22:40 UTC).

**Method.** `scripts/demo-shots/run.sh` (see its README) starts a throwaway
localhost stack: the relay on a temp SQLite database seeded with a synthetic
agency, `next dev`, and headless Chromium (Playwright,
1280x800 desktop at scale 2 and 390x844 phone at scale 3, light mode, the owner signed in;
the dashboard shot signs in as manager Jordan Lee so My shifts is filled,
and the Messages Pro desktop shots use a 1600x1000 viewport so the thread
fits 8 or more bubbles). Each combo keeps the phone clear of the shot's key figure
(dashboard total, creator-reports total, the thread's last bubble).
Every shot also checks that the app font, Suisse Int'l (WebS, next/font/local, 400/500/700),
loaded and painted the text. OnlyFans reads are answered from the same dataset by request fixtures; the
browser and server cannot reach the internet. The page clock is pinned to
2026-12-31 22:40 UTC. Each shot waits for its data and fails on loading rows,
`$0.00` or "No creators". Encoded with `cwebp -q 80 -m 6 -sharp_yuv`, resized
with ImageMagick Lanczos.

**Dataset.** Agency "Northstar Studio": 20 creators earning $1,005,197 gross
this month (top $180,006), 12 employees (owner, 2 managers,
9 chatters) with shifts and 435 clock events, 2,600 fans on 18,703
subscriptions, 44,295 sales over the 35 days to the anchor, 143,671
messages, 14 scripts, 8 vault folders, auto posts, 47 tracking links, smart
messages, 12 S4S partners and roles. Seeded from a fixed seed, so a
re-run on the same anchor gives the same figures.

**Privacy.** All data is synthetic: names, handles, ids, amounts and messages
are generated. Portraits come from pravatar.cc (CC0); photo media from
picsum.photos (Unsplash License). No real account, fan or session was used.

| File | Pixels | Bytes | Shows | Suggested alt |
|---|---|---|---|---|
| `dashboard.webp` | 1280x800 | 46,580 | Dashboard signed in as manager Jordan Lee, This month, gross: $1,005,197 total earnings (whole dollars), the earning kinds, My shifts (Dec 31 – Jan 2), Employee sales chart | Inflowwww dashboard showing $1,005,197 in creator earnings this month |
| `dashboard-640.webp` | 640x400 | 16,458 | Same, half size | (same as above) |
| `dashboard-phone.webp` | 390x844 | 19,286 | Phone (390x844 viewport @3x, downsized) | Inflowwww dashboard showing $1,005,197 in creator earnings this month |
| `dashboard-phone-780.webp` | 780x1688 | 45,930 | Phone, 2x | (same as above) |
| `dashboard-phone-1170.webp` | 1170x2532 | 66,764 | Phone, 3x | (same as above) |
| `dashboard-combo.webp` | 1440x900 | 63,870 | Desktop with the phone shot over its bottom-right | Inflowwww dashboard showing $1,005,197 in creator earnings this month |
| `dashboard-combo-720.webp` | 720x450 | 23,704 | Combo, half size | (same as above) |
| `dashboard-kpis.webp` | 1280x800 | 83,558 | Dashboard scrolled to Per-model KPIs: 20 model cards, each with total revenue incl. pending, PPV/post/tip/sub/rebill/other chips, fans, new subs, LTV, ARPU, messages, PPVs sold (top: Ava Monroe $180,006) | Per-model KPI cards for 20 creators, led by $180,006 in revenue |
| `dashboard-kpis-640.webp` | 640x400 | 29,032 | Same, half size | (same as above) |
| `dashboard-kpis-phone.webp` | 390x844 | 29,266 | Phone (390x844 viewport @3x, downsized) | Per-model KPI cards for 20 creators, led by $180,006 in revenue |
| `dashboard-kpis-phone-780.webp` | 780x1688 | 75,022 | Phone, 2x | (same as above) |
| `dashboard-kpis-phone-1170.webp` | 1170x2532 | 126,742 | Phone, 3x | (same as above) |
| `dashboard-kpis-combo.webp` | 1440x900 | 98,484 | Desktop with the phone shot over its bottom-right | Per-model KPI cards for 20 creators, led by $180,006 in revenue |
| `dashboard-kpis-combo-720.webp` | 720x450 | 34,700 | Combo, half size | (same as above) |
| `messages-pro.webp` | 1280x800 | 50,228 | Messages Pro (1600x1000 viewport, downsized): Ava's chats with spend chips, Split Inbox badges and an open thread with a paid $45 PPV, a $50 tip, a beach photo, a 1:35 video and script search; phone: the All Models chat list | Messages Pro inbox with a fan thread showing a paid PPV and a $50 tip |
| `messages-pro-640.webp` | 640x400 | 17,982 | Same, half size | (same as above) |
| `messages-pro-phone.webp` | 390x844 | 22,694 | Phone (390x844 viewport @3x, downsized) | Messages Pro All Models chat list on a phone |
| `messages-pro-phone-780.webp` | 780x1688 | 51,478 | Phone, 2x | (same as above) |
| `messages-pro-phone-1170.webp` | 1170x2532 | 79,776 | Phone, 3x | (same as above) |
| `messages-pro-combo.webp` | 1440x900 | 68,990 | Desktop with the phone shot over its bottom-right | Messages Pro: a list of fan chats with unread marks and spend badges |
| `messages-pro-combo-720.webp` | 720x450 | 25,402 | Combo, half size | (same as above) |
| `messages-pro-thread.webp` | 1280x800 | 60,112 | Messages Pro thread (1600x1000 viewport, downsized) with the Fan insights column: $7,255.20 net total spend, PPV and tip totals, purchases over time | A fan chat in Messages Pro with Fan insights showing $7,255.20 total spend |
| `messages-pro-thread-640.webp` | 640x400 | 21,744 | Same, half size | (same as above) |
| `messages-pro-thread-phone.webp` | 390x844 | 24,242 | Phone (390x844 viewport @3x, downsized) | A fan chat in Messages Pro on a phone: a $50 tip, a photo and a 1:35 video |
| `messages-pro-thread-phone-780.webp` | 780x1688 | 57,562 | Phone, 2x | (same as above) |
| `messages-pro-thread-phone-1170.webp` | 1170x2532 | 94,584 | Phone, 3x | (same as above) |
| `messages-pro-thread-combo.webp` | 1440x900 | 79,220 | Desktop with the phone shot over its bottom-right | A fan chat in Messages Pro: a $50 tip, a photo and a 1:35 video |
| `messages-pro-thread-combo-720.webp` | 720x450 | 28,686 | Combo, half size | (same as above) |
| `creators.webp` | 1280x800 | 60,914 | Manage creators, page 1 of 2: 10 of the 20 connected OnlyFans creators with nicknames, accounts and assigned employees | Manage creators list of connected OnlyFans creators |
| `creators-640.webp` | 640x400 | 23,704 | Same, half size | (same as above) |
| `creators-phone.webp` | 390x844 | 20,272 | Phone (390x844 viewport @3x, downsized) | Manage creators list of connected OnlyFans creators |
| `creators-phone-780.webp` | 780x1688 | 46,146 | Phone, 2x | (same as above) |
| `creators-phone-1170.webp` | 1170x2532 | 74,550 | Phone, 3x | (same as above) |
| `creators-combo.webp` | 1440x900 | 75,058 | Desktop with the phone shot over its bottom-right | Manage creators list of connected OnlyFans creators |
| `creators-combo-720.webp` | 720x450 | 29,110 | Combo, half size | (same as above) |
| `creator-reports.webp` | 1280x800 | 54,012 | Creator reports (Dec 2–31, 2026): $783,210 net earnings summary (subscriptions, posts, messages, tips, referrals) with change badges and daily earnings trend | Creator reports showing $783,210 net earnings and a daily trend |
| `creator-reports-640.webp` | 640x400 | 21,484 | Same, half size | (same as above) |
| `creator-reports-phone.webp` | 390x844 | 22,032 | Phone (390x844 viewport @3x, downsized) | Creator reports showing $783,210 net earnings and a daily trend |
| `creator-reports-phone-780.webp` | 780x1688 | 51,184 | Phone, 2x | (same as above) |
| `creator-reports-phone-1170.webp` | 1170x2532 | 81,138 | Phone, 3x | (same as above) |
| `creator-reports-combo.webp` | 1440x900 | 71,094 | Desktop with the phone shot over its bottom-right | Creator reports showing $783,210 net earnings and a daily trend |
| `creator-reports-combo-720.webp` | 720x450 | 28,840 | Combo, half size | (same as above) |
| `creator-reports-table.webp` | 1280x800 | 46,824 | Creator reports scrolled to the Creator statistics table, gross: header row and 13 of the 20 creators with subscription, tip and message earnings (whole dollars: Ava $19,700 subs, $37,265 tips, $106,350 messages) | Creator statistics table with subscription, tip and message earnings per creator |
| `creator-reports-table-640.webp` | 640x400 | 16,160 | Same, half size | (same as above) |
| `creator-reports-table-phone.webp` | 390x844 | 15,458 | Phone (390x844 viewport @3x, downsized) | Creator statistics table with subscription, tip and message earnings per creator |
| `creator-reports-table-phone-780.webp` | 780x1688 | 37,768 | Phone, 2x | (same as above) |
| `creator-reports-table-phone-1170.webp` | 1170x2532 | 61,086 | Phone, 3x | (same as above) |
| `creator-reports-table-combo.webp` | 1440x900 | 62,296 | Desktop with the phone shot over its bottom-right | Creator statistics table with subscription, tip and message earnings per creator |
| `creator-reports-table-combo-720.webp` | 720x450 | 22,014 | Combo, half size | (same as above) |
| `employee-reports.webp` | 1280x800 | 51,470 | Employee reports: employee sales over 30 days and the sales ranking | Employee reports chart of chatter sales over the last 30 days |
| `employee-reports-640.webp` | 640x400 | 17,212 | Same, half size | (same as above) |
| `employee-reports-phone.webp` | 390x844 | 20,902 | Phone (390x844 viewport @3x, downsized) | Employee reports chart of chatter sales over the last 30 days |
| `employee-reports-phone-780.webp` | 780x1688 | 50,592 | Phone, 2x | (same as above) |
| `employee-reports-phone-1170.webp` | 1170x2532 | 87,254 | Phone, 3x | (same as above) |
| `employee-reports-combo.webp` | 1440x900 | 66,334 | Desktop with the phone shot over its bottom-right | Employee reports chart of chatter sales over the last 30 days |
| `employee-reports-combo-720.webp` | 720x450 | 23,230 | Combo, half size | (same as above) |
| `sales-records.webp` | 1280x800 | 63,846 | Sales records: the latest sales with employee, creator, fan, earnings and Reassign | Sales records table listing each sale with its chatter and creator |
| `sales-records-640.webp` | 640x400 | 23,050 | Same, half size | (same as above) |
| `sales-records-phone.webp` | 390x844 | 23,770 | Phone (390x844 viewport @3x, downsized) | Sales records table listing each sale with its chatter and creator |
| `sales-records-phone-780.webp` | 780x1688 | 55,282 | Phone, 2x | (same as above) |
| `sales-records-phone-1170.webp` | 1170x2532 | 93,614 | Phone, 3x | (same as above) |
| `sales-records-combo.webp` | 1440x900 | 84,372 | Desktop with the phone shot over its bottom-right | Sales records table listing each sale with its chatter and creator |
| `sales-records-combo-720.webp` | 720x450 | 30,696 | Combo, half size | (same as above) |
| `message-dashboard.webp` | 1280x800 | 48,026 | Message dashboard: direct messages sent by chatters with creator, message and Unsend | Message dashboard listing chatters' sent messages |
| `message-dashboard-640.webp` | 640x400 | 18,290 | Same, half size | (same as above) |
| `message-dashboard-phone.webp` | 390x844 | 18,478 | Phone (390x844 viewport @3x, downsized) | Message dashboard listing chatters' sent messages |
| `message-dashboard-phone-780.webp` | 780x1688 | 41,612 | Phone, 2x | (same as above) |
| `message-dashboard-phone-1170.webp` | 1170x2532 | 65,658 | Phone, 3x | (same as above) |
| `message-dashboard-combo.webp` | 1440x900 | 62,208 | Desktop with the phone shot over its bottom-right | Message dashboard listing chatters' sent messages |
| `message-dashboard-combo-720.webp` | 720x450 | 23,418 | Combo, half size | (same as above) |
| `fan-reports.webp` | 1280x800 | 50,038 | Fan reports: new fans and renewals over 30 days per creator | Fan reports chart of new fans and renewals |
| `fan-reports-640.webp` | 640x400 | 19,692 | Same, half size | (same as above) |
| `fan-reports-phone.webp` | 390x844 | 19,626 | Phone (390x844 viewport @3x, downsized) | Fan reports chart of new fans and renewals |
| `fan-reports-phone-780.webp` | 780x1688 | 47,074 | Phone, 2x | (same as above) |
| `fan-reports-phone-1170.webp` | 1170x2532 | 78,218 | Phone, 3x | (same as above) |
| `fan-reports-combo.webp` | 1440x900 | 67,284 | Desktop with the phone shot over its bottom-right | Fan reports chart of new fans and renewals |
| `fan-reports-combo-720.webp` | 720x450 | 26,622 | Combo, half size | (same as above) |
| `vault-pro.webp` | 1280x800 | 89,650 | Vault Pro: folders with counts (Beach day, Gym & fitness, Travel ...) and the media grid | Vault Pro media library with folders and photo thumbnails |
| `vault-pro-640.webp` | 640x400 | 32,560 | Same, half size | (same as above) |
| `vault-pro-phone.webp` | 390x844 | 29,090 | Phone (390x844 viewport @3x, downsized) | Vault Pro media library with folders and photo thumbnails |
| `vault-pro-phone-780.webp` | 780x1688 | 72,484 | Phone, 2x | (same as above) |
| `vault-pro-phone-1170.webp` | 1170x2532 | 126,040 | Phone, 3x | (same as above) |
| `vault-pro-combo.webp` | 1440x900 | 97,648 | Desktop with the phone shot over its bottom-right | Vault Pro media library with folders and photo thumbnails |
| `vault-pro-combo-720.webp` | 720x450 | 36,394 | Combo, half size | (same as above) |
| `scripts.webp` | 1280x800 | 56,228 | Scripts: script tags and sequences (Holiday special, Gym selfie lead-in, Bundle offer ...) with prices | Scripts library with message sequences and PPV prices |
| `scripts-640.webp` | 640x400 | 21,348 | Same, half size | (same as above) |
| `scripts-phone.webp` | 390x844 | 20,194 | Phone (390x844 viewport @3x, downsized) | Scripts library with message sequences and PPV prices |
| `scripts-phone-780.webp` | 780x1688 | 49,544 | Phone, 2x | (same as above) |
| `scripts-phone-1170.webp` | 1170x2532 | 83,710 | Phone, 3x | (same as above) |
| `scripts-combo.webp` | 1440x900 | 74,460 | Desktop with the phone shot over its bottom-right | Scripts library with message sequences and PPV prices |
| `scripts-combo-720.webp` | 720x450 | 28,644 | Combo, half size | (same as above) |
| `smart-messages.webp` | 1280x800 | 47,272 | Smart Messages: active automated messages (nudge, welcome, purchase follow-up, expiry, birthday) | Smart Messages list of active automated messages |
| `smart-messages-640.webp` | 640x400 | 17,238 | Same, half size | (same as above) |
| `smart-messages-phone.webp` | 390x844 | 21,626 | Phone (390x844 viewport @3x, downsized) | Smart Messages list of active automated messages |
| `smart-messages-phone-780.webp` | 780x1688 | 48,880 | Phone, 2x | (same as above) |
| `smart-messages-phone-1170.webp` | 1170x2532 | 80,450 | Phone, 3x | (same as above) |
| `smart-messages-combo.webp` | 1440x900 | 68,784 | Desktop with the phone shot over its bottom-right | Smart Messages list of active automated messages |
| `smart-messages-combo-720.webp` | 720x450 | 25,684 | Combo, half size | (same as above) |
| `auto-post.webp` | 1280x800 | 50,348 | Auto Post: five scheduled posts with schedules, next runs and one paused | Auto Post list of scheduled posts with their next run |
| `auto-post-640.webp` | 640x400 | 18,252 | Same, half size | (same as above) |
| `auto-post-phone.webp` | 390x844 | 17,594 | Phone (390x844 viewport @3x, downsized) | Auto Post list of scheduled posts with their next run |
| `auto-post-phone-780.webp` | 780x1688 | 44,990 | Phone, 2x | (same as above) |
| `auto-post-phone-1170.webp` | 1170x2532 | 70,836 | Phone, 3x | (same as above) |
| `auto-post-combo.webp` | 1440x900 | 66,576 | Desktop with the phone shot over its bottom-right | Auto Post list of scheduled posts with their next run |
| `auto-post-combo-720.webp` | 720x450 | 24,932 | Combo, half size | (same as above) |
| `auto-follow.webp` | 1280x800 | 48,672 | Auto-follow: total follows per creator, today, yesterday, 7 and 30 days | Auto-follow stats per creator |
| `auto-follow-640.webp` | 640x400 | 17,988 | Same, half size | (same as above) |
| `auto-follow-phone.webp` | 390x844 | 23,906 | Phone (390x844 viewport @3x, downsized) | Auto-follow stats per creator |
| `auto-follow-phone-780.webp` | 780x1688 | 56,906 | Phone, 2x | (same as above) |
| `auto-follow-phone-1170.webp` | 1170x2532 | 93,394 | Phone, 3x | (same as above) |
| `auto-follow-combo.webp` | 1440x900 | 67,866 | Desktop with the phone shot over its bottom-right | Auto-follow stats per creator |
| `auto-follow-combo-720.webp` | 720x450 | 25,852 | Combo, half size | (same as above) |
| `tracking-links.webp` | 1280x800 | 60,714 | Tracking links: links with clicks, subscribers and conversion (phone: clicks, subscribers and earnings) | Tracking links with clicks and subscribers per link |
| `tracking-links-640.webp` | 640x400 | 23,668 | Same, half size | (same as above) |
| `tracking-links-phone.webp` | 390x844 | 24,656 | Phone (390x844 viewport @3x, downsized) | Tracking links with clicks and subscribers per link |
| `tracking-links-phone-780.webp` | 780x1688 | 59,742 | Phone, 2x | (same as above) |
| `tracking-links-phone-1170.webp` | 1170x2532 | 103,514 | Phone, 3x | (same as above) |
| `tracking-links-combo.webp` | 1440x900 | 83,392 | Desktop with the phone shot over its bottom-right | Tracking links with clicks and subscribers per link |
| `tracking-links-combo-720.webp` | 720x450 | 31,134 | Combo, half size | (same as above) |
| `employees.webp` | 1280x800 | 52,726 | Manage employees for Northstar Studio: 11 active people with roles and assigned creators | Manage employees list with roles and assigned creators |
| `employees-640.webp` | 640x400 | 19,300 | Same, half size | (same as above) |
| `employees-phone.webp` | 390x844 | 20,932 | Phone (390x844 viewport @3x, downsized) | Manage employees list with roles and assigned creators |
| `employees-phone-780.webp` | 780x1688 | 47,392 | Phone, 2x | (same as above) |
| `employees-phone-1170.webp` | 1170x2532 | 78,342 | Phone, 3x | (same as above) |
| `employees-combo.webp` | 1440x900 | 68,630 | Desktop with the phone shot over its bottom-right | Manage employees list with roles and assigned creators |
| `employees-combo-720.webp` | 720x450 | 26,136 | Combo, half size | (same as above) |
| `shifts.webp` | 1280x800 | 73,116 | Shift schedule: a week of chatter shifts per creator | Weekly shift schedule of chatters per creator |
| `shifts-640.webp` | 640x400 | 26,764 | Same, half size | (same as above) |
| `shifts-phone.webp` | 390x844 | 25,658 | Phone (390x844 viewport @3x, downsized) | Weekly shift schedule of chatters per creator |
| `shifts-phone-780.webp` | 780x1688 | 60,606 | Phone, 2x | (same as above) |
| `shifts-phone-1170.webp` | 1170x2532 | 95,286 | Phone, 3x | (same as above) |
| `shifts-combo.webp` | 1440x900 | 91,522 | Desktop with the phone shot over its bottom-right | Weekly shift schedule of chatters per creator |
| `shifts-combo-720.webp` | 720x450 | 34,190 | Combo, half size | (same as above) |
| `roles.webp` | 1280x800 | 48,658 | Role Settings: Owner, Admin, Team Leader, Chatter, Creator, Manager, VA | Role settings listing the team roles |
| `roles-640.webp` | 640x400 | 17,570 | Same, half size | (same as above) |
| `roles-phone.webp` | 390x844 | 17,070 | Phone (390x844 viewport @3x, downsized) | Role settings listing the team roles |
| `roles-phone-780.webp` | 780x1688 | 41,658 | Phone, 2x | (same as above) |
| `roles-phone-1170.webp` | 1170x2532 | 65,240 | Phone, 3x | (same as above) |
| `roles-combo.webp` | 1440x900 | 58,926 | Desktop with the phone shot over its bottom-right | Role settings listing the team roles |
| `roles-combo-720.webp` | 720x450 | 21,930 | Combo, half size | (same as above) |
| `share-for-share.webp` | 1280x800 | 60,080 | Share for Share, Discover creators: partner creators with daily limits and pitches | Share for Share partner discovery list |
| `share-for-share-640.webp` | 640x400 | 21,992 | Same, half size | (same as above) |
| `share-for-share-phone.webp` | 390x844 | 21,734 | Phone (390x844 viewport @3x, downsized) | Share for Share partner discovery list |
| `share-for-share-phone-780.webp` | 780x1688 | 54,558 | Phone, 2x | (same as above) |
| `share-for-share-phone-1170.webp` | 1170x2532 | 96,218 | Phone, 3x | (same as above) |
| `share-for-share-combo.webp` | 1440x900 | 71,770 | Desktop with the phone shot over its bottom-right | Share for Share partner discovery list |
| `share-for-share-combo-720.webp` | 720x450 | 26,736 | Combo, half size | (same as above) |
| `of-manager.webp` | 1280x800 | 41,614 | OF Manager home for Ava: compose box, story, and a feed post | OF Manager showing a creator's OnlyFans home feed |
| `of-manager-640.webp` | 640x400 | 16,106 | Same, half size | (same as above) |
| `of-manager-phone.webp` | 390x844 | 17,314 | Phone (390x844 viewport @3x, downsized) | OF Manager showing a creator's OnlyFans home feed |
| `of-manager-phone-780.webp` | 780x1688 | 40,554 | Phone, 2x | (same as above) |
| `of-manager-phone-1170.webp` | 1170x2532 | 66,446 | Phone, 3x | (same as above) |
| `of-manager-combo.webp` | 1440x900 | 55,856 | Desktop with the phone shot over its bottom-right | OF Manager showing a creator's OnlyFans home feed |
| `of-manager-combo-720.webp` | 720x450 | 22,880 | Combo, half size | (same as above) |
| `login.webp` | 1280x800 | 33,886 | Sign-in page (dark by design) | Inflowwww sign-in page |
| `login-640.webp` | 640x400 | 11,018 | Same, half size | (same as above) |
| `login-phone.webp` | 390x844 | 27,328 | Phone (390x844 viewport @3x, downsized) | Inflowwww sign-in page |
| `login-phone-780.webp` | 780x1688 | 66,428 | Phone, 2x | (same as above) |
| `login-phone-1170.webp` | 1170x2532 | 108,626 | Phone, 3x | (same as above) |
| `login-combo.webp` | 1440x900 | 59,154 | Desktop with the phone shot over its bottom-right | Inflowwww sign-in page |
| `login-combo-720.webp` | 720x450 | 19,194 | Combo, half size | (same as above) |

Use the combo for a hero or feature card: below 640 px (Tailwind `sm`) the site
shows the phone shot alone in its place, because the combo shrinks to unreadable
there. Use the desktop pair (`srcset` 640w / 1280w) for wide columns, and the
phone pair (1x / 2x) for a phone shot at every width.

## Usage

Combo, with the phone shot below 640 px (`combo` shortcode in
`eleventy.config.js`; `shot` uses it for every `-combo.webp`). Its alt has to be
true for both pictures. `phone` names another screen's phone shot, `priority`
marks the LCP image:

```njk
{% combo "dashboard-combo.webp", "Inflowwww dashboard showing $1,005,197 in creator earnings this month", { sizes: "(min-width: 1088px) 1024px, 100vw", priority: true } %}
```

Desktop shot (pick `sizes` to match the layout column):

```html
<img
  src="/img/dashboard.webp"
  srcset="/img/dashboard-640.webp 640w, /img/dashboard.webp 1280w"
  sizes="(min-width: 1280px) 1280px, 100vw"
  width="1280" height="800"
  alt="Inflowwww dashboard with the creator earnings overview"
  loading="lazy" decoding="async">
```

Phone shot (1x / 2x):

```html
<img
  src="/img/messages-pro-thread-phone.webp"
  srcset="/img/messages-pro-thread-phone.webp 1x, /img/messages-pro-thread-phone-780.webp 2x"
  width="390" height="844"
  alt="Messages Pro chat list on a phone"
  loading="lazy" decoding="async">
```

All files are WebP only; every current browser supports it, so no fallback
format is needed.
