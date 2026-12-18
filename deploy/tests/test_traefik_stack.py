from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
PUBLIC_SYNC_SKILL = ROOT / ".claude/skills/public-sync/SKILL.md"
_PRIVATE_RUNBOOK = pytest.mark.skipif(not PUBLIC_SYNC_SKILL.exists(), reason="private runbook absent in public export")
sys.path.insert(0, str(ROOT / "deploy"))
import traefik_stack  # noqa: E402

HOSTS = ["app.example.test", "app.box.example.test"]
ALL = ["relay", "relay-alt", "app", "app-alt"]


def render(servers=ALL, hosts=HOSTS):
    return yaml.safe_load(traefik_stack.render("oi", hosts, relay_port=8789, app_port=3003, alt_offset=100,
                                               servers=servers))


def seconds(d: str) -> float:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s)", d)
    return float(m.group(1)) / (1000 if m.group(2) == "ms" else 1)


def test_traefik_every_router_retries_and_services_are_health_checked():
    doc = render()["http"]
    routers = doc["routers"]
    assert len(routers) == 2 * len(HOSTS)
    for r in routers.values():
        assert r["middlewares"] == ["oi-retry"]
        assert r["entryPoints"] == ["websecure"] and r["tls"]["certResolver"] == "letsencrypt"
    assert set(doc["middlewares"]["oi-retry"]["retry"]) == {"attempts", "initialInterval"}
    assert doc["middlewares"]["oi-retry"]["retry"]["attempts"] >= 2
    lb = {k: v["loadBalancer"] for k, v in doc["services"].items()}
    assert [s["url"] for s in lb["oi-relay"]["servers"]] == ["http://127.0.0.1:8789", "http://127.0.0.1:8889"]
    assert [s["url"] for s in lb["oi-app"]["servers"]] == ["http://127.0.0.1:3003", "http://127.0.0.1:3103"]
    assert lb["oi-relay"]["healthCheck"]["path"] == "/readyz"
    assert lb["oi-app"]["healthCheck"]["path"] == "/api/build-id"
    for b in lb.values():
        assert seconds(b["healthCheck"]["interval"]) <= 2
    by_service = {}
    for r in routers.values():
        by_service.setdefault(r["service"], []).append(r["rule"])
    assert sorted(by_service["oi-app"]) == sorted(f"Host(`{h}`)" for h in HOSTS)
    assert len(by_service["oi-relay"]) == len(HOSTS)


def test_traefik_mark_out_drops_only_that_server():
    full, out = render(), render([s for s in ALL if s != "relay"])
    assert [s["url"] for s in out["http"]["services"]["oi-relay"]["loadBalancer"]["servers"]] == ["http://127.0.0.1:8889"]
    full["http"]["services"]["oi-relay"]["loadBalancer"]["servers"].pop(0)
    assert out == full


@pytest.mark.parametrize("servers", [["app", "app-alt"], ["relay"], ["relay", "app", "bogus"]])
def test_traefik_refuses_an_empty_service_or_unknown_server(servers):
    with pytest.raises(ValueError):
        render(servers)


def test_traefik_cli_writes_atomically(tmp_path):
    out = tmp_path / "oi.yml"
    out.write_text("old\n")
    before = out.stat().st_ino
    args = ["--name", "oi", "--host", HOSTS[0], "--host", HOSTS[1], "--relay-port", "8789", "--app-port", "3003",
            "--alt-offset", "100", "--servers", "relay-alt,app,app-alt", "--out", str(out)]
    assert traefik_stack.main(args) == 0
    assert out.stat().st_ino != before
    assert sorted(os.listdir(tmp_path)) == ["oi.yml"]
    assert out.read_text() == traefik_stack.render("oi", HOSTS, relay_port=8789, app_port=3003, alt_offset=100,
                                                   servers=["relay-alt", "app", "app-alt"])


def test_traefik_relay_rule_equals_compose_and_deploy_here():
    compose = (ROOT / "docker-compose.yml").read_text()
    label = re.search(r'traefik\.http\.routers\.openinflowwww-relay\.rule: "(.*)"', compose).group(1)
    here = (ROOT / "deploy" / "deploy-here.sh").read_text()
    here_rule = re.search(r'traefik\.http\.routers\.openinflowwww-relay\.rule: "(.*)"', here).group(1)
    want = {traefik_stack.relay_rule(h) for h in HOSTS}
    rules = {r["rule"] for r in render()["http"]["routers"].values() if r["service"] == "oi-relay"}
    assert rules == want
    for h in HOSTS:
        assert traefik_stack.relay_rule(h) == label.replace("your-host.example.com", h)
        assert traefik_stack.relay_rule(h) == here_rule.replace("\\`", "`").replace("$DOMAIN", h)


def test_traefik_label_routers_carry_the_retry_middleware():
    text = (ROOT / "deploy/deploy-here.sh").read_text()
    for router in ("openinflowwww", "openinflowwww-relay"):
        assert f'traefik.http.routers.{router}.middlewares: "openinflowwww-retry"' in text
    assert re.search(r'traefik\.http\.middlewares\.openinflowwww-retry\.retry\.attempts: "\d+"', text)
    assert "traefik.http.middlewares.openinflowwww-retry.retry.initialinterval:" in text
    assert "openinflowwww-retry" not in (ROOT / "docker-compose.yml").read_text()


def label_blocks(path):
    text = (ROOT / path).read_text()
    if path.endswith(".sh"):
        text = re.search(r"<<YAML\n(.*?)\nYAML\n", text, re.S).group(1).replace("\\`", "`")
    return {k: v.get("labels") or {} for k, v in yaml.safe_load(text)["services"].items()}


def test_traefik_every_label_block_using_retry_defines_it_identically():
    path = "deploy/deploy-here.sh"
    prefix = "traefik.http.middlewares.openinflowwww-retry."
    defs = []
    for svc, labels in label_blocks(path).items():
        if any(k.endswith(".middlewares") and "openinflowwww-retry" in v for k, v in labels.items()):
            mine = {k: v for k, v in labels.items() if k.startswith(prefix)}
            assert mine, f"{path}:{svc} uses openinflowwww-retry without defining it"
            defs.append(mine)
    assert len(defs) == 2 and defs[0] == defs[1]


def test_traefik_cli_refuses_out_not_named_after_the_stack(tmp_path):
    out = tmp_path / "opensource.yml"
    out.write_text("other routes\n")
    args = ["--name", "opensource-swap", "--host", HOSTS[0], "--relay-port", "8789", "--app-port", "3003",
            "--alt-offset", "100", "--out", str(out)]
    assert traefik_stack.main(args) == 2
    assert out.read_text() == "other routes\n" and sorted(os.listdir(tmp_path)) == ["opensource.yml"]


def test_traefik_docstring_example_names_its_own_file():
    m = re.search(r"--name (\S+) .*?--out (\S+)", traefik_stack.__doc__, re.S)
    assert os.path.basename(m.group(2)) == f"{m.group(1)}.yml"
    assert os.path.basename(m.group(2)) not in {"opensource.yml", "inflowwww.yml", "twin.yml"}


@_PRIVATE_RUNBOOK
def test_traefik_public_sync_gates_install_and_rollback_on_readyz():
    skill = PUBLIC_SYNC_SKILL.read_text()
    install = skill[skill.index("**Retry + two-server routing"):skill.index("## Verify")]
    assert install.index("curl -fsS http://127.0.0.1:8789/readyz") < install.index("python3 deploy/traefik_stack.py")
    rollback = skill[skill.index("## Roll back"):skill.index("**DB restore**")]
    assert "/readyz" in rollback and "rm -f /root/traefik-dynamic/opensource-swap.yml" in rollback
    assert "--servers relay,app" in rollback and "opensource-relay-next" in rollback
    assert rollback.rindex("if docker inspect opensource-relay-next") > rollback.index("--servers relay,app")
    assert "\n  if docker inspect opensource-relay-next" in rollback
    assert rollback.index("! [ -e service/relay_leader.py ]") < rollback.index("docker compose up -d --no-build openinflowwww-relay")
    assert 'd.get(\\"drained\\")' in rollback
    db_restore = skill[skill.index("**DB restore**"):]
    assert "docker stop opensource-relay-next" in db_restore


def cli(tmp_path, *extra):
    out = tmp_path / "oi.yml"
    args = ["--name", "oi", "--host", HOSTS[0], "--relay-port", "8789", "--app-port", "3003", "--alt-offset", "100",
            *extra, "--out", str(out)]
    return traefik_stack.main(args), out


def test_traefik_cli_default_is_canonical_only(tmp_path):
    rc, out = cli(tmp_path)
    assert rc == 0
    lb = {k: v["loadBalancer"] for k, v in yaml.safe_load(out.read_text())["http"]["services"].items()}
    assert [s["url"] for s in lb["oi-relay"]["servers"]] == ["http://127.0.0.1:8789"]
    assert [s["url"] for s in lb["oi-app"]["servers"]] == ["http://127.0.0.1:3003"]


@pytest.mark.parametrize("relay,app,offset", [(8789, 3003, 0), (8789, 3003, -100), (8789, 8789, 100),
                                              (8789, 8889, 100), (3103, 3003, 100)])
def test_traefik_refuses_offset_not_positive_or_overlapping_ports(relay, app, offset):
    with pytest.raises(ValueError):
        traefik_stack.render("oi", HOSTS, relay_port=relay, app_port=app, alt_offset=offset, servers=ALL)


@pytest.mark.parametrize("hosts", [["a-b.example.com", "a.b.example.com"], ["x.example.com", "X.example.com"]])
def test_traefik_refuses_hosts_with_the_same_router_name(hosts):
    with pytest.raises(ValueError):
        render(hosts=hosts)


def test_traefik_cli_keeps_extra_middlewares_after_retry(tmp_path):
    rc, out = cli(tmp_path, "--middleware", "twin-noindex@file")
    assert rc == 0
    for r in yaml.safe_load(out.read_text())["http"]["routers"].values():
        assert r["middlewares"] == ["oi-retry", "twin-noindex@file"]


def swap_install_block(skill):
    section = skill[skill.index("**Retry + two-server routing"):skill.index("## Verify")]
    return [b for b in re.findall(r"```bash\n(.*?)```", section, re.S) if "deploy/traefik_stack.py" in b]


@_PRIVATE_RUNBOOK
def test_traefik_public_sync_preflight_and_install_are_one_chained_block():
    skill = PUBLIC_SYNC_SKILL.read_text()
    [block] = swap_install_block(skill)
    assert block.count("ssh root@") == 1
    body = block.split("ssh root@", 1)[1]
    assert body.split("'", 1)[1].startswith("set -e;")
    for check in ("curl -fsS http://127.0.0.1:8789/readyz", "traefik version", "opensource-swap-"):
        assert body.index(check) < body.index("python3 deploy/traefik_stack.py")
    assert "--servers" not in block.split("python3 deploy/traefik_stack.py", 1)[1].split("'", 1)[0]
    assert not any(line.lstrip().startswith("! ") for line in body.splitlines())
    [collision] = [line for line in body.splitlines() if "opensource-swap-" in line and "grep" in line]
    assert "exit 1" in collision


@_PRIVATE_RUNBOOK
def test_traefik_public_sync_swap_names_every_installed_host():
    skill = PUBLIC_SYNC_SKILL.read_text()
    [install] = swap_install_block(skill)
    [swap] = [b for b in re.findall(r"```bash\n(.*?)```", skill, re.S) if "deploy/overlap-swap.sh --relay" in b]
    hosts = lambda b: re.findall(r"--host (\S+)", b)
    assert hosts(swap) == hosts(install) and len(hosts(install)) > 1


@_PRIVATE_RUNBOOK
def test_traefik_public_sync_rollback_needs_both_backups_before_removing_swap():
    skill = PUBLIC_SYNC_SKILL.read_text()
    rollback = skill[skill.index("## Roll back"):skill.index("**DB restore**")]
    swap = rollback[rollback.index("opensource-swap.yml"):]
    assert "[ ! -e $B ] ||" not in swap
    guard = swap.index("traefik-inflowwww.yml.pre-swap")
    assert guard < swap.index("rm -f /root/traefik-dynamic/opensource-swap.yml")
    assert "exit 1" in swap[:swap.index("rm -f /root/traefik-dynamic/opensource-swap.yml")]


def test_deploy_here_gates_retry_on_traefik_37_and_compose_passes_leader_lock():
    here = (ROOT / "deploy/deploy-here.sh").read_text()
    assert "traefik version" in here and 'traefik.http.routers.openinflowwww-relay.middlewares: ""' in here
    compose = (ROOT / "docker-compose.yml").read_text()
    assert 'RELAY_LEADER_LOCK: "${RELAY_LEADER_LOCK:-1}"' in compose
