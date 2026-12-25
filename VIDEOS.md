# Videos — what to record once the UI settles

All videos are recorded on the live demo: **https://demo.inflowwww.com**, login `demodemo` / `demodemo`.
The demo has 20 creators, about $400k over 30 days, a sale about every minute, fans writing in, and the AI chatter and automations running.
Seed facts: `docs/spec/demo-stack.md`, `demo/README.md`.

Two kinds of video: the **series** (§2–3, long walk-throughs) and the **how-tos** (§6, 30–90 s, one task each, separate from the series).

Each card below says which screen to start on, what has to be on screen, and what to say. Exact clicks are left as *fill in at freeze*, because the UI is still changing and click paths would go stale.

---

## 1. Before you press record

- [ ] **UI freeze:** UI changes are done, `deploy-all` has run, and the demo matches `main`.
- [ ] **Stop the nightly reset:** run `systemctl stop demo-reset.timer` on the demo box, and start it again afterwards. The reset runs at 04:00 UTC and would wipe the data mid-take.
- [ ] **AI replies:** the daily AI cap is fresh. Record videos 2 and 4 first. Once the cap is spent, replies switch to canned text.
- [ ] **Videos that move:** demo vault videos must show visible motion before video 3 is recorded. See §5, item 1.
- [ ] **Clear the tips:** dismiss every first-visit tip once (Vault Pro shows a "Click + Add media…" tip with a "Got it" button).
- [ ] **Browser:** clean profile, 1440×900 at 100% zoom, no bookmarks bar, no notifications. Phone takes use 390×844.
- [ ] **Dry run:** walk every card once on the demo and save a screenshot per card in `slop/evidence/<date>-video-dryrun/`.
- [ ] **Prices:** re-check Infloww's pricing page the same day (video 9) and show the date on screen.
- [ ] **Screen content:** only demo creators (Ava, Luna, Mia…) are on screen. No real fans, real tabs or real email.

## 2. The series

| # | Video | Length | Who it's for |
|---|---|---|---|
| 0 | **A day in an agency**: the hero cut, made from the best takes of videos 1–9 | 60–90 s | landing page, socials |
| 1 | Tour of the app | 3 min | first-time visitor |
| 2 | Messages Pro: replying and selling | 5 min | chatters |
| 3 | Vault Pro and hover previews | 2 min | chatters, managers |
| 4 | Smart Messages and the AI chatter | 4 min | owners |
| 5 | Scripts, tracking links, auto-follow | 3 min | managers |
| 6 | Analytics and CSV export | 4 min | owners |
| 7 | Employees, shifts, clock-in, roles, audit | 4 min | owners, managers |
| 8 | Notifications and quick reply | 2 min | chatters |
| 9 | Free vs $40–$500 per creator | 2 min | owners comparing tools |
| later | Install it on your own server | 5 min | technical owners. The demo locks sign-up and add-creator, so record this on a fresh install. |

Record 1–9 first, then cut 0 from them.

## 3. Cards

Every card uses the same fields:
- **Start:** the URL to open.
- **Show:** what must appear on screen, in order.
- **Say:** the line to say.
- **Don't show:** screens to stay away from.
- **Proof shot:** the one frame that backs the claim.
- **Done when:** the end state on screen.

### 0 · A day in an agency (hero, 60–90 s)
- **Show:**
  1. The Dashboard total ticks up as a sale lands.
  2. A fan DM arrives in Messages Pro.
  3. Hover a vault video, see inside it, and send it as a paid message.
  4. A Smart Message fires in its run history.
  5. Who is clocked in right now.
  6. The same inbox on a phone.
  7. End card: "Free. Your server. Your data."
- **Say:** "Everything an agency runs on, open source, on your own server."
- **Done when:** the end card is up with demo.inflowwww.com and the login.

### 1 · Tour (3 min)
- **Start:** `/login`, which is already filled in.
- **Show:** the Dashboard (earnings, My shifts, who is clocked in), then the sidebar: Messages Pro, Vault Pro, Growth, Analytics, Creators, Employees, Settings. End with the bell and a live toast.
- **Say:** "Twenty creators, sales coming in live. Here's where everything lives."
- **Don't show:** Fansly Manager, Help center, OF Manager Queue/Collections.
- **Proof shot:** the Dashboard total moving between two frames.

### 2 · Messages Pro (5 min)
- **Start:** `/messages-pro`.
- **Show:**
  1. Fan List with filters and the **Owe reply** chip.
  2. Open a thread while a live DM arrives.
  3. Copilot gives 3 suggested replies; pick one.
  4. In the composer: emoji/GIF, the PPV price row, **+5/+15/+60 min send-at**.
  5. The vault picker: hover a video, add it, set a price, send.
  6. The fan drawer and insights (spend, sales).
  7. **Alt+T** translation.
  8. Group chat (up to 8 threads).
  9. Pop-out window.
- **Say:** "One inbox for every creator. AI drafts, you decide."
- **Don't show:** controls marked *not wired* in `docs/messages-pro-parity.md`.
- **Proof shot:** the paid message sent and showing as locked in the thread.

### 3 · Vault Pro and hover previews (2 min)
- **Start:** `/growth/vault-pro`.
- **Show:**
  1. Folders (Beach day, Gym & fitness…) with photo and video counts.
  2. Rest the pointer on a video tile for half a second: it plays a preview strip.
  3. Brush quickly across 20 tiles: nothing loads.
  4. Click a tile to play and seek.
  5. The same hover inside the chat vault picker and in fan insights → Sales.
- **Say:** "See what's in a video before you send it, without opening it."
- **Proof shot:** before and after the dwell on one tile (see §4).
- **Needs:** §5, item 1.

### 4 · Smart Messages and AI chatter (4 min)
- **Start:** `/growth/smart-messages`.
- **Show:**
  1. The five rules that are on (welcome, purchase follow-up, expiry, expired, resubscribe).
  2. 12 h of run history.
  3. Open one rule.
  4. My AI Chatter: it answers a fan nobody had replied to. Show it in the thread.
- **Say:** "Set it once; it works every fan, every creator, all night."
- **Don't show:** Auto Story / Auto Mass / Auto Funnel. They have no seeded rules, so they'd be empty.
- **Proof shot:** a run-history row next to the message it sent.

### 5 · Scripts, tracking links, auto-follow (3 min)
- **Start:** `/growth/scripts`, then `/growth/tracking-links`, then `/growth/auto-follow`.
- **Show:** the script library with prices; tracking links with their numbers; auto-follow switched on.
- **Don't show:** Profile promotion, Free trial links, Share for Share in this card. They are wired (pages + relay routes; how-tos H22, H26, H66, H68) but need a live check on the demo before they go in a series video.

### 6 · Analytics (4 min)
- **Start:** `/analytics/creator-reports`.
- **Show:**
  1. Creator reports, Overview and Performance.
  2. Employee reports and the chatter leaderboard.
  3. Sales records with filters, then CSV export.
  4. Fan reports.
  5. Message dashboard.
- **Say:** "Who earned what, which chatter sold it, exported in one click."
- **Don't show:** the Creator-tag filter in Sales records (disabled).
- **Proof shot:** the opened CSV matches the on-screen total.

### 7 · Team (4 min)
- **Start:** `/employees`.
- **Show:**
  1. 12 employees and the org chart.
  2. `/employees/shifts`: the week calendar; create a repeating shift.
  3. Clock in from the top bar.
  4. The hours show up in Employee reports.
  5. `/settings/roles`: per-page permissions.
  6. `/settings/audit`: the audit log.
- **Don't show:** employee Delete (disabled); Settings → Billing, Upload picture, Change password (not wired or locked).

### 8 · Notifications (2 min)
- **Start:** any page, with the bell visible.
- **Show:**
  1. A live toast.
  2. The bell badge.
  3. `/notifications` tabs (Purchases, Tips…).
  4. Reply to a fan straight from a notification.
  5. Notification settings: OS ping and the money rail.

### 9 · Free vs paid (2 min)
- **Start:** `inflowwww.com/openinflowwww-vs-infloww/` (comparison page).
- **Show:** Infloww's pricing page with today's date, then our MIT licence and the `docker compose up` quick start.
- **Say:** "Forty creators: $1,600 to $20,000 a month there. Free here. You pay for your server and your AI key."
- **Must include:** the comparison page's own "we lose" rows (uptime, support). Honesty sells.

## 4. Where we beat Infloww (what to show on camera)

| What | How to show it | Proof we have | Line to say |
|---|---|---|---|
| **Free, open source, your own server** | Video 9: their pricing page next to our licence and quick start | `LICENSE` (MIT), `README.md`; their prices captured in `web/src/openinflowwww-vs-infloww.njk` | "Free. Your server, your data." |
| **Hover a video to see inside it** | Video 3: rest on a tile, then brush across many tiles | **Measured** on the live demo 2026-11-11: one hover made 12 preview-frame requests; brushing across 11 video tiles made **0** (`slop/evidence/20261111T-video-plan/hover.json`). The vault, chat picker and fan sales share the same hover code (`app/hooks/useHoverPreview.ts`). | "See what's in a video before you send it." |
| **Fast, even on a slow connection** | A stopwatch overlay: reload the Dashboard; open a fan chat | **Measured** on our test rig with a 250 ms delay added: the Dashboard reload painted in 1.2 s with 0 calls to OnlyFans; opening a fan chat painted in 0.9 s (`slop/evidence/20261105T161842Z-2026-11-05-clicks-first-3324/metrics.json`). Live demo from a Mac, one run, 2026-11-11: every page frame was up in under 0.4 s, and pages finished loading in 0.8–3.2 s (`slop/evidence/20261111T-video-plan/probe.json`). | "About a second, even on a slow connection." Don't say "faster than Infloww" without §5, item 2. |
| **One slow creator doesn't freeze the rest** | The Dashboard with many creators: the others fill in while one is slow | **Measured** on the test rig (`slop/evidence/20261105T155311Z-2026-11-05-screen-bundles-7b4a/summary.txt`) | "One stuck account never blocks the others." |
| **Works on your phone** | The 390 px phone layout of the inbox: one pane at a time | Comparison page: Infloww's phone dashboard is still on their roadmap (`web/src/openinflowwww-vs-infloww.njk`) | "Works in your phone's browser." Not "phone app". |
| **Messages Pro extras** | Video 2: Owe-reply chip, send-at presets, group chat of 8, Alt+T translation | `docs/messages-pro-parity.md` (Ours section), `app/lib/openinflowwwwExtras.ts` | "Small things chatters use all day." |
| **AI on your own key** | Video 4: the AI chatter replies, and the cost goes to your own LLM key | `docs/routes.md`, `VISION.md` | "Your AI, your key, cost price." Not "only we have AI": Infloww sells an AI Copilot. |

**Never claim:**
- Faster than Infloww, or any percent speed-up, without a side-by-side recording.
- Uptime, support or security. The comparison page says we lose on uptime and support.
- Full Fansly, Fanvue or Privacy support. All three are admitted platforms with a manager page (`service/platform_metadata.py`; H34, H35, H72 show their connect forms), but how much of each works needs a live check.
- A native phone app.
- A full OF Manager.
- Auto-renew campaigns as proven. Profile promotion's *Keep running* is wired (H68) but needs a live check.
- Big-vault speed. The `/duplicates` read is known slow.
- A hover-preview on/off setting. None exists yet; see §5, item 3.

## 5. To do before recording

1. **Demo videos need real motion.** Today each demo video is a slow zoom on a single photo (`demo/media.py`, `-loop 1`). The hover preview fires (measured), but its frames barely change on camera. Render each mp4 as a 3–4 photo slideshow so the preview visibly changes.
2. **Side-by-side speed (optional).** To say "faster than Infloww", record both apps on the same machine and network, opening the same kind of screen. Without that recording, use only the line in §4.
3. **Owner question: a hover-preview setting?** "Option on video hover to show" was read as *show the hover preview in the videos*. No setting exists, and the timings are fixed in `app/hooks/useHoverPreview.ts`. Fable advised not to build one unless you want it (yes/no).

Answer: *(owner fills in)*

---

## 6. How-to videos (short, one task each)

Separate from the series above. One task per video, 60–90 s, start screen → real result, no story.
Record them with the `scripts/feature-videos/` pipeline (same voice and music; add each one to `VIDEOS` in its `howto_<group>.py`; `howto.py` records them), on the demo or the local demo stack.
AI and automation how-tos live in `VIDEOS-AI.md`; don't repeat them here.

**Recorded earlier** (`videos.py`): 01 Owe reply · 02 Send in 15 min · 03 Hover preview · 04 Double-click to attach · 05 Instant vault · 06 How notifications work · 07 Set up notifications · 08 Scripts in chat · 13 AI Copilot · 14 Group chat · 15 SFW blur · 16 Resend unsold PPVs · 17 Auto Story · 18 Auto Story with AI.

**Remade 2026-12-25** (`howto.py`, public build only, no AE features): 62 of the 73 below, 72 min in total, 55–92 s each (first cut 2026-12-24: 23–50 s, judged too short and not taught). On the local demo stack (Mac), fresh seed, `DEMO_TRAFFIC=0`. Run: `FV_PREP='{}' nice -n 10 venv/bin/python scripts/feature-videos/howto.py --out <dir> [h01 …]`. Each video lives in `howto_<group>.py`; rules and the take gate are in `scripts/feature-videos/README.md`.
What the remake holds every video to: a spoken script that teaches (what to click, why, a common mistake, how to check), separate from the 2–6 word caption; zoom on the control in use; no silence over 3.5 s; an ending on the saved result. Two outside reviews (Astra, Neon) and a frame-by-frame check of every take drove it. Narration trimmed the same day (Neon cut, Astra judged, 112 of 550 lines): the intro says the goal once and the first line goes straight to the first action; stock sentences ("A common mistake is", "This demo stops here", "Let's …") no longer run through most videos.
The demo now keeps what a video creates (OF tracking links, trial links, promotions, sent masses) and can unsend, so those end on the new row. Still refused by the demo, so these end on the highlighted button and "on your own account": creator logins and proxies (H1, H2, H38, H39), removing staff (H37), org 2FA (H41), script import (H62), vault upload (H64), redirect links (H23), bio pages (H24), share-for-share request (H26), Fansly / Fanvue / Privacy connect (H34, H35, H72).
Seed figures change on every fresh seed: spoken lines never state a seeded number (captions read it from the page).
YouTube upload kit (thumbnail, title, description with chapters, tags per video): copy in `scripts/feature-videos/youtube_meta.json`, built by `scripts/feature-videos/youtube.py --takes <dirs> --out <dir>`.
**Skipped (the demo can't show them):** H27 leak check (needs an outside key) · H36 help center (live answers off) · H45 sales backup (AE-only tab) · H46 translate (translate service blocked) · H50 voice message (none in the composer) · H51 GIF (no GIFs) · H52 tag a creator (none taggable) · H53 find a message (no message search) · H56 cancel a scheduled mass (the demo queues none) and H57 mass earnings (history now exists, earnings stay $0) · H67 end a promotion (none listed) · H69 bundle (every length taken).
**Renamed:** H54 → "Open a chat in a new tab" (no pin exists) · H60 → "Use a ready-made message" · H70 → creator notes in a chat (`/growth/gen-info` profiles fans).

### Getting started (owner, day one)

| # | How to… | Start | Done when |
|---|---|---|---|
| H1 | Add your first creator | `/creators` | login form filled, Start browser login pointed out |
| H2 | Give a creator a proxy | `/creators/proxy` | proxy bound, green check |
| H3 | Invite a chatter and pick their role | `/employees` | invite sent, role set |
| H4 | Chatter: log in on your phone | `/chatter-login` (390×844) | login filled, Sign in pointed out |
| H5 | Plan shifts for the week | `/employees/shifts` | a week of shifts on the grid |
| H6 | Clock in and out | top bar clock | hours show in the employee report |
| H7 | Pick which creators a chatter can see | `/employees` › access | chatter sees only those creators |
| H8 | Change settings you'll want on day one | `/settings` | saved, toast shown |

### Chatting (chatters)

| # | How to… | Start | Done when |
|---|---|---|---|
| H9 | Send a paid message (PPV) with a price | Messages Pro composer | PPV bubble with price |
| H10 | See what a fan has spent before you reply | Messages Pro › fan insights | total + last buy on screen |
| H11 | Find any fan by username | Messages Pro search / `/messages-pro/<creator>/u/<name>` | thread open |
| H12 | Switch creators without losing your place | Messages Pro creator list | other creator's chats, draft kept |
| H13 | Label a fan and filter by it | fan insights › labels | list filtered to the label |
| H14 | Write a note other chatters will see | fan insights › notes | note saved, seen from second login |
| H15 | Reply from your phone | Messages Pro at 390×844 | message sent on phone |
| H16 | Use quick reply from a notification | a toast | reply sent without opening the chat |

### Mass messages and lists (managers)

| # | How to… | Start | Done when |
|---|---|---|---|
| H17 | Build a smart list (e.g. spent over $100) | `/growth/smart-lists` | list with live count |
| H18 | Send a mass to one list | mass composer | mass queued to that list |
| H19 | Leave buyers out of a mass | mass composer › exclude | count drops by the buyers |
| H20 | Schedule a post | `/growth/auto-post` | post on the calendar |

### Links and growth (managers)

| # | How to… | Start | Done when |
|---|---|---|---|
| H21 | Make a tracking link and see who came from it | `/growth/tracking-links` | link with clicks/subs |
| H22 | Make a free trial link | `/growth/free-trial-links` | link copied |
| H23 | Make a redirect link | `/growth/redirect-links` | link opens the creator page |
| H24 | Build a bio page | `/growth/bio-pages` | page live, opened on phone |
| H25 | Auto-follow back | `/growth/auto-follow` | switch on |
| H26 | Swap shoutouts with another creator | `/share-for-share/discover-creators` | swap scheduled |
| H27 | Check if a creator's content leaked | `/creators/leaks` | scan result list |

### Numbers (owners)

| # | How to… | Start | Done when |
|---|---|---|---|
| H28 | Find one sale and who made it | `/analytics/sales-records` | sale row with chatter |
| H29 | See which chatter sold most this week | `/analytics/employee-reports` | ranked table |
| H30 | See a creator's month at a glance | `/analytics/creator-reports` | chart for one creator |
| H31 | Find your top spending fans | `/analytics/fan-reports` | top 10 fans |
| H32 | Read how fast chatters reply | `/analytics/message-dashboard` | reply-time numbers |
| H33 | Export chats or sales to CSV | `/analytics/sales-records` | sales CSV in your downloads |

### Other platforms and help

| # | How to… | Start | Done when |
|---|---|---|---|
| H34 | Connect a Fansly creator | `/fansly-manager` | login form filled, Start browser login pointed out |
| H35 | Connect a Fanvue creator | `/fanvue-manager` | Connect with Fanvue pointed out |
| H36 | Find an answer in the help center | `/help-center` | article open |


### Extra ideas (from Fable, Neon and Astra; all in `howto.py`)

| # | How to… | Group |
|---|---|---|
| H37 | Remove a chatter who left | start |
| H38 | Reconnect a logged-out creator | start |
| H39 | Connect many creators by pasting logins | start |
| H40 | Make a custom role with page limits | settings |
| H41 | Require 2FA for your team | settings |
| H42 | Auto clock-out and shift reminders | settings |
| H43 | See who changed a setting (audit log) | settings |
| H44 | Choose how chatter sales are credited | settings |
| H46 | Translate a fan's message and reply in their language | chat2 |
| H47 | Unsend a message sent by mistake | chat2 |
| H48 | See what a fan already got before sending a PPV | chat2 |
| H49 | Mark a chat unread to come back later | chat2 |
| H50 | Send a voice message | chat2 |
| H51 | Send a GIF | chat2 |
| H52 | Tag another creator in a message | chat2 |
| H53 | Find an old message by keyword | chat |
| H54 | Open a chat in a new tab | chat |
| H55 | Turn on chat translation | settings |
| H56 | Cancel a scheduled mass message | mass |
| H57 | See how much a mass message earned | mass |
| H58 | Pause an automatic mass | mass |
| H59 | Send a mass automatically every day | mass |
| H60 | Use a ready-made message | mass |
| H61 | Write a team script and put it in a folder | content |
| H62 | Import scripts from an Excel sheet | content |
| H63 | Copy scripts to another creator | content |
| H64 | Upload media and set prices in Vault Pro | content |
| H65 | Sort vault media into folders | content |
| H66 | Run a limited-time subscription discount | growth |
| H67 | End a promotion early | growth |
| H68 | Auto-renewing promo campaign | growth |
| H69 | Add a multi-month bundle discount | growth |
| H70 | Fill in creator facts so chatters answer in character | content |
| H71 | Auto-tag a co-creator on mass media | content |
| H72 | Connect a Privacy account | growth |
| H73 | See a chatter's sales for one shift | numbers |
| H74 | Export one fan's chat for a quality review | numbers |

Rules: same as §1 and `VIDEOS-AI.md` §1. Demo creators only. No AE-only features at all. Never show the Full AI Chatter page or any real key, fan or handle. Check that each start route still exists at freeze. H34–H35 only if those managers work on the demo that day.
