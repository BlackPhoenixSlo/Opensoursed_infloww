from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / ".claude" / "skills" / "public-sync" / "SKILL.md"
GIB = 2 ** 30
MARKOUT_S = 2 * 2 + 1

DOCKER = r'''
import json, os, sys
st_path = os.environ["STATE"]
st = json.load(open(st_path))
a = sys.argv[1:]
def log(s):
    open(os.environ["CALLS"], "a").write(s + "\n")
def save():
    tmp = st_path + f".{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, st_path)
if a[0] == "inspect":
    c = st["containers"].get(a[-1])
    if c is None:
        sys.exit(1)
    print(json.dumps([c]))
    sys.exit(0)
if a[:2] == ["image", "inspect"]:
    print(json.dumps([{"Config": {"Env": ["PATH=/usr/bin"], "Cmd": ["serve"]}}]))
    sys.exit(0)
if a[:3] == ["compose", "config", "--services"]:
    print("\n".join(st["services"]))
    sys.exit(0)
if a[:4] == ["compose", "config", "--format", "json"]:
    if st.get("target_compose") is None:
        sys.exit(1)
    print(json.dumps(st["target_compose"]))
    sys.exit(0)
if a[0] == "exec" and "relay_leader.lock_path" in " ".join(a):
    print(st.get("running_lock_path", "/app/service/data/relay-leader.lock"))
    sys.exit(0)
log("docker " + " ".join(a))
if a[0] == "create":
    name = a[a.index("--name") + 1]
    src = name[:-len("-next")]
    c = json.loads(json.dumps(st["containers"][src]))
    c["Name"], c["Id"] = "/" + name, "f" * 64
    c["Config"]["Labels"] = {}
    if st.get("next_data_src"):
        c["Mounts"][0]["Source"] = st["next_data_src"]
    st["containers"][name] = c
    save()
elif a[0] == "start":
    for n in a[1:]:
        if n in st["containers"]:
            st["containers"][n]["State"]["Running"] = True
    save()
elif a[0] == "stop":
    for n in a[1:]:
        if n in st["containers"]:
            st["containers"][n]["State"]["Running"] = False
    save()
elif a[0] == "rm":
    for n in a[1:]:
        st["containers"].pop(n, None)
    save()
elif a[0] == "run":
    rc = st.get("new_image_rc", 0)
    if rc == 0 and "relay_leader.lock_path" in " ".join(a):
        print(st.get("new_lock_path", "/app/service/data/relay-leader.lock"))
    sys.exit(rc)
elif a[:2] == ["compose", "up"] and "--no-deps" in a:
    if st.get("recreate_data_src"):
        st["containers"]["oi-relay"]["Mounts"][0]["Source"] = st["recreate_data_src"]
        save()
    sys.exit(st.get("compose_up_rc", 0))
elif a[0] == "exec" and "_local/drain" in " ".join(a):
    target = a[1]
    if target in st.get("drain_fail", []):
        print("drained=0 inflight=2")
        sys.exit(1)
    print("drained=1 inflight=0")
'''

CURL = r'''
import json, os, sys
st = json.load(open(os.environ["STATE"]))
url = next(x for x in sys.argv[1:] if x.startswith("http"))
if url.startswith("https://"):
    after = st.get("down_after")
    down = after and any(c.startswith(after) for c in open(os.environ["CALLS"]).read().splitlines())
    code = st.get("inbox_code" if "/admin/" in url else "probe_code") or st.get("probe_code", "200")
    print("000" if down else code, end="")
    sys.exit(0)
open(os.environ["CALLS"], "a").write("curl " + url + "\n")
port = int(url.split(":")[2].split("/")[0])
if "-w" in sys.argv[1:]:
    if port == 8789 and not st.get("canon_ready", True):
        print("503", end="")
    else:
        print(st.get("readyz_code", "200"), end="")
    sys.exit(0)
if url.endswith("/livez"):
    calls_so_far = open(os.environ["CALLS"]).read().splitlines()
    recreated = any(c.startswith("docker compose up") for c in calls_so_far)
    if port == 8789 and recreated and not st.get("canon_ready", True):
        sys.exit(22)
    next_up = bool((st["containers"].get("oi-relay-next") or {}).get("State", {}).get("Running"))
    if port == 8789 and next_up and "canon_overlap_livez" in st:
        print(json.dumps(st["canon_overlap_livez"]))
    elif port == 8789 and next_up and "livez" not in st:
        print(json.dumps({"ok": True, "leader": False}))
    else:
        print(json.dumps(st.get("livez", {"ok": True, "leader": True})))
elif port in (8889, 3103) and not st.get("temp_ready", True):
    sys.exit(22)
elif port in (8789, 3003) and not st.get("canon_ready", True):
    sys.exit(22)
'''

SLEEP = '''#!/bin/sh
if [ "$1" = 20 ]; then /bin/sleep 0.05; else echo "sleep $1" >> "$CALLS"; fi
if [ "$1" = 2 ] && [ -n "${STUB_READY_SLEEP:-}" ]; then /bin/sleep "$STUB_READY_SLEEP"; fi
'''

FLOCK = '''#!/bin/sh
echo "flock $*" >> "$CALLS"
exit "${STUB_FLOCK_RC:-0}"
'''

TIMEOUT = '''#!/bin/sh
while [ $# -gt 0 ]; do case "$1" in -k) shift 2;; -*) shift;; *) shift; break;; esac; done
exec "$@"
'''

PREBUILD = '''#!/bin/sh
echo "prebuild $*" >> "$CALLS"
echo "prebuild $1: ${STUB_PREBUILD:-ok}, prebuild_s=3"
'''


def python3_wrapper() -> str:
    return f'''#!/bin/sh
case "$*" in *traefik_stack.py*)
  s=; prev=; for x in "$@"; do [ "$prev" = --servers ] && s="$x"; prev="$x"; done
  case ";${{STUB_RENDER_FAIL:-}};" in *";$s;"*) exit 1;; esac
  echo "render $s" >> "$CALLS";;
esac
exec {sys.executable} "$@"
'''


def container(name, svc, image, host_port, ctr_port, data_type="bind", env=()):
    return {
        "Id": name.ljust(64, "0"), "Name": "/" + name, "Image": "sha256:" + svc,
        "Config": {"Image": image, "Cmd": ["serve"], "StopTimeout": 120,
                   "Env": ["PATH=/usr/bin", "DATABASE_URL=sqlite+aiosqlite:////app/service/data/chatterly.db", "X=1", *env],
                   "Labels": {"com.docker.compose.service": svc, "com.docker.compose.project": "oi"}},
        "State": {"Running": True},
        "HostConfig": {"Memory": 4 * GIB, "NanoCpus": 3_000_000_000,
                       "RestartPolicy": {"Name": "unless-stopped", "MaximumRetryCount": 0},
                       "Ulimits": [{"Name": "nofile", "Soft": 65536, "Hard": 65536}],
                       "PortBindings": {f"{ctr_port}/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(host_port)}]},
                       "LogConfig": {"Type": "journald", "Config": {}}},
        "Mounts": [{"Type": data_type, "Source": "/root/oi/service/data", "Name": "oi_data",
                    "Destination": "/app/service/data", "RW": True}],
        "NetworkSettings": {"Networks": {"oi_default": {"Aliases": [name, svc]},
                                         "n8n_default": {"Aliases": [name, svc]}}},
    }


def make_box(tmp_path: Path, *, mem_avail_kb=12 * 1024 * 1024, data_type="bind", **state):
    d = tmp_path / "deploy"
    b = tmp_path / "bin"
    d.mkdir(parents=True)
    b.mkdir(parents=True)
    shutil.copy(ROOT / "deploy" / "overlap-swap.sh", d / "overlap-swap.sh")
    shutil.copy(ROOT / "deploy" / "traefik_stack.py", d / "traefik_stack.py")
    stubs = {d / "prebuild-db.sh": PREBUILD, b / "sleep": SLEEP, b / "flock": FLOCK, b / "timeout": TIMEOUT,
             b / "python3": python3_wrapper(),
             b / "docker": f"#!{sys.executable}\n" + DOCKER, b / "curl": f"#!{sys.executable}\n" + CURL}
    for p, text in stubs.items():
        p.write_text(text)
        p.chmod(0o755)
    (tmp_path / "meminfo").write_text(f"MemTotal: 16000000 kB\nMemAvailable: {mem_avail_kb} kB\n")
    (tmp_path / "traefik").mkdir()
    st = {"containers": {"oi-relay": container("oi-relay", "openinflowwww-relay", "oi-relay:latest", 8789, 8787, data_type),
                         "oi-app": container("oi-app", "openinflowwww-app", "oi-app:latest", 3003, 3001, data_type,
                                                     ["RELAY_URL=http://openinflowwww-relay:8787"])},
          "services": ["openinflowwww-relay", "openinflowwww-app", "openinflowwww-bio"],
          "target_compose": {"services": {
              "openinflowwww-relay": {
                  "environment": {"DATABASE_URL": "sqlite+aiosqlite:////app/service/data/chatterly.db", "X": "1"},
                  "volumes": [{"type": data_type, "source": "/root/oi/service/data", "target": "/app/service/data"}],
              },
              "openinflowwww-app": {
                  "environment": {"RELAY_URL": "http://openinflowwww-relay:8787", "X": "1"},
              },
          }}}
    st.update(state)
    (tmp_path / "state.json").write_text(json.dumps(st))
    return tmp_path


def run_swap(box: Path, *, install=True, env=None):
    out = box / "traefik" / "oi-swap.yml"
    if install:
        subprocess.run([sys.executable, str(ROOT / "deploy" / "traefik_stack.py"), "--name", "oi-swap", "--host",
                        "app.example.test", "--relay-port", "8789", "--app-port", "3003", "--alt-offset", "100",
                        "--out", str(out)], check=True)
    calls = box / "calls"
    calls.write_text("")
    e = {**os.environ, "PATH": f"{box / 'bin'}:{os.environ['PATH']}", "CALLS": str(calls),
         "STATE": str(box / "state.json"), "OI_SWAP_LOCK": str(box / "swap.lock"),
         "OI_SWAP_MEMINFO": str(box / "meminfo"), "OI_SWAP_READY_TRIES": "3", **(env or {})}
    p = subprocess.run(["bash", str(box / "deploy" / "overlap-swap.sh"), "--relay", "oi-relay", "--app", "oi-app",
                        "--name", "oi-swap", "--host", "app.example.test", "--relay-port", "8789", "--app-port", "3003",
                        "--alt-offset", "100", "--out", str(out)],
                       cwd=box, env=e, capture_output=True, text=True, timeout=60)
    return p.returncode, p.stdout + p.stderr, calls.read_text().splitlines(), out


SERVER = {"oi-relay": "relay", "oi-app": "app", "oi-relay-next": "relay-alt", "oi-app-next": "app-alt"}


def kills(call: str) -> set[str]:
    w = call.split()
    if w[:2] == ["docker", "compose"] and ("up" in w or "stop" in w):
        return {"relay", "app"}
    if w[:2] in (["docker", "stop"], ["docker", "rm"]):
        return {SERVER[x] for x in w[2:] if x in SERVER}
    return set()


def assert_never_kills_routed(calls):
    routed, unslept = {"relay", "app"}, set()
    for c in calls:
        if c.startswith("render "):
            new = set(c.split()[1].split(","))
            unslept |= routed - new
            unslept -= new
            routed = new
        elif c.startswith("sleep ") and float(c.split()[1]) >= MARKOUT_S:
            unslept = set()
        k = kills(c)
        assert not k & routed, f"{c!r} while {sorted(routed)} in the rendered file"
        assert not k & unslept, f"{c!r} less than 2 health intervals after its mark-out"


def events(calls):
    ev = []
    for c in calls:
        w = c.split()
        if c.startswith("render "):
            e = "render " + ",".join(sorted(w[1].split(",")))
        elif w[:2] == ["docker", "create"]:
            e = "up " + w[w.index("--name") + 1]
        elif w[:2] == ["docker", "start"]:
            e = "start " + " ".join(w[2:])
        elif w[0] == "curl" and not c.endswith("/livez"):
            e = "health " + w[1].split(":")[2].split("/")[0]
        elif w[:2] == ["docker", "exec"] and "_local/drain" in c:
            e = "drain " + w[2]
        elif w[0] == "sleep" and float(w[1]) >= MARKOUT_S:
            e = "wait"
        elif w[:2] == ["docker", "compose"] and "up" in w:
            e = "compose up " + " ".join(x for x in w if x.startswith("openinflowwww"))
        elif w[:2] in (["docker", "stop"], ["docker", "rm"]):
            e = " ".join(w[1:])
        else:
            continue
        if not ev or ev[-1] != e:
            ev.append(e)
    return ev


BOTH = "render app,app-alt,relay,relay-alt"
CANON = "render app,relay"
ALT = "render app-alt,relay-alt"


def test_overlap_swap_call_order_never_kills_a_routed_server(tmp_path):
    rc, out, calls, f = run_swap(make_box(tmp_path))
    assert rc == 0, out
    assert events(calls) == [
        "up oi-relay-next", "up oi-app-next", "start oi-relay-next oi-app-next", "health 8889", "health 3103",
        "render app-alt,relay,relay-alt",
        "wait", ALT, "drain oi-relay", "wait", "compose up openinflowwww-relay openinflowwww-app openinflowwww-bio",
        "health 8789", "health 3003", BOTH,
        "wait", CANON, "drain oi-relay-next", "wait", "stop oi-relay-next oi-app-next", "health 8789",
        "rm oi-relay-next oi-app-next"]
    assert_never_kills_routed(calls)
    assert calls[0].startswith("flock") and any(c.startswith("prebuild oi-relay oi-relay:latest") for c in calls)
    up = next(c for c in calls if c.startswith("docker compose") and " up " in c)
    assert "--no-deps" in up and "--force-recreate" in up
    assert "8889" not in f.read_text() and "3103" not in f.read_text()


def test_overlap_swap_temp_copy_clones_canonical_config(tmp_path):
    rc, out, calls, _ = run_swap(make_box(tmp_path))
    assert rc == 0, out
    create = next(c for c in calls if c.startswith("docker create --name oi-relay-next")).split()
    assert "type=bind,src=/root/oi/service/data,dst=/app/service/data" in create
    assert create[create.index("-p") + 1] == "127.0.0.1:8889:8787"
    assert ":8789:" not in " ".join(create)
    assert create[create.index("--restart") + 1] == "unless-stopped"
    assert "X=1" in create and "PATH=/usr/bin" not in create
    assert create[create.index("--memory") + 1] == str(4 * GIB)
    assert "nofile=65536:65536" in create and create[-1] == "oi-relay:latest"
    assert not any(x.startswith("com.docker.compose") for x in create)
    connect = [c for c in calls if c.startswith("docker network connect")]
    assert any(c.endswith("n8n_default oi-relay-next") for c in connect)


def test_overlap_swap_each_app_copy_talks_only_to_its_own_relay(tmp_path):
    rc, out, calls, _ = run_swap(make_box(tmp_path))
    assert rc == 0, out
    relay = next(c for c in calls if c.startswith("docker create --name oi-relay-next")).split()
    app = next(c for c in calls if c.startswith("docker create --name oi-app-next")).split()
    assert "--network-alias" not in relay and "--alias" not in " ".join(c for c in calls if "oi-relay-next" in c)
    assert app[app.index("--link") + 1] == "oi-relay-next:openinflowwww-relay"
    assert "docker network connect --link oi-relay-next:openinflowwww-relay n8n_default oi-app-next" in calls


def assert_classic(rc, out, calls, why):
    assert rc == 0, out
    assert why in out and "classic" in out
    assert not any(c.startswith("docker create") for c in calls)
    assert not any(c.startswith("render") for c in calls)
    stop = next(i for i, c in enumerate(calls) if c.startswith("docker compose stop openinflowwww-relay"))
    assert any(c.startswith("docker compose up -d openinflowwww-relay openinflowwww-app") for c in calls[stop:])
    assert any(c.startswith("docker compose up -d --no-build openinflowwww-bio") for c in calls[stop:])


def test_overlap_swap_data_mount_not_bind_goes_classic(tmp_path):
    assert_classic(*run_swap(make_box(tmp_path, data_type="volume"))[:3], "not a bind mount")


def test_overlap_swap_next_data_mount_mismatch_goes_classic(tmp_path):
    rc, out, calls, f = run_swap(make_box(tmp_path, next_data_src="/var/lib/docker/volumes/copy"))
    assert rc == 0, out
    assert "data mount" in out and "classic" in out
    assert not any(c.startswith("docker start") for c in calls)
    rm = next(i for i, c in enumerate(calls) if c.startswith("docker rm -f oi-relay-next oi-app-next"))
    assert any(c.startswith("docker compose stop openinflowwww-relay") for c in calls[rm:])
    assert not any(c.startswith("render " + "relay,relay-alt") or "alt" in c for c in calls if c.startswith("render"))
    assert "8889" not in f.read_text()


def test_overlap_swap_livez_without_leader_goes_classic(tmp_path):
    assert_classic(*run_swap(make_box(tmp_path, livez={"ok": True}))[:3], "leader")


def test_overlap_swap_new_image_without_lock_goes_classic(tmp_path):
    assert_classic(*run_swap(make_box(tmp_path, new_image_rc=1))[:3], "new image")


def test_overlap_swap_prebuild_failed_goes_classic(tmp_path):
    rc, out, calls, _ = run_swap(make_box(tmp_path), env={"STUB_PREBUILD": "failed (rc 1), startup builds"})
    assert_classic(rc, out, calls, "prebuild")


def test_overlap_swap_low_ram_goes_classic(tmp_path):
    assert_classic(*run_swap(make_box(tmp_path, mem_avail_kb=4 * 1024 * 1024))[:3], "MemAvailable")


def test_overlap_swap_lock_held_refuses_and_touches_nothing(tmp_path):
    rc, out, calls, _ = run_swap(make_box(tmp_path), env={"STUB_FLOCK_RC": "1"})
    assert rc == 3 and "swap.lock" in out and "refused" in out
    assert [c for c in calls if not c.startswith("flock")] == []


def test_overlap_swap_without_swap_file_goes_classic(tmp_path):
    assert_classic(*run_swap(make_box(tmp_path), install=False)[:3], "swap file")


def test_overlap_swap_temp_never_healthy_rolls_back(tmp_path):
    rc, out, calls, f = run_swap(make_box(tmp_path, temp_ready=False))
    assert rc != 0
    assert any(c.startswith("docker rm -f oi-relay-next oi-app-next") for c in calls)
    assert not any(c.startswith("docker compose") or c.startswith("docker exec oi-relay ") for c in calls)
    assert not any(c.startswith("docker stop") for c in calls)
    assert [c for c in calls if c.startswith("render")] == ["render relay,app"]
    assert "8889" not in f.read_text() and "8789" in f.read_text()
    assert_never_kills_routed(calls)


def test_overlap_swap_leftover_temp_copy_refused(tmp_path):
    box = make_box(tmp_path)
    st = json.loads((box / "state.json").read_text())
    st["containers"]["oi-relay-next"] = st["containers"]["oi-relay"]
    (box / "state.json").write_text(json.dumps(st))
    rc, out, calls, _ = run_swap(box)
    assert rc == 3 and "oi-relay-next" in out
    assert calls[0].startswith("flock") and not any(c.startswith("docker") or c.startswith("render") for c in calls)


@pytest.mark.parametrize("code", ["000", "404", "502"])
def test_overlap_swap_site_down_over_5_min_says_roll_back(tmp_path, code):
    box = make_box(tmp_path, probe_code=code)
    rc, out, calls, _ = run_swap(box, env={"OI_SWAP_DOWN_MAX_S": "0"})
    assert rc == 4 and "roll back" in out


def test_overlap_swap_401_inbox_counts_as_up(tmp_path):
    rc, out, _, _ = run_swap(make_box(tmp_path, inbox_code="401"), env={"OI_SWAP_DOWN_MAX_S": "0"})
    assert rc == 0, out


SLOW = {"OI_SWAP_DOWN_MAX_S": "0", "OI_SWAP_READY_TRIES": "100", "STUB_READY_SLEEP": "0.1"}


def test_overlap_swap_site_down_before_recreate_interrupts_and_drops_copies(tmp_path):
    rc, out, calls, f = run_swap(make_box(tmp_path, temp_ready=False, down_after="docker start"), env=SLOW)
    assert rc == 4 and "roll back" in out
    assert sum(c.startswith("curl http://127.0.0.1:8889/") for c in calls) < 50
    assert any(c.startswith("docker rm -f oi-relay-next oi-app-next") for c in calls)
    assert not any(c.startswith("docker compose") or c.startswith("docker exec oi-relay ") for c in calls)
    assert "8889" not in f.read_text() and "8789" in f.read_text()


def test_overlap_swap_site_down_after_recreate_interrupts_and_keeps_copies(tmp_path):
    rc, out, calls, f = run_swap(make_box(tmp_path, canon_ready=False, down_after="docker compose up"), env=SLOW)
    assert rc == 4 and "roll back" in out and "keep serving" in out
    assert sum(c.startswith("curl http://127.0.0.1:8789/") for c in calls) < 50
    assert not any(c.startswith("docker stop") or c.startswith("docker rm") for c in calls)
    assert "8889" in f.read_text() and "8789" not in f.read_text()


def test_overlap_swap_compose_up_failed_keeps_copies_serving(tmp_path):
    rc, out, calls, f = run_swap(make_box(tmp_path, compose_up_rc=1))
    assert rc == 1 and "keep serving" in out
    assert not any(c.startswith("docker stop") or c.startswith("docker rm") for c in calls)
    assert [c for c in calls if c.startswith("render")][-1] == "render relay-alt,app-alt"
    assert "8889" in f.read_text() and "8789" not in f.read_text()
    assert_never_kills_routed(calls)


def test_overlap_swap_markout_failed_stops_routed_copies_gracefully(tmp_path):
    rc, out, calls, f = run_swap(make_box(tmp_path), env={"STUB_RENDER_FAIL": "relay-alt,app-alt"})
    assert rc == 1
    stop = calls.index("docker stop oi-relay-next oi-app-next")
    assert any(c.startswith("docker rm") and "oi-relay-next" in c for c in calls[stop:])
    assert not any(c.startswith("docker compose") for c in calls)
    assert "8889" not in f.read_text() and "8789" in f.read_text()
    assert_never_kills_routed(calls)


def test_overlap_swap_restore_render_failed_keeps_routed_copies(tmp_path):
    rc, out, calls, f = run_swap(make_box(tmp_path), env={"STUB_RENDER_FAIL": "relay-alt,app-alt;relay,app"})
    assert rc == 1 and "fix it by hand" in out
    assert not any(c.startswith("docker stop") or c.startswith("docker rm") for c in calls)
    assert "8889" in f.read_text()


def test_overlap_swap_canonical_not_leader_after_handoff_restarts_copies(tmp_path):
    rc, out, calls, f = run_swap(make_box(tmp_path, livez={"ok": True, "leader": False}))
    assert rc == 1 and "leader" in out
    stop = calls.index("docker stop oi-relay-next oi-app-next")
    assert "docker start oi-relay-next oi-app-next" in calls[stop:]
    assert "render relay-alt,app-alt" in calls[stop:]
    assert "8889" in f.read_text() and "8789" not in f.read_text()
    assert not any(c.startswith("docker rm") for c in calls)


def test_overlap_swap_target_compose_divergence_goes_classic(tmp_path):
    target_lock_off = {"services": {"openinflowwww-relay": {
        "environment": {"DATABASE_URL": "sqlite+aiosqlite:////app/service/data/chatterly.db", "RELAY_LEADER_LOCK": "0"},
        "volumes": [{"type": "bind", "source": "/root/oi/service/data", "target": "/app/service/data"}],
    }}}
    assert_classic(*run_swap(make_box(tmp_path / "a", target_compose=target_lock_off))[:3], "RELAY_LEADER_LOCK=0")
    target_mount_moved = {"services": {"openinflowwww-relay": {
        "environment": {"DATABASE_URL": "sqlite+aiosqlite:////app/service/data/chatterly.db"},
        "volumes": [{"type": "bind", "source": "/other/data", "target": "/app/service/data"}],
    }}}
    assert_classic(*run_swap(make_box(tmp_path / "b", target_compose=target_mount_moved))[:3], "DB mount")


def test_overlap_swap_recreated_canonical_leader_split_brain_keeps_copies(tmp_path):
    rc, out, calls, f = run_swap(make_box(tmp_path, canon_overlap_livez={"ok": True, "leader": True}))
    assert rc == 1 and "not a follower" in out
    assert "docker stop oi-relay oi-app" in calls
    assert not any(c.startswith("docker stop oi-relay-next") or c.startswith("docker rm") for c in calls)
    assert "8889" in f.read_text() and "8789" not in f.read_text()


def test_overlap_swap_lock_path_mismatch_and_missing_target_compose_go_classic(tmp_path):
    assert_classic(*run_swap(make_box(tmp_path / "a", target_compose=None))[:3], "target compose config")
    assert_classic(*run_swap(make_box(tmp_path / "b", new_lock_path="/app/service/data/relay-leader-other.db.lock"))[:3],
                   "leader lock path changed")


def test_overlap_swap_unescapes_compose_dollar_and_drops_removed_env(tmp_path):
    tc = {"services": {
        "openinflowwww-relay": {
            "environment": {"DATABASE_URL": "sqlite+aiosqlite:////app/service/data/chatterly.db", "SECRET": "pa$$wd"},
            "volumes": [{"type": "bind", "source": "/root/oi/service/data", "target": "/app/service/data"}],
        },
        "openinflowwww-app": {"environment": {"RELAY_URL": "http://openinflowwww-relay:8787"}},
    }}
    rc, out, calls, _ = run_swap(make_box(tmp_path, target_compose=tc))
    assert rc == 0, out
    create = next(c for c in calls if c.startswith("docker create --name oi-relay-next")).split()
    assert "SECRET=pa$wd" in create and "X=1" not in create


def test_overlap_swap_failed_drain_does_not_retire_relay(tmp_path):
    rc, out, calls, f = run_swap(make_box(tmp_path, drain_fail=["oi-relay"]))
    assert rc == 1 and "predrain" in out
    assert not any(c.startswith("docker compose up") for c in calls)
    assert "8889" in f.read_text() and "8789" not in f.read_text()


def test_overlap_swap_classic_fails_when_replacement_unhealthy(tmp_path):
    rc, out, _, _ = run_swap(make_box(tmp_path, data_type="volume", canon_ready=False))
    assert rc != 0 and "never ready" in out


@pytest.mark.skipif(not SKILL.exists(), reason="private runbook absent in public export")
@pytest.mark.parametrize("needle", ["deploy/overlap-swap.sh --relay opensource-relay --app opensource-app"])
def test_overlap_public_sync_step_calls_the_script(needle):
    text = SKILL.read_text()
    assert needle in text
    step = text.split("Swap to the new images without a gap", 1)[1].split("openinflowwww-bio runs the relay image", 1)[0]
    assert needle in step and "compose stop" not in step
