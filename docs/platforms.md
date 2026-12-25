# Platforms

One product UI, the Next app in `app/`, talking to one backend, the FastAPI
relay in `service/`. Every surface below loads that same Next app.

Adding a Platform (a creator site like OnlyFans or Fansly, not a surface below): `docs/platform-recipe.md`.

## Web

- `docker compose up -d` (`docker-compose.yml`) runs:
  - `openinflowwww-relay` on `127.0.0.1:8787` (FastAPI, SQLite event store)
  - `openinflowwww-app` on `127.0.0.1:3001` (Next, `RELAY_URL=http://openinflowwww-relay:8787`)
  - `openinflowwww-autoheal`, plus `openinflowwww-tunnel` (cloudflared) under the
    `tunnel` profile.
- Both ports bind to localhost only. Expose the app (3001), not the relay, through
  a reverse proxy or the tunnel. The Next app proxies `/api/of/*`, `/admin/*`,
  `/auth/*`, `/chatter/*`, `/events`, `/push/*`, `/img` and the health routes (`/health`, `/livez`, `/readyz`) to the relay (full list: `rewrites()` in `app/next.config.ts`).
- Without Docker, use `scripts/start.sh`: it starts uvicorn on 8787 and `next dev` on 3001.
- Auth entry: `/login` (Sign in / Register). Employees sign in on the
  Employee sign-in page (`app/components/auth/ChatterLogin.tsx`). Routes are listed
  in `docs/routes.md`.
- The relay root `/` returns `{"service": "openinflowwww-relay", "ok": true}`.
  The old static mockup at `/infloww/` is gone; the app redirects `/infloww/*` to `/`.

## Phone

- Same Next app, same URL. The layout is responsive (`app/app/layout.tsx` sets a
  device-width viewport with `viewportFit: cover` and tracks the visual viewport
  for the chat composer).
- The app has a web manifest (`app/app/manifest.ts`, standalone), so it can be added
  to the home screen. One service worker, `app/public/sw-images.js`, caches images
  and imports `app/public/sw-push.js` for Web Push.
- Native shell (`mobile/`, Capacitor; ADRs 0087, 0089, 0091): remote-loads the hosted Next app by server URL, like the Electron desktop shell. Android builds the brands as Gradle flavors; iOS is one app that picks its server URL at runtime in iOS Settings.

## Desktop

- Electron shell in `desktop/` (Mac + Windows). It remote-loads the Next app and
  bundles no product code. Multi-window: same-origin pop-outs (for example
  `/messages-pro/...`) open as in-app windows.
- Server URL precedence:
  1. env `OPENINFLOWW_URL` (used for that run only, never saved; an invalid URL
     is ignored with a warning; when it is set, first launch skips Settings)
  2. the URL saved in the Settings screen
  3. none: the Settings screen opens, pre-filled with the brand's URL
- Run: `cd desktop && npm install && npm start` (`npm run dev` adds DevTools).
  Example: `OPENINFLOWW_URL=https://your-host.example.com npm start`.
- Build: `npm run dist:mac` (arm64 + x64 `.dmg`), `npm run dist:win` (NSIS
  `.exe`, builds on macOS too), `npm run pack` (unpacked). Output goes to
  `desktop/dist/`. Builds are unsigned (see `desktop/README.md`).
- CI: `.github/workflows/desktop-build.yml` builds the Mac and Windows installers
  on `workflow_dispatch` or a `desktop-v*` tag push and uploads them as run
  artifacts.
- Config: `fastt-desktop-config.json` (mode 600) in Electron's userData dir:
  `~/Library/Application Support/OpenInfloww/` on macOS,
  `%APPDATA%\OpenInfloww\` on Windows (pinned in `main.js`). The session lives in the
  `persist:fastt` partition. These old names are kept on purpose so existing
  users stay logged in.
- Dev-only `--screenshot-to <path>` writes a PNG of the main window about 3s
  after load, then quits (used for `docs/screenshots/desktop-shell.png`). If
  the launching shell exports `ELECTRON_RUN_AS_NODE=1`, unset it first;
  otherwise Electron starts as plain Node.
