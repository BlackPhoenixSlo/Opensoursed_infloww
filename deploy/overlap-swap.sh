#!/usr/bin/env bash
# deploy/overlap-swap.sh --relay <container> --app <container> --name <stack> --host <h> [--host <h>...] --relay-port <p>
#     --app-port <p> --alt-offset <n> --out <traefik file> [--resolver <r>] [--middleware <m>...] [--probe-base <url>]
# From the compose dir, new images built: replaces "stop relay; up -d". New relay + app copies start beside the old ones on
# the alt ports, Traefik (deploy/traefik_stack.py file) moves traffic, then the old ones stop. Unsafe → classic stop → up.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOCK="${OI_SWAP_LOCK:-/run/oi-overlap-swap.lock}"
LOCK_WAIT_S="${OI_SWAP_LOCK_WAIT_S:-1800}"
MEMINFO="${OI_SWAP_MEMINFO:-/proc/meminfo}"
READY_TRIES="${OI_SWAP_READY_TRIES:-150}"
DOWN_MAX_S="${OI_SWAP_DOWN_MAX_S:-300}"
# traefik_stack.py health check: 2 intervals of 2 s + 1 s timeout; a server still routed answers sends 503 on SIGTERM.
MARKOUT_S=5
PROBE_S=20
BIO_SVC=openinflowwww-bio

RELAY= APP= NAME= OUT= RPORT= APORT= OFF= RESOLVER=letsencrypt PROBE_BASE=
HOSTS=() MWS=()
while [ $# -gt 1 ]; do
  case "$1" in
    --relay) RELAY="$2";; --app) APP="$2";; --name) NAME="$2";; --out) OUT="$2";; --host) HOSTS+=("$2");;
    --middleware) MWS+=("$2");; --relay-port) RPORT="$2";; --app-port) APORT="$2";; --alt-offset) OFF="$2";;
    --resolver) RESOLVER="$2";; --probe-base) PROBE_BASE="$2";;
    *) break;;
  esac
  shift 2
done
if [ $# -gt 0 ] || [ -z "$RELAY" ] || [ -z "$APP" ] || [ -z "$NAME" ] || [ -z "$OUT" ] || [ -z "$RPORT" ] \
   || [ -z "$APORT" ] || [ -z "$OFF" ] || [ "${#HOSTS[@]}" = 0 ]; then
  sed -n '2,3p' "$0" | sed 's/^# \{0,1\}/usage: /' >&2
  exit 2
fi
PROBE_BASE="${PROBE_BASE:-https://${HOSTS[0]}}"
NEXT_R="$RELAY-next" NEXT_A="$APP-next"
RALT=$(( RPORT + OFF )) AALT=$(( APORT + OFF ))
BOTH=relay,relay-alt,app,app-alt

say() { printf 'overlap-swap %s: %s\n' "$RELAY" "$*"; }

FACTS_PY='import json, os, shlex, subprocess, sys
c, port, pre = sys.argv[1:4]
p = subprocess.run(["docker", "inspect", c], capture_output=True, text=True)
if p.returncode:
    sys.exit(1)
d = json.loads(p.stdout)[0]
cfg, hc = d.get("Config") or {}, d.get("HostConfig") or {}
env = dict(e.split("=", 1) for e in cfg.get("Env") or [] if "=" in e)
db = env.get("DATABASE_URL", "").partition(":///")[2] or "/app/service/data/chatterly.db"
m = next((m for m in d.get("Mounts") or [] if m.get("Destination") == os.path.dirname(db)), {})
cport = next((k.split("/")[0] for k, bs in (hc.get("PortBindings") or {}).items() for b in bs or [] if b.get("HostPort") == port), "")
out = {"svc": (cfg.get("Labels") or {}).get("com.docker.compose.service", ""), "img": cfg.get("Image", ""),
       "running": int(bool((d.get("State") or {}).get("Running"))), "mem": hc.get("Memory") or 0, "db": db,
       "data_type": m.get("Type", ""), "data_src": m.get("Source", ""), "cport": cport, "lock": env.get("RELAY_LEADER_LOCK", "1")}
for k, v in out.items():
    print(f"{pre}{k}={shlex.quote(str(v))}")'

TARGET_PY='import json, os, shlex, subprocess, sys
rsvc, asvc, out_env = sys.argv[1:4]
p = subprocess.run(["docker", "compose", "config", "--format", "json"], capture_output=True, text=True)
if p.returncode or not p.stdout.strip():
    sys.exit(1)
cfg = json.loads(p.stdout)
svcs = cfg.get("services") or {}
r = svcs.get(rsvc) or {}
def to_env(e):
    if isinstance(e, list):
        return {k: v.replace("$$", "$") for x in e if "=" in x for k, v in [x.split("=", 1)]}
    return {k: str(v).replace("$$", "$") for k, v in (e or {}).items() if v is not None}
renv, aenv = to_env(r.get("environment")), to_env((svcs.get(asvc) or {}).get("environment"))
db = renv.get("DATABASE_URL", "").partition(":///")[2] or "/app/service/data/chatterly.db"
m = next((v for v in r.get("volumes") or [] if isinstance(v, dict) and v.get("target") == os.path.dirname(db)), {})
with open(out_env, "w") as f:
    json.dump({"relay": renv, "app": aenv}, f)
out = {"db": db, "data_type": m.get("type", ""), "data_src": m.get("source", ""),
       "lock": renv.get("RELAY_LEADER_LOCK", "1")}
for k, v in out.items():
    print(f"T_{k}={shlex.quote(str(v))}")'

CLONE_PY='import json, os, subprocess, sys, urllib.parse
c, name, alt, cport, relay, rsvc, env_file, role = (sys.argv[1:] + ["", "", "", ""])[:8]
def j(*a):
    return json.loads(subprocess.run(["docker", *a], check=True, capture_output=True, text=True).stdout)[0]
d = j("inspect", c)
cfg, hc = d["Config"], d["HostConfig"]
img = j("image", "inspect", d["Image"]).get("Config") or {}
base = set(img.get("Env") or [])
ip = next((b.get("HostIp") or "127.0.0.1" for k, bs in (hc.get("PortBindings") or {}).items() if k.split("/")[0] == cport for b in bs or []), "127.0.0.1")
a = ["create", "--name", name, "-p", f"{ip}:{alt}:{cport}"]
env_map = dict(e.split("=", 1) for e in cfg.get("Env") or [] if "=" in e and e not in base)
if env_file and role and os.path.exists(env_file):
    target_env = (json.load(open(env_file)) or {}).get(role)
    if isinstance(target_env, dict):
        env_map = target_env
a += [x for k, v in env_map.items() for x in ("-e", f"{k}={v}")]
for m in d.get("Mounts") or []:
    if m.get("Type") in ("bind", "volume"):
        src = m["Source"] if m["Type"] == "bind" else m["Name"]
        a += ["--mount", "type=%s,src=%s,dst=%s" % (m["Type"], src, m["Destination"]) + ("" if m.get("RW", True) else ",readonly")]
if hc.get("Memory"):
    a += ["--memory", str(hc["Memory"])]
if hc.get("NanoCpus"):
    a += ["--cpus", str(hc["NanoCpus"] / 1e9)]
for u in hc.get("Ulimits") or []:
    a += ["--ulimit", "%s=%s:%s" % (u["Name"], u["Soft"], u["Hard"])]
lc = hc.get("LogConfig") or {}
if lc.get("Type"):
    a += ["--log-driver", lc["Type"]] + [x for k, v in (lc.get("Config") or {}).items() for x in ("--log-opt", f"{k}={v}")]
if cfg.get("StopTimeout"):
    a += ["--stop-timeout", str(cfg["StopTimeout"])]
rp = hc.get("RestartPolicy") or {}
if rp.get("Name") not in (None, "", "no"):
    a += ["--restart", rp["Name"] + (":%d" % rp["MaximumRetryCount"] if rp.get("MaximumRetryCount") else "")]
env = dict(e.split("=", 1) for e in cfg.get("Env") or [] if "=" in e)
env.update(env_map)
link = ["--link", "%s:%s" % (relay, urllib.parse.urlsplit(env.get("RELAY_URL", "")).hostname or rsvc)] if relay else []
nets = list(((d.get("NetworkSettings") or {}).get("Networks") or {}))
if nets:
    a += ["--network", nets[0]] + link
a.append(cfg["Image"])
if cfg.get("Cmd") != img.get("Cmd"):
    a += cfg.get("Cmd") or []
subprocess.run(["docker", *a], check=True, stdout=subprocess.DEVNULL)
for n in nets[1:]:
    subprocess.run(["docker", "network", "connect", *link, n, name], check=True)'

DRAIN_PY='import json, sys, urllib.request as u; d = json.load(u.urlopen(u.Request("http://127.0.0.1:%s/_local/drain" % sys.argv[1], data=b"", method="POST"), timeout=110)); ok = bool(d.get("drained")); print("drained=%d inflight=%s" % (ok, d.get("runs_inflight"))); sys.exit(0 if ok else 1)'
CKPT_PY='import sqlite3, sys; print(sqlite3.connect(sys.argv[1], timeout=30).execute("pragma wal_checkpoint(TRUNCATE)").fetchone())'

T="$(mktemp -d)"
MAIN=$$
PHASE=pre
probe() {
  local since="" a r
  while :; do
    a="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$PROBE_BASE/login" 2>/dev/null)"
    r="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$PROBE_BASE/admin/chats/recent" 2>/dev/null)"
    case "$a/$r" in [23][0-9][0-9]/2[0-9][0-9] | [23][0-9][0-9]/40[13]) since="";;
    *)
      [ -n "$since" ] || since=$(date +%s)
      say "probe: login $a, inbox $r, down $(( $(date +%s) - since )) s"
      if [ $(( $(date +%s) - since )) -ge "$DOWN_MAX_S" ] && [ ! -e "$T/down" ]; then
        : > "$T/down"
        kill -USR1 "$MAIN" 2>/dev/null
      fi;;
    esac
    sleep "$PROBE_S" >/dev/null 2>&1
  done
}

finish() {
  local rc="$1"
  PHASE=done
  kill "$PP" 2>/dev/null; wait "$PP" 2>/dev/null
  if [ -e "$T/down" ]; then
    say "site down >= ${DOWN_MAX_S} s during the swap: roll back (public-sync Roll back)"
    rc=4
  fi
  rm -rf "$T"
  say "done rc=$rc"
  exit "$rc"
}

# classic and the copies' retirement finish their step first: stopping either half-way leaves no relay up.
on_down() {
  local why="site down >= ${DOWN_MAX_S} s"
  case "$PHASE" in
    pre) say "$why before the swap touched anything"; finish 4;;
    copies) drop_temp "$why";;
    routed) drop_temp "$why" 1;;
    alt) keep_temp "$why";;
    back)
      PHASE=done
      say "abort: $why during final handover; restoring $NEXT_R/$NEXT_A"
      docker start "$NEXT_R" "$NEXT_A" >/dev/null 2>&1
      render relay-alt,app-alt >/dev/null 2>&1 || true
      finish 4;;
  esac
}
trap on_down USR1
probe & PP=$!

facts() { local f; f="$(python3 -I -c "$FACTS_PY" "$1" "$2" "$3")" && eval "$f"; }

render() {
  local a=() x
  for x in "${HOSTS[@]}"; do a+=(--host "$x"); done
  for x in ${MWS[@]+"${MWS[@]}"}; do a+=(--middleware "$x"); done
  python3 "$HERE/traefik_stack.py" --name "$NAME" "${a[@]}" --relay-port "$RPORT" --app-port "$APORT" \
    --alt-offset "$OFF" --resolver "$RESOLVER" --servers "$1" --out "$OUT" && say "traefik: $1"
}

ready() {
  local i
  for i in $(seq 1 "$READY_TRIES"); do
    curl -fsS --max-time 3 -o /dev/null "$1" 2>/dev/null && return 0
    sleep 2
  done
  return 1
}

predrain() {
  local r rc=0
  r="$(timeout -k 10 120 docker exec "$1" python3 -c "$DRAIN_PY" "$R_cport" 2>&1)" || rc=$?
  say "predrain $1: $(printf %s "$r" | tr '\n' ' ')"
  if [ "$rc" != 0 ]; then
    return "$rc"
  fi
  case "$r" in *drained=1*) return 0;; *) return 1;; esac
}

classic() {
  local bio=
  say "classic stop → up: $1"
  say "checkpoint $(timeout -k 10 60 docker exec "$RELAY" python3 -c "$CKPT_PY" "$R_db" 2>&1 | tr '\n' ' ')"
  timeout -k 10 300 docker compose stop "$R_svc" || return
  timeout -k 10 600 docker compose up -d "$R_svc" "$A_svc" || return
  if docker compose config --services 2>/dev/null | grep -qx "$BIO_SVC"; then
    timeout -k 10 300 docker compose up -d --no-build "$BIO_SVC" || return
  fi
  local probe_path=/readyz code
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://127.0.0.1:$RPORT/readyz" 2>/dev/null)"
  [ "$code" != 404 ] || probe_path=/livez
  ready "http://127.0.0.1:$RPORT$probe_path" && ready "http://127.0.0.1:$APORT/login" || {
    say "classic replacement $RELAY/$APP never ready"
    return 1
  }
  if curl -fsS --max-time 3 "http://127.0.0.1:$RPORT/livez" 2>/dev/null \
     | python3 -I -c 'import json, sys; sys.exit("leader" not in json.load(sys.stdin))' 2>/dev/null; then
    leads || { say "classic replacement $RELAY never became leader"; return 1; }
  fi
}

drop_temp() {
  PHASE=done
  say "abort: $1"
  if ! render relay,app; then
    say "could not restore $OUT to relay,app: fix it by hand, then wait ${MARKOUT_S} s; docker stop $NEXT_R $NEXT_A; docker rm $NEXT_R $NEXT_A"
    finish 1
  fi
  if [ "${2:-0}" = 0 ]; then docker rm -f "$NEXT_R" "$NEXT_A" >/dev/null 2>&1
  else
    sleep "$MARKOUT_S"
    timeout -k 10 300 docker stop "$NEXT_R" "$NEXT_A" >/dev/null 2>&1
    docker rm -f "$NEXT_R" "$NEXT_A" >/dev/null 2>&1
  fi
  say "temp copies removed, $RELAY and $APP untouched"
  finish 1
}

keep_temp() {
  PHASE=done
  say "abort: $1; $NEXT_R and $NEXT_A keep serving. Fix or roll back $RELAY/$APP, then when they are ready:"
  say "  traefik_stack.py --servers $BOTH, then --servers relay,app; wait ${MARKOUT_S} s; docker stop $NEXT_R $NEXT_A; docker rm $NEXT_R $NEXT_A"
  finish 1
}

leads() {
  local i
  for i in $(seq 1 "$READY_TRIES"); do
    curl -fsS --max-time 3 "http://127.0.0.1:$RPORT/livez" 2>/dev/null \
      | python3 -I -c 'import json, sys; sys.exit(json.load(sys.stdin).get("leader") is not True)' 2>/dev/null && return 0
    sleep 2
  done
  return 1
}

if ! { exec 9>>"$LOCK"; } 2>/dev/null; then say "refused: cannot open $LOCK; nothing touched"; finish 3
elif ! flock -w "$LOCK_WAIT_S" 9; then say "refused: another stack holds $LOCK for > ${LOCK_WAIT_S} s; nothing touched, rerun"; finish 3; fi

if docker inspect "$NEXT_R" >/dev/null 2>&1 || docker inspect "$NEXT_A" >/dev/null 2>&1; then
  say "refused: $NEXT_R or $NEXT_A left from an earlier swap; finish or remove it first"
  finish 3
fi

R_svc=openinflowwww-relay A_svc=openinflowwww-app R_db=/app/service/data/chatterly.db R_running=0 A_running=0
facts "$RELAY" "$RPORT" R_
facts "$APP" "$APORT" A_
[ -n "$R_svc" ] || R_svc=openinflowwww-relay
[ -n "$A_svc" ] || A_svc=openinflowwww-app

why=
pb="$("$HERE/prebuild-db.sh" "$RELAY" ${R_img:+"$R_img"} 2>&1)"
printf '%s\n' "$pb"

T_ok=0 T_db= T_data_type= T_data_src= T_lock=1
if tf="$(python3 -I -c "$TARGET_PY" "$R_svc" "$A_svc" "$T/target-env.json" 2>/dev/null)"; then
  eval "$tf"
  T_ok=1
fi
avail_kb="$(awk '/^MemAvailable:/ {print $2}' "$MEMINFO" 2>/dev/null)"
if [ "$R_running" != 1 ] || [ "$A_running" != 1 ]; then why="$RELAY or $APP not running"
elif [ ! -e "$OUT" ]; then why="no traefik swap file $OUT (public-sync: Retry + two-server routing)"
else case "$pb" in *": ok, prebuild_s="*) ;; *) why="prebuild did not finish ok";; esac; fi
if [ -n "$why" ]; then :
elif ! curl -fsS --max-time 5 "http://127.0.0.1:$RPORT/livez" 2>/dev/null \
     | python3 -I -c 'import json, sys; sys.exit("leader" not in json.load(sys.stdin))' 2>/dev/null; then
  why="running relay has no leader lock (/livez without leader)"
elif [ "$R_lock" = 0 ]; then why="RELAY_LEADER_LOCK=0"
elif [ "$R_data_type" != bind ] || [ -z "$R_data_src" ]; then why="DB dir $(dirname "$R_db") is not a bind mount (${R_data_type:-none})"
elif [ "$T_ok" != 1 ]; then why="could not resolve target compose config"
elif [ "$T_lock" = 0 ]; then why="target compose sets RELAY_LEADER_LOCK=0"
elif [ "$T_db" != "$R_db" ]; then why="target compose DB path $T_db != $R_db"
elif [ "$T_data_type" != bind ] || [ "$T_data_src" != "$R_data_src" ]; then
  why="target compose DB mount ${T_data_type:-none}:${T_data_src:-?} != $R_data_src"
else
  LOCK_PY="import sys; sys.path.insert(0, '/app/service'); import relay_leader; print(relay_leader.lock_path('sqlite:///$R_db') or '')"
  N_lock_path="$(docker run --rm --network none --entrypoint python3 "$R_img" -c "$LOCK_PY" 2>/dev/null)" || N_lock_path=""
  R_lock_path="$(docker exec "$RELAY" python3 -c "$LOCK_PY" 2>/dev/null)" || R_lock_path=""
  if [ -z "$N_lock_path" ]; then why="new image $R_img has no leader lock"
  elif [ -z "$R_lock_path" ]; then why="could not read running relay leader lock path"
  elif [ "$R_lock_path" != "$N_lock_path" ]; then
    why="leader lock path changed ($R_lock_path != $N_lock_path)"
  elif [ -z "$R_cport" ] || [ -z "$A_cport" ]; then why="no host port $RPORT/$APORT on $RELAY/$APP"
  elif [ "$R_mem" = 0 ]; then why="relay has no mem_limit"
  elif [ -z "$avail_kb" ] || [ $(( avail_kb * 1024 )) -lt $(( R_mem + 1073741824 )) ]; then
    why="MemAvailable ${avail_kb:-?} kB < relay mem_limit $(( R_mem / 1048576 )) MiB + 1 GiB"
  fi
fi
if [ -n "$why" ]; then PHASE=classic; classic "$why"; finish $?; fi

say "overlap: $NEXT_R :$RALT, $NEXT_A :$AALT from $R_img"
PHASE=copies
python3 -I -c "$CLONE_PY" "$RELAY" "$NEXT_R" "$RALT" "$R_cport" "" "" "$T/target-env.json" relay || drop_temp "could not create $NEXT_R"
python3 -I -c "$CLONE_PY" "$APP" "$NEXT_A" "$AALT" "$A_cport" "$NEXT_R" "$R_svc" "$T/target-env.json" app || drop_temp "could not create $NEXT_A"
N_data_type= N_data_src=
facts "$NEXT_R" "" N_
if [ "$N_data_type" != bind ] || [ "$N_data_src" != "$R_data_src" ]; then
  docker rm -f "$NEXT_R" "$NEXT_A" >/dev/null 2>&1
  PHASE=classic
  classic "$NEXT_R data mount ${N_data_type:-none}:${N_data_src:-?} is not $RELAY's bind $R_data_src"
  finish $?
fi
docker start "$NEXT_R" "$NEXT_A" >/dev/null || drop_temp "could not start $NEXT_R/$NEXT_A"
ready "http://127.0.0.1:$RALT/readyz" && ready "http://127.0.0.1:$AALT/login" || drop_temp "$NEXT_R/$NEXT_A never ready"
PHASE=routed
render relay,relay-alt,app-alt || drop_temp "render with both relays failed" 1
# Traefik applies file changes async (2 s throttle); mark-out + predrain before it health-checks the new server left 0 UP servers (swap-proof, 0.8 s of 503s).
sleep "$MARKOUT_S"
render relay-alt,app-alt || drop_temp "mark-out of $RELAY/$APP failed" 1
PHASE=alt
predrain "$RELAY" || keep_temp "predrain of $RELAY did not finish"
sleep "$MARKOUT_S"
bio=
if docker compose config --services 2>/dev/null | grep -qx "$BIO_SVC"; then bio="$BIO_SVC"; fi
timeout -k 10 600 docker compose up -d --no-deps --no-build --force-recreate "$R_svc" "$A_svc" $bio || keep_temp "compose up failed"
ready "http://127.0.0.1:$RPORT/readyz" && ready "http://127.0.0.1:$APORT/login" || {
  docker stop "$RELAY" "$APP" >/dev/null 2>&1
  keep_temp "$RELAY/$APP never ready"
}
C_data_type= C_data_src= C_lock=1
facts "$RELAY" "$RPORT" C_
if [ "$C_data_type" != bind ] || [ "$C_data_src" != "$R_data_src" ] || [ "$C_lock" = 0 ]; then
  docker stop "$RELAY" "$APP" >/dev/null 2>&1
  keep_temp "recreated $RELAY mount/lock diverged (${C_data_type:-none}:${C_data_src:-?}, lock=$C_lock)"
fi
if ! curl -fsS --max-time 5 "http://127.0.0.1:$RPORT/livez" 2>/dev/null \
   | python3 -I -c 'import json, sys; sys.exit(json.load(sys.stdin).get("leader") is not False)' 2>/dev/null; then
  docker stop "$RELAY" "$APP" >/dev/null 2>&1
  keep_temp "recreated $RELAY is not a follower while $NEXT_R leads"
fi
render "$BOTH" || keep_temp "render with both servers failed"
sleep "$MARKOUT_S"
render relay,app || keep_temp "mark-out of $NEXT_R/$NEXT_A failed"
PHASE=back
predrain "$NEXT_R" || {
  say "abort: predrain of $NEXT_R did not finish; $RELAY/$APP serving, $NEXT_R/$NEXT_A kept alive out of rotation"
  finish 1
}
sleep "$MARKOUT_S"
rc=0
timeout -k 10 300 docker stop "$NEXT_R" "$NEXT_A" >/dev/null || rc=1
if ! leads || ! ready "http://127.0.0.1:$RPORT/readyz"; then
  docker start "$NEXT_R" "$NEXT_A" >/dev/null
  if ready "http://127.0.0.1:$RALT/readyz" && ready "http://127.0.0.1:$AALT/login" && render relay-alt,app-alt; then
    say "$RELAY not leader + ready after $NEXT_R stopped: $NEXT_R/$NEXT_A restarted and routed back; check $RELAY, roll back"
  else
    say "$RELAY not leader + ready after $NEXT_R stopped: could not restore $NEXT_R/$NEXT_A into rotation; fix $OUT and roll back"
  fi
  finish 1
fi
docker rm "$NEXT_R" "$NEXT_A" >/dev/null || rc=1
[ "$rc" = 0 ] || say "temp copies out of rotation but not removed: docker rm -f $NEXT_R $NEXT_A"
finish "$rc"
