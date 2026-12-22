# Run it on two boxes: primary + backup/standby

One VPS runs the stack. A second VPS receives an hourly backup and can take
over as a cold standby. A daily copy also goes to Google Drive. This guide
covers the setup, a failover, a failback, and an incident playbook. It is
written so an AI agent with shell access and only this file (plus the repo)
can operate it.

Placeholders:

| Placeholder | Meaning |
|---|---|
| `<PRIMARY_IP>` | the box that normally runs the stack |
| `<STANDBY_IP>` | the backup target and cold standby |
| `<DOMAIN>` | the public hostname (DNS A record → `<PRIMARY_IP>`) |
| `<APP_DIR>` | the checkout on each box, e.g. `/root/inflowwww` |
| `<PROXY_ROUTE_FILE>` | the TLS proxy's route for `<DOMAIN>`, e.g. a Traefik dynamic file |
| `<TLS_CERT>` / `<TLS_KEY>` | the live PEM cert and key for `<DOMAIN>` (with Traefik ACME, export them from `acme.json`) |

The primary and the standby can be different sizes. Set `RELAY_CPUS` /
`APP_CPUS` (in `.env`) to fit the smaller one: on 4 vCPU, `RELAY_CPUS=3.0
APP_CPUS=0.4`. Docker refuses a `cpus` above the core count.

## 1. You are the on-call agent

**The system.**
- **Relay** (`openinflowwww-relay`, Python): holds the OnlyFans sessions,
  ingests messages, runs automations and scheduled sends, and owns the SQLite DB
  `service/data/chatterly.db` (a bind-mounted directory, so its `-wal`/`-shm`
  are on the host too).
- **App** (`openinflowwww-app`, Next.js): the UI. It proxies the relay's paths.
- Both run under Docker Compose behind Traefik (or any TLS proxy) on `<PRIMARY_IP>`.

**Safety rules:**
1. **Never run two relays on the same OnlyFans sessions.** Both would pump and
   both would send. The stack runs on the primary or the standby, never on both.
   Before any `docker compose up`, confirm the other box is powered off in the
   provider's panel or shows no relay (`docker ps -q --filter name=openinflowwww-relay`
   is empty and the box has `<APP_DIR>/FENCED`). Section 5 has the steps.
2. **Back up the DB in-container before any change** (section 2): the backup
   API gives one consistent copy while the relay writes.
3. **Stop the relay cleanly before anything that recreates it** (section 2.3),
   so claimed sends drain. The WAL is on the host beside the DB, so a recreate
   keeps every write; never delete a `-wal` beside a DB you keep.
4. **A Creator with 401 / expired session is a normal OnlyFans state.** A human
   logs that Creator in again. Never patch sessions or the DB for it.
5. **Query the DB in-container, read-only:** `docker exec -i openinflowwww-relay python3`
   with `sqlite3.connect("file:/app/service/data/chatterly.db?mode=ro", uri=True)`.
6. **Leave everything else on the box alone:** other stacks, the proxy's own config.

## 2. Hourly backup to the standby

### 2.1 What a bundle is

`bundle-<UTC stamp>.tar.zst` holds:
- `chatterly.db`, copied **in-container** with SQLite's backup API, then
  `pragma integrity_check` = ok
- `service/sessions/`, `service/secrets/`, `service/proxies.json`
- `.env` and `docker-compose.override.yml`
- `proxy/`: `<PROXY_ROUTE_FILE>`, `<TLS_CERT>` and `<TLS_KEY>`, so the standby
  serves `<DOMAIN>` from its first request
- `GIT_SHA`: the commit the primary runs
- `manifest.json`: the git sha, a sha256 per file, and the row count of every table

A bundle holds sessions, secrets and the TLS key: keep it, and every dir it
lands in, readable by root only (`umask 077`).

The core of the backup:

```bash
#!/usr/bin/env bash
set -euo pipefail
umask 077
cd <APP_DIR>
S=$(date -u +%Y%m%dT%H%M%SZ); T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
docker exec -i openinflowwww-relay python3 - <<'EOF'
import sqlite3
s = sqlite3.connect("file:/app/service/data/chatterly.db?mode=ro", uri=True, timeout=60)
d = sqlite3.connect("/tmp/bk.db"); s.backup(d); d.close()
EOF
docker cp openinflowwww-relay:/tmp/bk.db "$T/chatterly.db" && docker exec openinflowwww-relay rm /tmp/bk.db
[ "$(python3 -c "import sqlite3,sys; print(sqlite3.connect('file:'+sys.argv[1]+'?mode=ro&immutable=1', uri=True).execute('pragma integrity_check').fetchone()[0])" "$T/chatterly.db")" = ok ]
mkdir -p "$T/service" "$T/proxy"
cp -a service/sessions service/secrets service/proxies.json "$T/service/"
cp -a .env docker-compose.override.yml "$T/"
cp -a <PROXY_ROUTE_FILE> <TLS_CERT> <TLS_KEY> "$T/proxy/"
git rev-parse HEAD > "$T/GIT_SHA"
python3 - "$T" <<'MANIFEST'
import hashlib, json, os, sqlite3, sys
root = sys.argv[1]
def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()
files = {os.path.relpath(os.path.join(d, f), root): sha(os.path.join(d, f))
         for d, _, fs in os.walk(root) for f in fs}
c = sqlite3.connect(f"file:{root}/chatterly.db?mode=ro&immutable=1", uri=True)
tables = [t for (t,) in c.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'")]
counts = {t: c.execute(f'select count(*) from "{t}"').fetchone()[0] for t in tables}
git = open(os.path.join(root, "GIT_SHA")).read().strip()
json.dump({"git_sha": git, "files": files, "row_counts": counts}, open(os.path.join(root, "manifest.json"), "w"), indent=1)
MANIFEST
tar -cf - -C "$T" . | zstd -q -T2 -3 > /root/backups/hourly/bundle-$S.tar.zst
# --timeout: without it, a slow link hangs the run and blocks the next hourly one.
rsync -t --timeout=300 -e "ssh -i /root/.ssh/backup_standby -o BatchMode=yes -o ConnectTimeout=15" \
  /root/backups/hourly/bundle-$S.tar.zst root@<STANDBY_IP>:
date -u +%FT%TZ > /root/backups/last-ok
ls -1t /root/backups/hourly/bundle-*.tar.zst | tail -n +7 | xargs -r rm -f    # keep 6 locally
```

Run it from a systemd timer: `OnCalendar=hourly`, `RandomizedDelaySec=5m`,
`Persistent=true`. Give the service `Type=oneshot`, `Nice=10`,
`IOSchedulingClass=idle` and `TimeoutStartSec=45min`.

Measured on 1.5 GB of DB:
- the bundle is ~205 MB
- the DB copy takes ~11 s and one core
- the whole run takes ~60 s

### 2.2 The standby side: a write-only key

The standby's `/root/.ssh/authorized_keys` gets the primary's backup key. The
key can only write into the backup dir and has no shell:

```
restrict,command="/usr/bin/rrsync -wo -no-del /root/backups/hourly" ssh-ed25519 AAAA... backup@primary
```

Keep the dir private on both boxes: `chmod 700 /root/backups /root/backups/hourly`.

On the standby, rotate daily (cron `40 4 * * *`). It keeps the newest 48
bundles (two days at ~205 MB each) and never touches them, so a dead primary
leaves its last bundles in place:

```bash
ls -1t /root/backups/hourly/bundle-*.tar.zst 2>/dev/null | tail -n +49 | xargs -r rm -f --
```

### 2.3 Checkpointed stop (before anything that recreates the relay)

```bash
cd <APP_DIR>
docker exec openinflowwww-relay python3 -c "import sqlite3; print(sqlite3.connect('/app/service/data/chatterly.db', timeout=30).execute('pragma wal_checkpoint(TRUNCATE)').fetchone())"   # (0, 0, 0)
docker compose stop openinflowwww-relay
ls -l service/data/chatterly.db-wal 2>/dev/null || echo "no WAL left"
```

A small WAL is often left (measured: 41 KB, written between the checkpoint and
the stop). That is normal: it is on the host, and the relay replays it on
start. Only before copying the DB to another box (failback), fold it in on
the host with the relay stopped:

```bash
python3 - <<'CHECKPOINT'
import sqlite3, sys
with sqlite3.connect("file:service/data/chatterly.db?mode=rw", uri=True) as db:
    result = db.execute("pragma wal_checkpoint(TRUNCATE)").fetchone()
    if result not in ((0, 0, 0), (0, -1, -1)):
        sys.exit(f"Stop failback. Incomplete checkpoint {result}")
CHECKPOINT
```

### 2.4 Staleness check

A second timer at :15 and :45 fails when `/root/backups/last-ok`, or the
standby's newest bundle, is older than 2 h. It then shows in
`systemctl --failed`. Add an outside HTTP monitor on `https://<DOMAIN>/login`
too: without one, the people using the site are the only alert.

## 3. Daily copy to Google Drive (rclone)

For archives created by `oi-host-backup daily NAME`, follow the
[host backup verification guide](../deploy/host-backup/README.md).
Use `oi-host-backup restore-test NAME --from FILE` for an offline copy.
The manual standby bundles from section 2 use the verification steps in section 6.

On the primary:
- rclone remote `gdrive`, scope `drive.file` (rclone sees only the files it
  created, not the whole Drive)
- a daily timer (e.g. 03:30 UTC) that copies today's first bundle and prunes
  copies older than 30 days:

```bash
rclone copy /root/backups/hourly/<today's first bundle> gdrive:backups/
rclone delete --min-age 30d gdrive:backups/
```

**Linking the Drive (one command, run on your laptop).** The primary has no
browser, so the Google login runs on the laptop. The second argument is
rclone's base64 config blob for `{"scope":"drive.file"}`:

```bash
rclone authorize "drive" "eyJzY29wZSI6ImRyaXZlLmZpbGUifQ" | sed -n '/^{/p' \
  | ssh root@<PRIMARY_IP> 'read -r T; rclone config create gdrive drive scope=drive.file token="$T" >/dev/null && rclone lsd gdrive: && echo LINKED'
```

- The token travels over ssh's stdin. It never lands on a command line or on screen.
- Newer rclone versions may print the token as base64 between `--->` and
  `<---End paste` rather than as a JSON line. Decode it to the JSON first.
- If the browser does not open, rclone prints the link to click.
- Run it again whenever the daily log says `invalid_grant` / token expired.

## 4. Standby images

A failover should not wait on a build: a full build on a 4-core standby takes
10+ min (guess). After every deploy, copy the primary's images to the standby
and tag them with the git sha:

```bash
ssh root@<PRIMARY_IP> 'docker save openinflowwww-relay:latest openinflowwww-app:latest | zstd -q -T2' \
  | ssh root@<STANDBY_IP> 'zstd -q -d | docker load'
```

Measured: 106 s, with every other site on the standby still answering.

Then tag them `:<sha12>` on the standby. Pin them against `docker image prune`
by creating (never starting) a container from each:
`docker create --name standby-relay openinflowwww-relay:<sha12>`.

## 5. Manual isolation (the double-relay guard)

Nothing here runs by itself. The box that must not send is isolated by hand:

- **A box you can reach:** `cd <APP_DIR> && docker compose down` (removes the
  containers, so no restart policy brings them back on reboot), then
  `echo "$(date -u +%FT%TZ) <reason>" > <APP_DIR>/FENCED`. Never `docker compose up`
  on a box with `FENCED`; delete the file only as the step right before that `up`.
- **A box that died with the stack running** (crash, hung, network split): its
  containers keep `restart: unless-stopped` and start at the next boot. A human
  stops it in the provider panel and confirms it is powered off before failover.
  Before **any** recovery boot, including rescue mode, block outbound IPv4 and
  IPv6 traffic at the provider and confirm the block. Use the provider console.
  If that isolation cannot be confirmed, keep the box powered off.

  While isolated, disable automatic Docker startup and remove the old stack.
  Disable any timers that can start this stack. From a rescue system, mount the
  root filesystem, run `chroot /mnt systemctl disable docker.service docker.socket`,
  then boot normally with the provider block still active. In the console run

  ```bash
  set -euo pipefail
  cd <APP_DIR>
  systemctl disable docker.service docker.socket
  touch FENCED
  systemctl start docker
  docker compose down
  containers=$(docker ps -a --format '{{.Names}}')
  if grep -Eq '^openinflowwww-(relay|app)$' <<<"$containers"; then exit 1; fi
  remaining=$(docker compose ps -aq)
  test -z "$remaining"
  ```

  Keep the provider block in place on any error. Only after both checks pass
  may you reopen networking for the copy. Leave `FENCED` in place until the
  other box is stopped and the restored data has passed verification.

## 6. Failover (the primary is gone)

1. **Human:** stop the primary in the provider's panel, even if it looks dead,
   and keep it off until failback (section 5).
2. Extract the newest bundle into a private scratch dir and verify it:
   `umask 077; B=$(mktemp -d); zstd -dc /root/backups/hourly/<bundle> | tar -xf - -C "$B"`.
   If the standby is lost too, `rclone copy gdrive:backups/<bundle> .` first.
   ```bash
   python3 - "$B" <<'VERIFY'
   import hashlib, json, os, sqlite3, sys
   root = sys.argv[1]
   m = json.load(open(os.path.join(root, "manifest.json")))
   def sha(p):
       h = hashlib.sha256()
       with open(p, "rb") as f:
           for b in iter(lambda: f.read(1 << 20), b""):
               h.update(b)
       return h.hexdigest()
   have = {os.path.relpath(os.path.join(d, f), root) for d, _, fs in os.walk(root) for f in fs} - {"manifest.json"}
   bad = sorted(set(m["files"]) ^ have) + sorted(f for f in set(m["files"]) & have if sha(os.path.join(root, f)) != m["files"][f])
   c = sqlite3.connect(f"file:{root}/chatterly.db?mode=ro&immutable=1", uri=True)
   ok = c.execute("pragma integrity_check").fetchone()[0] == "ok"
   counts = {t: c.execute(f'select count(*) from "{t}"').fetchone()[0] for t in m["row_counts"]}
   if bad or not ok or counts != m["row_counts"]:
       sys.exit(f"bundle BAD: files={bad} integrity_ok={ok} counts_match={counts == m['row_counts']}")
   print("bundle ok, git", m["git_sha"])
   VERIFY
   ```
   Not ok: try the previous bundle; never restore a bad one.
3. In `<APP_DIR>` on the standby:
   1. `git checkout --detach "$(cat "$B/GIT_SHA")"`.
   2. Move the standby's own `.env` / override / DB aside.
   3. Copy in `$B/chatterly.db` to `service/data/` (drop any `-wal`/`-shm`
      beside it), `$B/service/*` to `service/`, `$B/.env`, and an override
      sized for this box.
4. **Hold every send that is due.** The old primary may already have made the
   ones due since the bundle, and the ones overdue at the bundle's time. Run on
   the host DB before the relay starts: save the SQL as `hold.sql`, then
   `python3 -c "import sqlite3; sqlite3.connect('service/data/chatterly.db').executescript(open('hold.sql').read())"`;
   dry-run with the same `where` as a `select count(*)` first. Held jobs show as
   errors with `failover-hold`; a human resends any that never went out.
   ```sql
   update scheduled_jobs set status='error', last_error='failover-hold <STAMP>'
    where status in ('pending', 'running') and kind != 'scrape_chats'
      and datetime(run_at) <= datetime('now');
   pragma wal_checkpoint(TRUNCATE);
   ```
5. `rm -f <APP_DIR>/FENCED`, then start from the standby images:
   `docker tag openinflowwww-relay:<sha12> openinflowwww-relay:latest` (same for the app),
   then `docker compose up -d --no-build --force-recreate`, then wait for `(healthy)`.
6. TLS and routing are separate from the stack: copy `$B/proxy/` route, cert and
   key into the standby proxy's own config (paths of that proxy, not of
   `<APP_DIR>`) and reload it. Check:
   `curl --resolve <DOMAIN>:443:127.0.0.1 https://<DOMAIN>/login` → 200, verify 0.
   Then `rm -rf "$B"`.
7. **Human:** point `<DOMAIN>`'s A record(s) at `<STANDBY_IP>` (TTL 300).
   - If nobody can change DNS, keep a second hostname whose DNS already points
     at the standby (normally a redirect to `<DOMAIN>`) and switch its route to
     the stack. That is the emergency door.

Data loss: writes after the bundle's stamp, at most ~65 min (hourly + jitter +
run). Messages that fans sent in the gap are still on OnlyFans.

## 7. Failback

1. **Human + agent:** bring the primary back isolated (section 5, "a box that
   died with the stack running"): Docker disabled at boot, relay and app
   removed, `FENCED` present, `docker ps` shows neither.
2. On the standby, do a checkpointed stop (2.3), then `docker compose down` and
   `echo "$(date -u +%FT%TZ) failback" > <APP_DIR>/FENCED`. Fold in any WAL
   left on the host (2.3). Stop if the checkpoint fails or a nonempty WAL remains.
   From here no box sends until step 5.
3. On the standby, stage a bundle from the stopped DB and send it:
   `umask 077; T=$(mktemp -d); cp service/data/chatterly.db "$T/"`, then run the
   lines of 2.1 from `mkdir -p "$T/service" "$T/proxy"` through `MANIFEST` in
   `<APP_DIR>`, then
   `tar -cf - -C "$T" . | zstd -T3 -3 | ssh root@<PRIMARY_IP> 'umask 077; mkdir -p /root/failback && zstd -d | tar -xf - -C /root/failback'`.
   Uncompressed it took ~10 min for 1.56 GB.
4. On the primary, run the `VERIFY` check of section 6 step 2 with
   `B=/root/failback`. It must print `bundle ok`. If its git sha differs from
   the primary's `git rev-parse HEAD`, stop and ask.
5. On the primary, in `<APP_DIR>`:
   1. `rm -f service/data/chatterly.db-wal service/data/chatterly.db-shm`:
      they belong to the primary's stale DB and must not be replayed into the copy.
   2. `K=/root/pre-failback-$(date -u +%Y%m%dT%H%M%SZ); mkdir -m 700 "$K"` and
      move `service/data/chatterly.db`, `service/sessions`, `service/secrets`
      and `service/proxies.json` into it.
   3. Copy `/root/failback/chatterly.db` to `service/data/` and
      `/root/failback/service/*` to `service/`. Keep the primary's own `.env`,
      override and proxy config.
   4. `systemctl enable docker.service docker.socket`, `rm FENCED`, then
      `docker compose up -d --no-build` and wait for `(healthy)`.
6. While DNS moves back, the standby's proxy forwards `<DOMAIN>` to
   `https://<PRIMARY_IP>` (a bridge route). **Human:** point DNS back.
   Remove the bridge ~30 min later. The standby keeps `FENCED` until the next
   failover.
7. Retention: once the primary has sent a fresh hourly bundle (2.4 check ok),
   `rm -rf /root/failback` and the standby's `$T`. Delete `$K` after 7 days;
   it holds sessions and secrets.

## 8. Example timings (one measured drill)

These come from one run, so read them as examples: 5 Creators, ~250k
messages, a 1.5 GB DB.

| Step | Measured |
|---|---|
| Hourly bundle | 205 MB in 59 s (DB copy 11 s) |
| Restore + verification (30 files, integrity, counts) | 38 s |
| Crash → healthy on the standby (fresh bundle, standby images) | 1 min 43 s |
| Inbound messages ingested on the standby, first 6 min | 351 |
| Standby image copy | 106 s |
| Standby load during the rehearsal | load1 peak 1.87; neighbour sites p50 33-64 ms, all 200 |
| Public downtime when nobody could change DNS | 31 min (served on the emergency door meanwhile) |
| Failback copy uncompressed (use zstd) | ~10 min for 1.56 GB |

The lesson: the restore takes minutes, while DNS access decides the downtime.
Make sure whoever is on call can change the A record, or keep the emergency door.

## 9. Incident playbook

For each incident: symptom → diagnose → fix → verify. Commands run on the
primary unless marked.

| Symptom | Diagnose | Fix | Verify |
|---|---|---|---|
| Site 502 / timeout | `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3001/login` (app); `curl -s http://127.0.0.1:8787/livez` (relay); `docker ps -a`; the proxy's logs; `openssl s_client -connect 127.0.0.1:443 -servername <DOMAIN> \| openssl x509 -noout -enddate` | App down: `docker compose restart openinflowwww-app`. Proxy down: start it. Cert expired: check port 80 reaches the box for ACME. ssh fails too: row "Primary unreachable" | `https://<DOMAIN>/login` → 200 |
| Relay unhealthy / restart loop | `docker inspect -f '{{.State.Health.Status}} {{.RestartCount}} oom={{.State.OOMKilled}}' openinflowwww-relay`; `docker logs --tail 200 openinflowwww-relay \| grep -iE 'error\|traceback'` | Booting < 3 min: wait. OOM: restart and raise the limit only with the owner. After a deploy: roll back (last row). Else `docker compose restart openinflowwww-relay` once | `(healthy)`, `/livez` 200, ingest lines in the log |
| High CPU / slow | `docker stats --no-stream`; `ps -eo pcpu,args --sort=-pcpu \| head` | The backup's DB copy (~1 core, ~11 s): wait. Relay pinned > 15 min: restart once | `/login` < 1 s |
| Disk full | `df -h /; docker system df; du -sh /root/backups/*` | `docker image prune -f`, `docker builder prune -f`, `journalctl --vacuum-size=500M`. Never delete `service/`, the bundles, or volumes | `df` < 80 % |
| DB locked / corrupt | `pragma quick_check` in-container (read-only) | Locked now and then: normal. Corrupt: **ask first** (a restore loses writes since the bundle). Then restore the newest bundle's DB after `compose down`, keeping the bad file | `quick_check` ok; counts ≈ manifest |
| Backups stale | the staleness check; `systemctl status <backup unit>`; its log | Unit stuck in `activating` with an `rsync` child: `systemctl kill` it and run it once more. Standby unreachable: tell the owner | check ok, newest < 2 h |
| Drive copy failing | `rclone lsd gdrive:` | `invalid_grant` / expired: rerun the one-command link (section 3) from a laptop with a browser | a new file in the Drive folder |
| Primary unreachable | `curl` + `ssh -o ConnectTimeout=10` from outside, again after 5 min | Came back on its own: if the standby runs the stack, isolate the primary now (section 5) and ask. Never start it while unsure where the stack runs. Still down: failover (section 6) | probe 200 from the expected IP |
| A Creator disconnected | `docker logs --since 30m openinflowwww-relay \| grep -iE '401\|expired'` | A human logs the Creator in again in the app (normal OnlyFans state) | that Creator's ingest lines resume |
| Bad deploy | `git reflog -5` | Back up; `git reset --hard <PREV>`; `docker compose build`; checkpointed stop (2.3); `docker compose up -d --no-build`. The DB stays (boot migrations only add) | health checks above |

## 10. When to stop and ask the human

- **Anything that can lose data:** a DB restore, deleting under `service/` or the
  bundles, or deleting a `-wal` beside a DB you keep.
- **Anything that could start a second relay:** a `FENCED` file, the other box
  still running a relay, or not knowing where the stack is live.
- **Anything that needs a human login:** the provider's panel, DNS, an OnlyFans
  re-login, or the Google token.
- **Payments**, billing and API keys.
- **The same fix failing twice**, or a fix that needs a code change.
