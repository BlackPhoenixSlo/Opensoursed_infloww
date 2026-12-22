# Deploy Inflowwww on your own server

One script, run it **on the server itself** (e.g. Hostinger's browser terminal —
no laptop, no SSH). It installs Docker, pulls the code, and starts the dashboard.
It's idempotent: re-run anytime to update or to switch how it's exposed.

> Recommended host: a **Hostinger VPS with the *n8n* template** — it ships with
> Traefik already installed, which the https options below reuse for free TLS.
> A plain VPS works too (the default IP option needs nothing special).

The entry script lives at [`deploy/deploy-here.sh`](deploy-here.sh).

---

## Option 1 — Just works (plain http on your IP) ★ start here

Zero hassle. No domain, no DNS. Paste this and you get `http://<your-ip>:3000`:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/BlackPhoenixSlo/Opensoursed_infloww/main/deploy/deploy-here.sh)
```

- ✅ stable URL, instant, nothing to configure
- ⚠️ **no encryption** — the login/session token travels in clear text. Fine to
  get started; move to Option 2 or 3 for anything real.
- If the page doesn't open, allow the port: `ufw allow 3000/tcp` (or your
  provider's firewall panel). Pick another port with `PORT=8080 …`.

---

## Option 2 — Free https with DuckDNS ★ recommended

A real `https://` URL for **$0**, no domain purchase. DuckDNS gives free
subdomains that point at your server.

1. Make a subdomain at <https://www.duckdns.org> (e.g. `yourname`), set its IP to
   your server's IP.
2. Run:

```bash
DOMAIN=yourname.duckdns.org bash <(curl -fsSL https://raw.githubusercontent.com/BlackPhoenixSlo/Opensoursed_infloww/main/deploy/deploy-here.sh)
```

The script finds the box's Traefik, auto-detects its network + cert-resolver, and
gets a Let's Encrypt cert for your subdomain. Permanent, encrypted, fast.
*(Needs Traefik on the box — i.e. the n8n template.)*

> **Large vault uploads:** Traefik v3 cuts any request body still arriving after
> 60 s (entrypoint `readTimeout` default), so a big video on a normal uplink
> fails with **Bad Gateway**. Add this line to the box's Traefik `command:`
> (the n8n template keeps it in `/docker/traefik/docker-compose.yml`), then
> `docker compose up -d` there:
>
> ```yaml
> - --entrypoints.websecure.transport.respondingTimeouts.readTimeout=4h
> ```

---

## Option 3 — Your own domain

Same as Option 2 but with a domain you own. Add a DNS **A-record** for the host
(e.g. `app.yourdomain.com`) pointing at your server's IP, then:

```bash
DOMAIN=app.yourdomain.com bash <(curl -fsSL https://raw.githubusercontent.com/BlackPhoenixSlo/Opensoursed_infloww/main/deploy/deploy-here.sh)
```

---

## Bonus — throwaway https link, no DNS

For a quick demo without any domain. Gives a random Cloudflare URL that **changes
on every restart**:

```bash
TUNNEL=1 bash <(curl -fsSL https://raw.githubusercontent.com/BlackPhoenixSlo/Opensoursed_infloww/main/deploy/deploy-here.sh)
```

---

## Quick reference

| Goal | Command prefix | URL | TLS |
|---|---|---|---|
| Just works | *(none)* | `http://<ip>:3000` | ❌ |
| Free + secure + stable | `DOMAIN=you.duckdns.org` | `https://you.duckdns.org` | ✅ |
| Own brand | `DOMAIN=app.yourdomain.com` | `https://app.yourdomain.com` | ✅ |
| Throwaway demo | `TUNNEL=1` | random `*.trycloudflare.com` | ✅ (ephemeral) |

Other env vars: `PORT=` (host port for Option 1), `DEEPSEEK_API_KEY=` (bake in an
AI key — optional, the dashboard runs without it), `REPO_URL=`/`BRANCH=` (deploy a
fork), `DIR=` (install path).

Secrets: put `DEEPSEEK_API_KEY` and `INFLOWW_PROXIES` (proxy pool,
comma-separated `host:port:user:pass`, see `docs/proxies.md`) in the untracked
`.env` next to `docker-compose.yml` on the VPS and fill them there. Never commit
them; `service/.env.example` lists every variable with empty values.

After it's up, open the URL and connect an OnlyFans account by capturing your
session with the Chrome extension in `loginExtensionMulti/` (see its README).

## Phone alerts when the server is in trouble (Telegram)

A small watchdog runs on the server every 3 minutes and messages you only when
something changes: site down, container unhealthy, disk filling, CPU throttled
by the host, and again when it recovers. Run these from your laptop (repo
checked out, root SSH to the server works):

1. In Telegram, talk to **@BotFather**, send `/newbot`, copy the token it gives you.
2. Install the watchdog (put your own site and container names):
   ```bash
   scripts/watchdog.sh root@<server-ip> install --url https://you.duckdns.org/
   ```
   Leave out `--containers "a b"` to watch every container running right now.
3. Connect Telegram:
   ```bash
   scripts/watchdog.sh root@<server-ip> telegram
   ```
   Paste the token and wait for the prompt. Open your new bot, press **Start**
   and send it `hi`. Confirm the chat shown in the terminal to send a
   Telegram test alert. It prints `✅ delivered` or `❌ not delivered`.

Run `scripts/watchdog.sh root@<server-ip> status` to see the probe settings,
masked channel settings, and last five alert log lines. Use `… test` to test
all configured channels and `… install --url …` to change what is watched.
WhatsApp (`… whatsapp`) and a JSON webhook (`… webhook`, requires `jq` on the
server) each test their own channel during setup.
Settings live in `/root/fastt/watchdog.env` on the server.

Two boxes (a primary plus a backup/standby, with hourly backups, a daily Google
Drive copy, a boot fence, and failover/failback steps): see [`docs/two-box.md`](../docs/two-box.md). To check
a Drive copy without touching the live stack, see
[`host-backup/README.md`](host-backup/README.md).
