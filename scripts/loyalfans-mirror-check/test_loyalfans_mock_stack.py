import json
import os
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mocks
from derive_fixture import ROWS, SUPPLIED, derive
from mock_stack import FIXTURE, LIBS, TREE, base
from mocks import DEEP_LINK_ONLY, DEEP_LINK_ONLY_REAL, HIDDEN_OPENERS_REAL, LAUNCH, NOT_YET_STATES, PLANTS, Relay, deep_links, frame_src, hidden_openers, href_of, is_state, key_of, not_yet, planter, private, shut_backdrops, state_openers, state_ways

PAGE = "http://localhost:3093/loyalfans-mirror/pages/home.html"


class Route:
    def __init__(self, url, method="GET", nav=False):
        self.request = SimpleNamespace(url=url, method=method, headers={}, frame=SimpleNamespace(url=PAGE, parent_frame=None), is_navigation_request=lambda: nav, all_headers=lambda: {})
        self.done = None

    def abort(self): self.done = "abort"
    def continue_(self): self.done = "continue"
    def fulfill(self, **kw): self.done = json.loads(kw["body"]) if kw.get("content_type") == "application/json" else kw.get("body", "")
    def fetch(self, **_): return SimpleNamespace(text=lambda: "<body><p>page</p></body>", headers={})


def sent(route):
    failures = []; Relay(lambda where, msg: failures.append(msg))(route); return route.done, failures


@pytest.mark.parametrize("route, why", [
    (Route("https://www.loyalfans.com/api/v2/x"), "off localhost"),
    (Route("http://localhost:3093/admin/x", "POST"), "non-GET"),
    (Route("http://localhost:3093/api/of/v2/users/me"), "outside /loyalfans-mirror/"),
])
def test_a_frame_request_off_localhost_a_write_and_a_relay_read_are_aborted_and_fail(route, why):
    done, failures = sent(route)
    assert done == "abort" and len(failures) == 1 and why in failures[0]


def test_the_frame_may_read_its_own_tree_and_the_app_gets_the_loyalfans_flag():
    assert sent(Route(PAGE)) == ("continue", [])
    route = Route("http://localhost:3093/admin/settings/applied"); route.request.frame.url = "http://localhost:3093/loyalfans-manager/home"
    assert sent(route)[0]["flags"] == {"loyalfans_manager": True}


def test_a_page_id_is_its_own_url_and_file():
    for key in ("home", "home/state-main-menu", "messages/thread"):
        assert (href_of(key), key_of(href_of(key)), frame_src(key)) == (f"/loyalfans-manager/{key}", key, f"/loyalfans-mirror/pages/{key}.html")


def test_a_plant_lands_in_its_page_only():
    plant = planter(["post"], "home"); hit, miss = Route(PAGE), Route(PAGE.replace("home", "messages"))
    assert plant(hit, {}) and "method: 'POST'" in hit.done and hit.done.endswith("</script></body>")
    assert not plant(miss, {}) and miss.done is None


def test_the_deep_link_only_states_are_listed_with_a_reason_per_tree():
    assert list(DEEP_LINK_ONLY) == ["home/state-dark"]
    assert all(why.strip() for why in (*DEEP_LINK_ONLY.values(), *DEEP_LINK_ONLY_REAL.values()))
    assert deep_links([]) is DEEP_LINK_ONLY and deep_links(["--real-tree"]) is DEEP_LINK_ONLY_REAL
    assert deep_links(["--plant-unlisted"]) == {} and "home/state-photos" in deep_links(["--plant-stale-listed"])


def test_a_state_needs_an_opener_or_an_entry_and_an_entry_needs_a_state_without_one():
    pages = ["home", "home/state-a", "home/state-b", "home/state-c"]
    alone, problems = state_openers(pages, {"home/state-a", "home/state-b"}, {"home/state-b": "why", "home/state-c": "why", "home/state-gone": "why"})
    assert alone == ["home/state-c"] and [k for k, _ in problems] == ["home/state-b", "home/state-gone"]
    assert [k for k, _ in state_openers(pages, {"home/state-a", "home/state-b"}, {})[1]] == ["home/state-c"]


@pytest.fixture
def servers():
    hits = []
    def serve(location):
        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                self.send_response(302 if location else 200)
                if location: self.send_header("Location", location)
                self.end_headers()
            def log_message(self, *_): pass
        srv = HTTPServer(("127.0.0.1", 0), H); Thread(target=srv.serve_forever, daemon=True).start(); up.append(srv); return srv.server_port
    up = []
    yield serve, hits
    for srv in up: srv.shutdown(); srv.server_close()


def through_the_relay(monkeypatch, port, plants, path="/loyalfans-mirror/pages/home.html"):
    failures = []
    monkeypatch.setattr(mocks.base, "HOST", f"localhost:{port}")
    with sync_playwright() as p:
        b = p.chromium.launch(args=LAUNCH)
        try:
            relay = Relay(lambda where, msg: failures.append(msg)); relay.extra = planter(plants, "home") if plants else None
            pg = mocks.new_context(b, relay).new_page()
            try: pg.goto(f"http://localhost:{port}{path}")
            except Exception: pass
        finally: b.close()
    return failures


def test_a_local_redirect_to_another_host_is_never_followed_by_the_fetch_the_plants_use(monkeypatch, servers):
    serve, hits = servers; off = serve(None); port = serve(f"http://127.0.0.1:{off}/off")
    failures = through_the_relay(monkeypatch, port, ["ip"])
    assert "/off" not in hits and failures == [f"redirect off localhost aborted: http://127.0.0.1:{off}/off"]


def test_a_redirect_the_browser_follows_itself_fails_and_does_not_leave(monkeypatch, servers):
    serve, hits = servers; off = serve(None); port = serve(f"http://off.localhost:{off}/off")
    failures = through_the_relay(monkeypatch, port, [])
    assert "/off" not in hits and any("redirect hop" in m for m in failures)


def test_the_planted_redirect_is_refused(monkeypatch, servers):
    serve, _ = servers
    assert "redirect" in PLANTS and through_the_relay(monkeypatch, serve(None), ["redirect"])[0].startswith("redirect off localhost aborted")


@pytest.mark.parametrize("value, shown", [
    ("https://cdn.example.org/brisaluar/a.jpg?u=1", "https://cdn.example.org/..."),
    ("http://localhost:3093/brisaluar", "http://localhost:3093/..."),
    ("http://localhost:3093/loyalfans-manager/home?creator=of1", "http://localhost:3093/loyalfans-manager/home"),
    ("/loyalfans-mirror/pages/home.html", "/loyalfans-mirror/pages/home.html"),
    ("/loyalfans-manager/brisaluar", "[held back]"),
    ("TypeError: Brisa Luar is not defined", "[held back]"),
    ("http://[brisaluar", "[held back]"),
])
def test_a_real_tree_run_shows_hosts_and_known_pages_only(monkeypatch, value, shown):
    monkeypatch.setattr(mocks, "known", lambda: {"/loyalfans-manager/home", "/loyalfans-mirror/pages/home.html"})
    monkeypatch.setattr(sys, "argv", ["render.py"]); assert private(value) == value
    monkeypatch.setattr(sys, "argv", ["render.py", "--real-tree"]); assert private(value) == shown


def test_no_relay_failure_or_log_line_names_a_handle_on_a_real_tree(monkeypatch):
    monkeypatch.setattr(mocks, "known", lambda: set()); monkeypatch.setattr(sys, "argv", ["clickall.py", "--real-tree"])
    failures = []; relay = Relay(lambda where, msg: failures.append(msg))
    for route in (Route("https://www.loyalfans.com/brisaluar"), Route("http://localhost:3093/brisaluar", "POST"), Route("http://localhost:3093/brisaluar")): relay(route)
    handlers = {}
    mocks.watch(SimpleNamespace(on=handlers.__setitem__), relay)
    handlers["pageerror"]("brisaluar is not defined"); handlers["response"](SimpleNamespace(url="http://localhost:3093/brisaluar", status=404))
    assert len(failures) == 5 and "brisaluar" not in str(failures) + json.dumps(relay.log)


def test_a_failed_answer_of_our_own_server_fails_the_run_and_one_from_elsewhere_does_not():
    failures = []; relay = Relay(lambda where, msg: failures.append(msg)); handlers = {}
    mocks.watch(SimpleNamespace(on=handlers.__setitem__), relay)
    for url, status in (("http://localhost:3093/home", 500), ("http://localhost:3093/home", 200), ("https://www.loyalfans.com/home", 500)): handlers["response"](SimpleNamespace(url=url, status=status))
    assert failures == ["localhost 500: http://localhost:3093/home"]


def test_not_yet_reads_the_given_plan_and_the_planted_id(monkeypatch):
    seen = []
    monkeypatch.setattr(mocks, "listing", lambda *a: seen.append(a) or {"notYet": [["notifications", "Notifications"]], "reasons": ["why"]})
    assert not_yet(["--plan", "p.json", "--plant-uncaptured"]) == ([("notifications", "Notifications")], ["why"])
    assert not_yet(["--plan", "p.json", "--plant-reason"])[1] == ["why", mocks.NOT_YET]
    assert seen[:1] == [("--plan", "p.json", "--also", ",".join([*NOT_YET_STATES, mocks.UNCAPTURED]))]


def test_a_state_under_a_mirrored_and_one_under_a_missing_parent_answer_with_a_page():
    rows, reasons = not_yet([])
    shown = dict(rows)
    assert set(NOT_YET_STATES) <= set(shown) and "notifications" in shown
    assert all(shown.values()) and len(reasons) > 10 and all(reasons)
    assert mocks.NOT_YET in (HERE.parents[1] / "app/app/loyalfans-manager/[...path]/page.tsx").read_text()


def test_one_lock_serves_every_mirror_stack():
    assert base.LOCK == mocks.shared("mock_stack").LOCK == ".scratch/mirror-check.lock"


def test_the_stack_guards_the_loyalfans_paths_on_its_own_port_and_dist_dir():
    assert (base.PORT, base.TREE, base.SCRATCH, base.DIST) == (3093, TREE, ".scratch/loyalfans-mirror-check", ".next/loyalfans-mock-check")
    assert set(LIBS) < set(base.KEEP) and all("loyalfans" in f for f in LIBS) and TREE == "app/public/loyalfans-mirror"
    assert FIXTURE.startswith(base.SCRATCH) and TREE in base.GENERATE
    assert {c.split()[0] for c in base.CHECKS} == {"render.py", "navigate.py", "dark.py", "clickall.py"}
    assert all((HERE / c.split()[0]).exists() for c in base.CHECKS)


def test_the_fixture_is_synthetic_and_leaves_notifications_uncaptured(tmp_path):
    derive(tmp_path / "x")
    plan = json.loads((tmp_path / "x/plan.json").read_text()); manifest = json.loads((tmp_path / "x/manifest.json").read_text())
    captured = {e["id"] for e in manifest["entries"]}
    assert {r["id"] for r in plan} - captured == {"notifications"}
    assert all((tmp_path / "x" / e["file"]).exists() for e in manifest["entries"])
    assert {r["parent"] for r in plan if r["kind"] == "state"} <= captured
    assert SUPPLIED["names"] == ["brisaluar", "Brisa Luar", "caiomareviva", "Caio Mareviva"]


def test_state_ids_in_the_fixture_are_the_states():
    assert [k for k, *_ in ROWS if is_state(k)] == ["home/state-main-menu", "home/state-media-cloud", "home/state-photos", "home/state-dark", "messages/thread/state-emoji-picker"]


def test_render_refuses_without_the_supplied_names():
    p = subprocess.run([sys.executable, str(HERE / "render.py")], capture_output=True, text=True, timeout=30)
    assert p.returncode != 0 and "--supplied" in p.stderr


PHOTOS = "home/state-photos"
HOME, SHOT = href_of("home"), href_of(PHOTOS)
BOTH = {(HOME, SHOT), (SHOT, HOME)}


def ways(edges, seen, hidden=(), one_way=(), keys=(PHOTOS,), declared=()):
    return [msg for _, msg in state_ways(list(keys), edges, edges | set(declared), seen, dict.fromkeys(hidden, "why"), one_way)]


def test_a_state_needs_a_way_in_and_a_way_back():
    assert ways(BOTH, {HOME, SHOT}) == []
    assert ways({(SHOT, HOME)}, {HOME}) == ["no chain of reachable wires from a non-State page opens this State"]
    assert ways({(HOME, SHOT)}, {HOME, SHOT}) == ["no reachable wire goes back to its parent or a page that opens it (/home)"]


def test_a_hidden_opener_is_excused_by_its_entry_but_not_its_way_back():
    assert ways({(SHOT, HOME)}, {HOME}, hidden=[PHOTOS]) == []
    assert ways(set(), {HOME}, hidden=[PHOTOS]) == ["no reachable wire goes back to its parent or a page that opens it (/home)"]
    assert ways(set(), {HOME}, hidden=[PHOTOS], one_way=[PHOTOS], declared=BOTH) == []


def test_a_hidden_close_still_needs_its_wire():
    for declared in ({(HOME, SHOT)}, {(HOME, SHOT), (SHOT, href_of("fans"))}):
        assert ways(set(), {HOME}, hidden=[PHOTOS], one_way=[PHOTOS], declared=declared) == ["listed as closed only by a hidden control, but no wire goes back"]


def test_a_stale_hidden_opener_entry_fails():
    assert ways(BOTH, {HOME, SHOT}, hidden=[PHOTOS], one_way=[PHOTOS]) == [
        "listed as opened only by a hidden control, but a reachable wire opens it",
        "listed as closed only by a hidden control, but a reachable wire goes back"]
    assert ways(set(), {HOME}, hidden=[PHOTOS], keys=()) == ["listed as opened only by a hidden control, but no page links to it or it is gone"]


def test_the_hidden_openers_are_for_the_real_tree_and_carry_a_reason():
    listed, one_way = hidden_openers(["--real-tree"])
    assert hidden_openers([]) == ({}, ()) and listed is HIDDEN_OPENERS_REAL
    assert all(why.strip() for why in listed.values()) and set(one_way) <= set(listed)


def test_an_overlay_fails_when_its_front_backdrop_cannot_be_reached():
    drop, link = ("oi-state-backdrop", "/a"), ("oi-state-link", "/b")
    stacked = [drop, link, drop]
    assert shut_backdrops(stacked, {0: "covered"}) == []
    assert shut_backdrops(stacked, {2: "covered"}) == ["2 -> /a is covered"]
    assert shut_backdrops(stacked, {0: "zero-size"}) == ["0 -> /a is zero-size"]
    assert shut_backdrops([link], {}) == []


def test_a_placeholder_handle_in_another_case_is_no_leak_and_any_other_handle_is():
    seen = [{"where": w, "text": t} for w, t in (("own", "@YOURMODEL"), ("fan", "Hi @Fan1, hello"), ("other", "@SOMEONEELSE"), ("longer", "@FAN12"), ("tail", "@Yourmodel.x"))]
    with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
        json.dump(SUPPLIED, f); f.flush()
        got = subprocess.run(["node", os.path.join(HERE, "kinds.mjs"), "--supplied", f.name], input=json.dumps(seen), capture_output=True, text=True, check=True).stdout
    assert [hit["where"] for hit in json.loads(got)] == ["other", "longer", "tail"]
