#!/usr/bin/env python3
"""Traefik file-provider entry for a single-box stack (public, Twin): per host an app router and a relay
router, both behind a retry middleware, to two-server health-checked services on loopback.

  deploy/traefik_stack.py --name opensource-swap --host app.inflowwww.com --relay-port 8789 --app-port 3003 \\
      --alt-offset 100 [--servers relay,relay-alt,app,app-alt] [--middleware twin-noindex@file] \\
      --out /root/traefik-dynamic/opensource-swap.yml
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile

SERVERS = ("relay", "relay-alt", "app", "app-alt")
# Traefik starts every server as healthy, so an alt enters rotation only once named (after its copy is ready).
DEFAULT_SERVERS = ("relay", "app")
HEALTH = {"relay": "/readyz", "app": "/api/build-id"}
# Traefik v3.7 re-sends only requests no byte of which reached the backend (retry.go); setting `status` would re-send answered ones.
RETRY = {"attempts": 8, "initialInterval": "250ms"}


def relay_rule(host: str) -> str:
    return (f"Host(`{host}`) && (PathPrefix(`/api/of/`) || (PathPrefix(`/admin/`) && !Path(`/admin/manage`)) || "
            "Path(`/img`) || PathPrefix(`/img/`) || Path(`/events`) || PathPrefix(`/auth/`) || PathPrefix(`/chatter/`))")


def render(name: str, hosts: list[str], *, relay_port: int, app_port: int, alt_offset: int, servers,
           resolver: str = "letsencrypt", middlewares=()) -> str:
    servers = list(servers)
    unknown = set(servers) - set(SERVERS)
    if unknown:
        raise ValueError(f"unknown servers: {sorted(unknown)}")
    if alt_offset <= 0:
        raise ValueError(f"alt offset must be > 0, got {alt_offset}")
    all_ports = [relay_port, relay_port + alt_offset, app_port, app_port + alt_offset]
    if len(set(all_ports)) != 4:
        raise ValueError(f"ports overlap: relay {all_ports[:2]}, app {all_ports[2:]}")
    slugs = {}
    for host in hosts:
        slug = re.sub(r"[^a-z0-9]+", "-", host.lower()).strip("-")
        if slug in slugs:
            raise ValueError(f"hosts {slugs[slug]!r} and {host!r} give the same router name {slug!r}")
        slugs[slug] = host
    mw = ", ".join([f"{name}-retry", *middlewares])
    ports = {"relay": relay_port, "app": app_port}
    lines = [f"# Rendered by deploy/traefik_stack.py for {name}. Edits are overwritten.", "http:", "  routers:"]
    for slug, host in slugs.items():
        for svc, rule in (("app", f"Host(`{host}`)"), ("relay", relay_rule(host))):
            lines += [f"    {name}-{svc}-{slug}:", f"      rule: \"{rule}\"", "      entryPoints: [websecure]",
                      f"      service: {name}-{svc}", f"      middlewares: [{mw}]",
                      "      tls:", f"        certResolver: {resolver}"]
    lines += ["  middlewares:", f"    {name}-retry:", "      retry:"]
    lines += [f"        {k}: {v}" for k, v in RETRY.items()]
    lines += ["  services:"]
    for svc in ("relay", "app"):
        urls = [f"http://127.0.0.1:{ports[svc] + (alt_offset if s.endswith('-alt') else 0)}"
                for s in SERVERS if s in servers and s.split("-")[0] == svc]
        if not urls:
            raise ValueError(f"{svc}: no server left in rotation")
        lines += [f"    {name}-{svc}:", "      loadBalancer:", "        healthCheck:", f"          path: {HEALTH[svc]}",
                  "          interval: 2s", "          timeout: 1s", "        servers:"]
        lines += [f"          - url: \"{u}\"" for u in urls]
    return "\n".join(lines) + "\n"


def write_atomic(path: str, text: str) -> None:
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, prefix=f".{os.path.basename(path)}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", required=True)
    p.add_argument("--host", action="append", required=True)
    p.add_argument("--relay-port", type=int, required=True)
    p.add_argument("--app-port", type=int, required=True)
    p.add_argument("--alt-offset", type=int, required=True)
    p.add_argument("--servers", default=",".join(DEFAULT_SERVERS),
                   help="servers in rotation (mark-out = leave one off; an alt only once its copy is ready)")
    p.add_argument("--resolver", default="letsencrypt")
    p.add_argument("--middleware", action="append", default=[], help="extra per-router middleware, e.g. twin-noindex@file")
    p.add_argument("--out", required=True)
    a = p.parse_args(argv)
    if os.path.basename(a.out) != f"{a.name}.yml":
        print(f"refused: --out must be named {a.name}.yml (never another stack's file)", file=sys.stderr)
        return 2
    try:
        text = render(a.name, a.host, relay_port=a.relay_port, app_port=a.app_port, alt_offset=a.alt_offset,
                      servers=[s for s in a.servers.split(",") if s], resolver=a.resolver, middlewares=a.middleware)
    except ValueError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    write_atomic(a.out, text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
