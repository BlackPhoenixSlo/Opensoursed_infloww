# Laptop guards (owner laptop, launchd)

Outside checks for the AE Cells that must not live on the AE box itself.

| Job | Every | What |
|---|---|---|
| `com.founder.frontdoor-watch` | 60 s | GET `https://app.agency.example/` (must be 200) and `https://agency.example/` (200, or 3xx to app.agency.example). Pages Telegram (via `scripts/notify.sh`) after 2 failures in a row, once; one RECOVERED page when it answers again. Undelivered pages retry next minute. Skips counting when neither site nor `api.telegram.org` returns an HTTP response. |
| `com.founder.cells-mirror` | 1 h | ssh tunnel to the box's MinIO (`127.0.0.1:9000`), `rclone sync` bucket `oi-fleet-ae` to `~/ae-cells-backup/oi-fleet-ae/`; files the bucket dropped (restic prune) go to `~/ae-cells-backup/oi-fleet-ae.deleted/` instead of being lost. Fails (non-zero) unless the bucket is nonempty and local object count and bytes match. |

Install / remove (copies scripts + `notify.sh` to `~/relay-state/bin/`, so the jobs don't depend on a checkout):

    scripts/laptop-guards/install.sh --install            # both, or name one: --install frontdoor-watch
    scripts/laptop-guards/install.sh --uninstall

Secrets (0600, never in git): `~/relay-state/frontdoor-watch.env` holds `TELEGRAM_TOKEN` + `TELEGRAM_CHAT_ID`, copied once from the box's `/root/fastt/watchdog.env`.

State and logs: `~/relay-state/frontdoor-watch/` (`app`, `root` = `<fails> <paged>`, `last`), `~/relay-state/cells-mirror/last-ok`, `~/Library/Logs/{frontdoor-watch,cells-mirror}.log` (page lines carry `msg=<telegram message_id> telegram ok`).
Delivery test: `~/relay-state/bin/frontdoor-watch.sh --test-page "<title>"`.

Gaps: nothing runs while the laptop sleeps or is offline; a failing mirror does not page (check `last-ok`).
