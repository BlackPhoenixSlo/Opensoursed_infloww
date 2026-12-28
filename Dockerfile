# syntax=docker/dockerfile:1.6
#
# OF Relay — runtime image (Python).
#
# Mirrors what `./scripts/start.sh` boots natively as `venv/bin/uvicorn
# service.server:app`, but inside a container so the same artefact runs on
# your laptop, on a $5/mo VPS (Hetzner / DO / Vultr), or on Railway/Fly.
#
# Companion image: app/Dockerfile builds the Next.js /inbox UI.
# Wired together in docker-compose.yml at the repo root.
#
# What is NOT included: a browser (no Chromium), capture scripts, the dev
# `--reload` watcher. Auth state arrives via the loginExtensionMulti
# paste-curl flow, or the served Browserbase login (service/remote_login.py),
# which drives a REMOTE browser over CDP with the playwright client only.

FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# The base image ships the stdlib without .pyc and PYTHONDONTWRITEBYTECODE keeps
# the relay from writing any, so every start would compile it from source.
RUN python -m compileall -q "$(python -c 'import sysconfig; print(sysconfig.get_path("stdlib"))')"

# curl_cffi ships pre-built libcurl-impersonate wheels for linux/amd64 +
# linux/arm64, so no compiler toolchain is needed. ca-certificates is for
# OF + proxy TLS verification. curl backs the HEALTHCHECK below. ffmpeg
# (+ ffprobe) is used by the vault-thumbnail extractor in server.py to
# pull 12 frames out of source mp4s when the UI's VaultPicker hovers a
# video tile.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl ffmpeg \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# NudeNet 640m weights for the Jev v8 vault flags (service/vault_jev.py). The
# md5 is the file the bench measured; a different file fails the build here
# rather than moving answers in prod (vault_jev re-checks it at load). The
# release asset (v3.4-weights/640m.onnx, 103,538,690 B) is fetched through the
# API: the plain releases/download URL answered anonymous curl with a login
# redirect (2026-11-11). Above requirements.txt: a deps bump must not refetch
# 100 MB of weights.
ARG NUDENET_640M_URL=https://api.github.com/repos/notAI-tech/NudeNet/releases/assets/176832019
ARG NUDENET_640M_MD5=d04bbbd55428dc307b379ae1dfa55314
RUN mkdir -p /app/models \
 && curl -fsSL --retry 3 -H "Accept: application/octet-stream" "$NUDENET_640M_URL" \
      -o /app/models/nudenet-640m.onnx \
 && echo "$NUDENET_640M_MD5  /app/models/nudenet-640m.onnx" | md5sum -c -
ENV NUDENET_640M_PATH=/app/models/nudenet-640m.onnx

# Install deps first so the layer caches across code edits.
COPY requirements.txt ./
RUN grep -v '^hypothesis==' requirements.txt > /tmp/req.txt && pip install -r /tmp/req.txt \
 && python -c 'from sqlalchemy.util import has_compiled_ext; has_compiled_ext(raise_=True)'

# Copy the whole service package in one shot. The synced tree is already
# curated: dev/live-test drivers (_drive_*/_test_*/_send_*), capture scripts,
# the test suite, secrets (.session_secret/.chatter_secret) and *.db files are
# all excluded by the deploy filter and .dockerignore.
#
# ⚠️ DO NOT go back to a per-file allowlist. One lived here and crashed boot
# every time a new module landed; the deploy repo replaced it with this single
# COPY, that fix was never back-ported, and on 2026-08-21 the first commit to
# touch this file synced the allowlist back over it — server.py imports 32
# modules it did not list, so the relay died on `ModuleNotFoundError:
# account_health` and took the app container down with it. The whole automations engine
# (automation_executor, webhook_dispatch, funnels_api, the automations/ package)
# has to be in the image, and an allowlist cannot keep up with that by hand.
COPY service/ service/
# The Fansly runtime. service/fansly_backend.py puts HERE.parent/"fansly" (i.e.
# /app/fansly) on sys.path and imports fansly_client / fansly_shim from there;
# without it the Fansly backend can't load. Five explicit files, NEVER the
# whole folder: fansly/ also holds capture tooling, .har captures and
# sessions/session.json (a live auth token) — see .dockerignore.
COPY fansly/fansly_client.py fansly/fansly_shim.py fansly/fansly_signer.py \
     fansly/fansly_vault.py fansly/fansly_ws.py fansly/
COPY fanvue/fanvue_chats.py fanvue/fanvue_client.py fanvue/fanvue_dm.py fanvue/fanvue_earnings.py fanvue/fanvue_grant.py \
     fanvue/fanvue_ids.py fanvue/fanvue_lists.py fanvue/fanvue_mass.py fanvue/fanvue_notes.py fanvue/fanvue_poll.py \
     fanvue/fanvue_promos.py \
     fanvue/fanvue_shim.py fanvue/fanvue_subscribers.py fanvue/fanvue_vault.py fanvue/fanvue_webhook.py fanvue/
COPY privacy/privacy_client.py privacy/privacy_shim.py privacy/privacy_ws.py \
     privacy/fixture_guard.py privacy/secret_mask.py privacy/
COPY loyalfans/loyalfans_client.py loyalfans/loyalfans_ids.py loyalfans/loyalfans_poll.py loyalfans/loyalfans_refused.py \
     loyalfans/loyalfans_session.py loyalfans/loyalfans_shim.py loyalfans/loyalfans_socket.py loyalfans/loyalfans_thread.py loyalfans/
# After the last .py COPY, for the same reason.
RUN python -m compileall -q .

# Persistent state lives outside the image so a rebuild never wipes your
# auth or your event history. Volume targets:
#   /app/service/sessions   — captured OF sessions (loginExtensionMulti output)
#   /app/service/proxies.json — proxy registry
#   /app/service/data/        — SQLite event store, a directory so the WAL + SHM
#                               SQLite creates beside chatterly.db are on the host
#                               too (compose sets DATABASE_URL to it)
RUN mkdir -p /app/service/sessions
# The login extension's interceptor, injected by the Browserbase login
# (remote_login.INTERCEPTOR_PATH) so its capture matches the extension's.
COPY loginExtensionMulti/interceptor.js loginExtensionMulti/

EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8787/livez > /dev/null || exit 1

# On SIGTERM uvicorn waits for open connections before the app's shutdown hook
# runs. The SIGTERM handler closes /events streams at once and refuses new
# composer sends (503 writes_paused), so 35 s lets a send already on the wire
# (OF client timeout 30 s) answer and be recorded instead of turning uncertain. Then the hook drains the automation
# runs that claimed a send (automation_executor.drain), the session registry
# (10 s) and the persist queue (5 s); the compose stop_grace_period covers all.
# An env var, so every `uvicorn` command in this image (the fleet override's
# too) gets it.
ENV UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN=35
ENV MALLOC_ARENA_MAX=2

# Single worker on purpose — SQLite write lock + the WebSocket pump is a
# module-level singleton. Production mode, no --reload.
CMD ["uvicorn", "service.server:app", "--host", "0.0.0.0", "--port", "8787"]
