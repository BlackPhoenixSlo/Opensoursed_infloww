from __future__ import annotations

import hashlib
import json
import re
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

from gate import SELFTEST_SESSION_PREFIX, SITE
from store import read_json, write_json

PLAN_PATH = SITE.plan_path
WEB_ORIGIN = SITE.web_origin
PLACEHOLDERS = SITE.placeholders
MAX_TRACER_PAGES = 5

REQUIRED = {"routes": list(SITE.required_routes), "states": list(SITE.required_states)}

OUT_ROUTES = SITE.out_routes
FONT_EXTS = (".woff2", ".woff", ".ttf", ".otf")


def load_plan(path: Path | None = None) -> list:
    return json.loads((path or PLAN_PATH).read_text())


def _bad_id(pid) -> bool:
    if not isinstance(pid, str) or not pid or pid.startswith("/") or pid.endswith("/"):
        return True
    return any(seg in ("", ".", "..") for seg in pid.split("/")) or not re.fullmatch(r"[A-Za-z0-9/_-]+", pid)


def check_plan(plan, required) -> list[str]:
    if not isinstance(plan, list):
        return ["the plan is not a list"]
    errors: list[str] = []
    by_id: dict[str, dict] = {}
    for i, e in enumerate(plan):
        if not isinstance(e, dict):
            errors.append(f"entry {i} is not an object")
            continue
        pid = e.get("id")
        if _bad_id(pid):
            errors.append(f"entry {i}: id {pid!r} is not a path-like id inside the capture root")
            continue
        if pid in by_id:
            errors.append(f"duplicate id {pid}")
        by_id[pid] = e
        if e.get("kind") not in ("page", "state"):
            errors.append(f"{pid}: kind {e.get('kind')!r} is not page or state")
        url = e.get("url")
        if not isinstance(url, str) or not url.startswith("/"):
            errors.append(f"{pid}: url {url!r} is not a path template")
        else:
            for name in re.findall(r"\{([^}]*)\}", url):
                if name not in PLACEHOLDERS:
                    errors.append(f"{pid}: unknown placeholder {{{name}}}")
    for pid, e in by_id.items():
        if e.get("kind") != "state":
            continue
        parent = by_id.get(e.get("parent"))
        if parent is None:
            errors.append(f"{pid}: parent {e.get('parent')!r} is not in the plan")
        elif parent.get("kind") != "page":
            errors.append(f"{pid}: parent {e['parent']} is a State, not a page")
        elif not pid.startswith(f"{e['parent']}/state-"):
            errors.append(f"{pid}: a State's id is <parent>/state-<name>")
        if "via" in e:
            via = by_id.get(e["via"]) if isinstance(e["via"], str) else None
            if via is None or via.get("kind") != "state" or via.get("parent") != e.get("parent"):
                errors.append(f"{pid}: via {e['via']!r} is not a State under the same parent")
            else:
                seen, at = {pid}, e
                while "via" in at and at["via"] in by_id:
                    if at["via"] in seen:
                        errors.append(f"{pid}: via chain loops")
                        break
                    seen.add(at["via"])
                    at = by_id[at["via"]]
    for pid, e in by_id.items():
        if "via" in e and e.get("kind") != "state":
            errors.append(f"{pid}: only a State has via")
        if "nav" in e and not (isinstance(e["nav"], str) and e["nav"].startswith("/")):
            errors.append(f"{pid}: nav {e['nav']!r} is not a path")
    tracer_pages = [p for p, e in by_id.items() if e.get("tracer") and e.get("kind") == "page"]
    if len(tracer_pages) > MAX_TRACER_PAGES:
        errors.append(f"{len(tracer_pages)} tracer pages; at most {MAX_TRACER_PAGES}")
    if not any(e.get("tracer") and e.get("kind") == "state" for e in by_id.values()):
        errors.append("no tracer State")
    if required is not None:
        for kind in ("routes", "states"):
            if not required.get(kind):
                errors.append(f"no required {kind} configured")
        page_urls = {e.get("url") for e in by_id.values() if e.get("kind") == "page"}
        for route in required.get("routes", ()):
            if route not in page_urls:
                errors.append(f"ticket 01 route {route} has no page entry")
        states = {p for p, e in by_id.items() if e.get("kind") == "state"}
        for sid in required.get("states", ()):
            if sid not in states:
                errors.append(f"ticket 01 State {sid} has no state entry")
    return errors


def fill(template: str, values: dict) -> str:
    return re.sub(r"\{([^}]*)\}", lambda m: str(values.get(m.group(1), m.group(0))), template)


def _template_re(template: str) -> re.Pattern:
    parts = re.split(r"(\{[^}]*\})", template.rstrip("/") or "/")
    return re.compile("".join("[^/]+" if p.startswith("{") else re.escape(p) for p in parts if p))


def path_matches(template: str, path: str) -> bool:
    return bool(_template_re(template).fullmatch(path.rstrip("/") or "/"))


def url_matches(template: str, url: str) -> bool:
    s = urllib.parse.urlsplit(url or "")
    return f"{s.scheme}://{s.netloc}".lower() == WEB_ORIGIN and path_matches(template, s.path)


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hrefs: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.hrefs.append(href)


def same_origin_paths(html: str) -> set[str]:
    p = _Links()
    p.feed(html)
    out = set()
    for href in p.hrefs:
        s = urllib.parse.urlsplit(urllib.parse.urljoin(WEB_ORIGIN + "/", href))
        if f"{s.scheme}://{s.netloc}".lower() == WEB_ORIGIN:
            out.add(s.path.rstrip("/") or "/")
    return out


def _out_route(path: str) -> bool:
    return path == "/" or any(path == r or path.startswith(r + "/") for r in OUT_ROUTES)


def _inside(root: Path, rel: str) -> bool:
    try:
        return (root / rel).resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


def read_audits(root: Path) -> dict:
    out = {}
    for f in sorted((root / "sessions").glob("*/audit.json")):
        a = read_json(f)
        if isinstance(a, dict):
            out[f.parent.name] = a
    return out


def _identity_key(field: str, value) -> str:
    return str(value).casefold() if field == "username" else str(value)


def _identities(root: Path, passed: set) -> tuple[list[dict], int]:
    found: dict[str, dict] = {}
    seen: dict[str, dict[str, set]] = {}
    pairs: dict[str, set] = {}
    for sid in sorted(passed):
        for i in read_json(root / "sessions" / sid / "identities.json") or []:
            if isinstance(i, dict) and i.get("role") in ("creator", "fan"):
                cur = found.setdefault(i["role"], {k: "" for k in ("username", "displayName", "accountId")})
                vals = seen.setdefault(i["role"], {"accountId": set(), "username": set()})
                if any(i.get(k) and cur[k] and _identity_key(k, i[k]) != _identity_key(k, cur[k]) for k in vals):
                    cur = found[i["role"]] = {k: "" for k in cur}
                for k in vals:
                    if i.get(k):
                        vals[k].add(_identity_key(k, i[k]))
                if i.get("accountId") and i.get("username"):
                    pairs.setdefault(i["role"], set()).add(
                        (_identity_key("accountId", i["accountId"]), _identity_key("username", i["username"])))
                cur.update({k: str(i[k]) for k in cur if i.get(k)})
    conflicts = sum(max(len(pairs.get(r, ())), *map(len, vals.values())) - 1
                    for r, vals in seen.items() if any(vals.values()))
    return [{"role": r, **found[r]} for r in ("creator", "fan") if r in found], conflicts


def _shared(values):
    vals = {v for v in values if v}
    return vals.pop() if len(vals) == 1 else None


def asset_gaps(rows: list) -> list[str]:
    paths = [urllib.parse.urlsplit(r["url"]).path.lower() for r in rows if r.get("file")]
    failed = sum(bool(r.get("failed")) for r in {r["url"]: r for r in rows}.values())
    return ([f"no {what}" for what, ext in (("stylesheet", ".css"), ("font", FONT_EXTS))
             if not any(p.endswith(ext) for p in paths)] + ([f"{failed} failed asset(s)"] if failed else []))


def passed_sessions(audits: dict) -> set:
    return {sid for sid, a in audits.items() if a.get("passed") is True and a.get("site") == SITE.key}


def build_manifest(root: Path, plan: list, audits: dict) -> dict:
    by_id = {e["id"]: e for e in plan}
    passed = passed_sessions(audits)
    entries, unaudited, not_in_plan, savers = [], [], [], set()
    pages = root / "pages"
    audited_routes, sheets, unlisted = set(), set(), 0
    for meta_path in sorted(pages.rglob("*.meta.json")) if pages.is_dir() else ():
        m = read_json(meta_path)
        if not isinstance(m, dict):
            continue
        pid = str(meta_path.relative_to(pages))[: -len(".meta.json")]
        savers.add(str(m.get("session") or ""))
        if m.get("session") not in passed:
            unaudited.append(pid)
            continue
        if pid not in by_id:
            not_in_plan.append(pid)
            continue
        files = {k: f"pages/{pid}{ext}" for k, ext in (("file", ".html"), ("meta", ".meta.json"), ("png", ".png"))}
        if not all(_inside(root, f) for f in files.values()):
            continue
        try:
            html = (root / files["file"]).read_bytes()
            digests = {"file": hashlib.sha256(html).hexdigest(),
                       "png": hashlib.sha256((root / files["png"]).read_bytes()).hexdigest()}
        except OSError:
            continue
        if m.get("sha256") != digests:
            continue
        if by_id[pid]["kind"] == "page" and SITE.harvests_links(pid):
            audited_routes.update(same_origin_paths(html.decode(errors="replace")))
        if SITE.strict:
            named = m.get("sheets")
            unlisted += not isinstance(named, list)
            sheets.update(named if isinstance(named, list) else ())
        entries.append({
            "id": pid, "kind": by_id[pid]["kind"],
            **{k: m.get(k) for k in ("url", "final_url", "state", "opener", "settled_selector", "reset",
                                     "bundle_hash", "theme", "session")},
            **{k: int(m.get(k) or 0) for k in ("canvases", "shadow_roots", "iframes")},
            **files, "sha256": digests})
    captured = {e["id"] for e in entries}
    skipped, invalid_skips = [], []
    for s in read_json(root / "skipped.json") or []:
        if isinstance(s, dict) and s.get("id") not in captured and by_id.get(s.get("id"), {}).get("optional"):
            reason = s.get("reason").strip() if isinstance(s.get("reason"), str) else ""
            tried = s.get("tried") if isinstance(s.get("tried"), list) else []
            tried = [t for t in tried if isinstance(t, str) and t.strip()]
            if not reason:
                invalid_skips.append(f"{s['id']}: empty reason")
            elif not tried:
                invalid_skips.append(f"{s['id']}: no tried opener")
            elif s.get("session") not in passed:
                invalid_skips.append(f"{s['id']}: skipped in a session that did not pass")
            else:
                skipped.append({"id": s["id"], "reason": reason, "tried": tried})
    skipped_ids = {s["id"] for s in skipped}
    rows = [a for a in read_json(root / "assets.json") or []
            if isinstance(a, dict) and a.get("url") and a.get("session") in passed]
    assets = [{"url": a["url"], "file": a["file"]} for a in rows if str(a.get("file", "")).startswith("static/")
              and _inside(root, a["file"]) and (root / a["file"]).is_file()]
    identities, identity_conflicts = _identities(root, passed)
    gaps = []
    if SITE.strict:
        kept = {a["url"] for a in assets if (root / a["file"]).stat().st_size}
        lost = sum(not a.get("failed") and a["url"] not in kept for a in rows)
        builds = {e["bundle_hash"] for e in entries}
        gaps = asset_gaps([a for a in rows if a.get("failed") or a["url"] in kept])
        gaps += [f"{n} {what}" for n, what in ((lost, "asset file(s) missing or empty"), (len(sheets - kept), "stylesheet(s) not collected"),
                                               (unlisted, "page(s) without a stylesheet list")) if n]
        gaps += ["no build id"] if not all(builds) else ["mixed builds"] if len(builds) > 1 else []
        gaps += ["creator and fan are the same account"] if len({i["accountId"] for i in identities}) < len(identities) else []
    creator = next((i for i in identities if i["role"] == "creator"), None)
    values = {"username": creator["username"]} if creator and creator["username"] else {}

    missing = [pid for pid, e in by_id.items() if pid not in captured
               and not (e.get("optional") and pid in skipped_ids)]
    covered_urls = set()
    for e in entries:
        for u in (e.get("url"), e.get("final_url")):
            if u:
                covered_urls.add(urllib.parse.urlsplit(u).path.rstrip("/") or "/")
    templates = [fill(u, values) for e in plan if e.get("kind") == "page" for u in (e["url"], e.get("nav")) if u]
    uncovered = set()
    for path in audited_routes:
        if not (path in covered_urls or _out_route(path) or any(path_matches(t, path) for t in templates)):
            uncovered.add(path)
    roles = {i["role"] for i in identities if i["username"] and i["accountId"]}
    complete = (bool(entries) and not missing and not uncovered and not invalid_skips
                and roles == {"creator", "fan"} and identity_conflicts == 0 and not gaps)
    sessions = sorted(s for s in set(audits) | savers if s and not s.startswith(SELFTEST_SESSION_PREFIX))
    verdict = {s: "pass" if s in passed else "unaudited" if s not in audits else
               "re-audit: not audited under this site" if audits[s].get("passed") is True else "fail" for s in sessions}
    return {
        "audit": {"passed": complete,
                  "sessions": [{"id": s, "verdict": verdict[s]} for s in sessions]},
        "bundle_hash": _shared(e.get("bundle_hash") for e in entries),
        "theme": _shared(e.get("theme") for e in entries),
        "complete": complete,
        "identities": identities,
        "identity_conflicts": identity_conflicts,
        "entries": entries,
        "skipped": skipped,
        "invalid_skips": invalid_skips,
        "unaudited": sorted(unaudited),
        "not_in_plan": sorted(not_in_plan),
        "assets": assets,
        **({"asset_gaps": gaps} if SITE.strict else {}),
        "missing": missing,
        "uncovered_links": sorted(uncovered),
    }


def cmd_plan(args) -> int:
    plan = load_plan(args.plan)
    errors = check_plan(plan, REQUIRED)
    for e in errors:
        print(f"  plan: {e}")
    pages = sum(1 for e in plan if isinstance(e, dict) and e.get("kind") == "page")
    print(f"plan {'OK' if not errors else 'BROKEN'}: {(args.plan or PLAN_PATH).name}, {pages} pages, "
          f"{len(plan) - pages} states, {len(errors)} error(s)")
    return 0 if not errors else 1


def cmd_manifest(args, root: Path) -> int:
    m = build_manifest(root, load_plan(args.plan), read_audits(root))
    write_json(root / "manifest.json", m)
    print(f"manifest: complete={str(m['complete']).lower()} audit.passed={str(m['audit']['passed']).lower()} "
          f"entries {len(m['entries'])} unaudited {len(m['unaudited'])} skipped {len(m['skipped'])} "
          f"invalid skips {len(m['invalid_skips'])} "
          f"not in plan {len(m['not_in_plan'])} assets {len(m['assets'])} identities {len(m['identities'])} "
          f"identity conflicts {m['identity_conflicts']} missing {len(m['missing'])} "
          f"uncovered links {len(m['uncovered_links'])}"
          + "".join(f", {g}" for g in m.get("asset_gaps", ())))
    return 0 if m["complete"] else 1
