# Verify a daily host backup

```sh
sudo /usr/local/bin/oi-host-backup restore-test public
OI_HB_STATE="$HOME/.oi-host-backup" oi-host-backup restore-test public --from ./public-20261221T031000Z.tar.zst
```

The first command downloads the newest `public-<UTC stamp>.tar.zst` from
`$OI_HB_DRIVE/public/` (default `gdrive:Inflowwww-backups/public/`).
`--from FILE` works offline without rclone or the original stack. Allow space
under `$TMPDIR` for the extracted files plus any download. The private
temporary directory is removed on exit.

`oi-host-backup daily NAME` puts `manifest.json` and SQLite snapshots at
the archive root. The DBs belong in `service/data/` on recovery. Other
files retain stack-relative paths. These include, when present, `.env`,
`docker-compose.override.yml`, `service/proxies.json`, the `service/secrets/`
and `service/sessions/` trees, and non-DB files up to 10 MiB directly under
`service/data/`. The manual standby `bundle-*.tar.zst` uses a different layout.

The check rejects links and unsafe paths, validates the stack and manifest,
compares positive DB sizes, runs SQLite `integrity_check`, and verifies
config types and SHA-256 hashes, including nested files. Older manifests
lack `config_sha256` and can only verify top-level config paths and types;
their log line and stamp say `ok-limited (manifest paths only, no config_sha256)`.
If `/etc/oi-host-backup/NAME.env` still points to a stack with `service/data/`,
its current DB and config paths are also required. The check never writes
to the stack or restores files into it.

Exit codes are 0 for success, 1 for failure and 2 for usage. Compare UTC
timestamps in `NAME-restore-ok` and `NAME-restore-fail` under `$OI_HB_STATE`
(default `/var/lib/oi/host-backup`). The stamps record the archive name
and any failure reason.
