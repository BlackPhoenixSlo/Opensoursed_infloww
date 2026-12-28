from __future__ import annotations

import posixpath
import re
from urllib.parse import unquote, urlsplit

from sites import Site

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
DECISIONS = frozenset({"continued", "read_post", "denied", "halted", "refused", "faked", "waf", "own_thread", "own_profile"})
WAF_ENDPOINTS: frozenset[tuple[str, str]] = frozenset()


def waf_allowed(method: str, origin: str, path: str) -> bool:
    return method == "POST" and origin.startswith("https://") and (origin, path) in WAF_ENDPOINTS


def read_post_listed(method: str, host: str, path: str, allowed: frozenset[tuple[str, str]]) -> bool:
    return method == "POST" and (host, path) in allowed


def read_post(method: str, url: str, allowed: frozenset[tuple[str, str]]) -> bool:
    s = urlsplit(url)
    return s.scheme == "https" and read_post_listed(method, s.netloc, s.path, allowed)


def own_thread(site: Site, method: str, url: str, api_origin: str, own_fan: dict | None) -> bool:
    names = [n for n in ((own_fan or {}).get("uid"), (own_fan or {}).get("slug")) if n]
    return bool(site.thread_read and method == "GET"
                and url.partition("?")[0] in {f"{api_origin}{site.thread_read}/{n}" for n in names})


def proved_fan(own_fan: dict | None, unread_obs: list) -> dict | None:
    said = [o["own_fan"] for o in unread_obs if "own_fan" in o]
    return own_fan if not own_fan or said and all(said) else {"uid": own_fan["uid"]}


def in_thread(site: Site, url: str) -> bool:
    return bool(site.thread_read) and _route_hit(plain_path(urlsplit(url).path).casefold(), site.thread_read.casefold())


def own_thread_row(site: Site, ln: dict) -> bool:
    return bool(site.thread_read and ln.get("method") == "GET" and ln.get("host") == site.api_host
                and ln.get("path") in {site.thread_read + "/{id}", site.thread_read + "/{username}"})


def own_profile_read(site: Site, method: str, url: str, api_origin: str, own_profile: str | None) -> bool:
    return bool(own_profile and method == "POST"
                and url.partition("?")[0] in {f"{api_origin}{p}/{own_profile}" for p in site.profile_reads})


def own_profile_row(site: Site, ln: dict) -> bool:
    return bool(ln.get("method") == "POST" and ln.get("host") == site.api_host
                and ln.get("path") in {p + "/{username}" for p in site.profile_reads})


def plain_path(path: str) -> str:
    prev = None
    while prev != path:
        prev, path = path, unquote(path).replace("\\", "/")
    return posixpath.normpath(re.sub(r"/+", "/", "/" + path)).rstrip("/") or "/"


def hidden_path(path: str) -> bool:
    prev = None
    while prev != path:
        prev, path = path, path.replace("%25", "%")
    low = path.lower()
    return any(h in low for h in ("%2f", "%5c", "%2e", "\\")) or any(x in (".", "..") for x in path.split("/"))


def _route_hit(path: str, route: str) -> bool:
    if route.startswith("*"):
        return route[1:] + "/" in path + "/"
    if route.endswith("*"):
        return path.startswith(route[:-1])
    return path == route or path.startswith(route + "/")


def session_refusal(site: Site, url: str, api_origin: str) -> str | None:
    if not site.session_paths:
        return None
    s, a = urlsplit(url), urlsplit(api_origin)
    host = (s.hostname or "").rstrip(".")
    try:
        port = s.port
    except ValueError:
        return None
    if not (site.owns(f"https://{host}/") or (s.scheme, host, port) == (a.scheme, a.hostname, a.port)):
        return None
    if hidden_path(s.path):
        return "hidden path"
    p = plain_path(s.path).casefold()
    if any(_route_hit(p, r) for r in map(str.casefold, site.session_paths)):
        return "session route"
    return None
