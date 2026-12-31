# Media memory & chatter speed: future bets and dead ends (2026-12-14)

Follow-up notes from the NMP pass (`#2525`–`#2528` + council tests on founder, desktop DPR 2 + phone DPR 3). Every claim is labeled **measured**, **inferred**, or **guess**.

## Baseline after NMP (`#2525`–`#2528`)
- Renderer + GPU `Private_Dirty` dropped `824.5 → 240.4 MB` (`-70.8%`) desktop and `801.4 → 222.3 MB` (`-72.3%`) phone; decoded bitmaps `1,125.2 / 850.4 → 46.9 MB` (`-95.8% / -94.5%`), `>2x` decodes `332 / 199 → 0`, off-screen decoders `14 / 13 → 0` (**measured**).
- Remaining ~240 / ~222 MB `Private_Dirty`: `~57 MB` empty Chromium (`about:blank` floor), `~93 MB` app shell + settled chat (`8.8 MB` decoded images), `~90 MB` VaultPicker jump (**measured**).
- Cold-cache load at 15 Mbps / 60 ms RTT: Vault Picker `2,249 → 1,017 ms` (`4,897 → 1,183 KB`), Vault Pro `2,132 → 1,430 ms` (`2,136 → 342 KB`), total wire `-77%` (**measured**).

## Re-measured 2026-12-30 (main `faa34b829f`, `scripts/media-memory-bench`, founder, production build)
- **`Private_Dirty` misses decoded images.** Chromium keeps them in shared memory: `cc/image_memory` held 202.8 MB on a deep-scrolled desktop Vault Pro (software raster) that only PSS shows (**measured**). Read PSS or RSS.
- **That cache is Chromium's own and empties by itself:** 202.8 → 6.9 MB under memory pressure; 2.6 MB desktop / 1.2 MB phone after 45 s idle with a real GPU (**measured**).
- **Unloading off-screen tiles frees nothing:** dropping `src`, `display:none` and `content-visibility:auto` left it at 202.8 / 203.5 / 204.9 MB (**measured**). So row virtualization (item 1) would save DOM, not image RAM (**inferred**).
- **Floor:** settled 32 s on a real GPU, one browser at a time (`--jobs 1`), a blank tab is 225–250 MB PSS on desktop and 239–243 MB on phone (`Private_Dirty` 66–73 / 64–69 MB); the 15 media screens sit at 292–377 / 289–371 MB PSS (`Private_Dirty` 102–177 / 100–176 MB) (**measured**, 68 readings). The blank tab alone is at least 59% of every reading, and removing every image saved at most ~26% (**measured** by a second checker), so 60% less than today is out of reach (**inferred**).
- **Read PSS with one browser open:** it splits shared Chromium and GPU driver pages over every open browser; six at once read the same blank tab as 116.5 MB (**measured**). Repeats of one screen still differ by up to 58 MB PSS on desktop and 36 MB on phone (`Private_Dirty` 24 / 38 MB) on this shared machine (**measured**), so claim counts, not MB.
- **Never use `srcset` in lists that re-render:** Chromium never frees a removed `<img srcset>`: 6 → ~2,606 nodes after a churn loop, plain `src` 6 → 6 (**measured**).

## Worth building later (ranked, with gates)

### 1. True fixed-row virtualization on Vault Pro + Vault Picker
- **Baseline:** 1,000-item Vault Pro deep scroll (`1 → 1,000 → 1`) stayed locked at 60 FPS (`p95 16.7 ms`, `p99 16.8 ms`) on both devices, but settled `Private_Dirty` grew `+182 MB` on desktop (`240 → 422 MB`, `892.7 MB` RSS) and `+42 MB` on phone (`222 → 264 MB`, `707.9 MB` RSS) (**measured**).
- **Why later:** Growth is linear, so 3,000–5,000+ item vaults or chatters holding several tabs open all shift will accumulate RAM (**inferred**).
- **Gate:** Revisit only when real vaults/sessions show multi-thousand-item or multi-tab RAM pressure. Must be a true fixed-row virtual window (never mount-then-unmount on scroll) and preserve keyboard arrow/Shift selection and close/reopen scroll restore (**inferred**).

### 2. Idle-CPU background video-to-preview builder (`service/storyboard.py`)
- **Today:** Hovering a cold vault video downloads the MP4 and runs `ffmpeg` live while the chatter waits (`service/storyboard.py`), then fetches 12 separate `400px` JPEGs (`0.jpg`–`11.jpg`) (**inferred** from code).
- **Future bet:** Build previews once during server CPU idle time so hover previews open instantly with zero live transcode wait (**inferred**).
- **Format rules (critical):**
  - **Never output actual `.gif` and never autoplay in the grid:** `.gif` is ~10× heavier than tiny video with 256-color banding (**inferred**), and even 2 autoplaying loops slowed Vault Picker paint by `105–199 ms` at 15 Mbps (**measured**).
  - **Best for hover scrub:** pack all 12 frames into **one WebP sprite sheet** (~30–50 KB, **guess**) — 1 HTTP fetch, 0 video decoders, instant scrub across the clip (**inferred**).
  - **Best for hover motion:** a **tiny `240px` muted MP4** (~50–120 KB, 12–15 fps, **guess**) — smaller than `.gif` or animated WebP and hardware-decoded instead of burning browser CPU (**inferred**).
- **Bandwidth / OF quota rules:** Only pre-build for videos whose file or fresh CDN URL we already hold (new uploads, top recent vault items, or piggybacking on `service/vault_frames.py` frame pulls). Never fire extra OF re-sign calls to backfill previews; skip DRM clips (posters only, `VaultPickerTile.tsx`) (**inferred**).

### 3. Idle-CPU background shrinker for Vault GIF loops (`VaultGifLoop`)
- **Baseline:** Two `480px` Vault GIF MP4 loops took `794 KB` (`-61%` of Vault Picker wire) and `12–16 MB` `Private_Dirty` (`29–39 MB` RSS); deferring attach until first-screen thumbs settle removes the initial paint penalty (**measured** / **inferred**).
- **Future bet:** Shrink `480px` (~400 KB) loops to `240px` (~60–100 KB, **guess**) muted MP4s during server idle CPU so autoplay stays fast on slow links with zero live CPU hit. Output **tiny MP4**, not animated WebP (CPU decode + worse compression, **inferred**).
- **Gate:** Measure GIF share in real prod vaults first. Skip forever if `<5%` of vault items; worth it if `>10–15%` (**inferred**).

### 4. Idle-CPU pre-encoding of full-size lightbox photos to WebP
- Live JPEG→WebP at `2048×2560` took `64–219 ms` server CPU (**measured**), making cold click-to-zoom slower. Pre-encoding once in server idle time would cut lightbox bytes ~20–35% on slow links with zero live CPU wait (**guess**) — minor win, only worth it if disk is cheap.

## Permanent skips (proved dead ends)
- **Naive `useNearViewport` tile unmount on scroll:** Regressed phone RSS `+128 MB` from Skia decode cache churn (**measured**).
- **`content-visibility: auto` on `VaultTile`:** `-2.6 MB` phone / `+6.7 MB` desktop at 1,000 items — noise or worse (**measured**).
- **Unmounting obscured `FanDrawer`:** All settled-chat images combined are `8.8 MB` (**measured**); unmounting wipes tab/scroll state and adds re-decode lag on every Vault close (**inferred**).
- **Live on-the-fly full-size lightbox WebP (`method=1` or default):** `64–219 ms` server CPU, net wash or slower (**measured**).
- **Server-side animated WebP or `.gif` for Vault previews:** Extra ffmpeg pipeline + browser CPU decode + worse size/quality than tiny MP4 or WebP sprite sheet (**inferred**).
