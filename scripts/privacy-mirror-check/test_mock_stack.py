import fcntl, os, shutil, signal, subprocess, sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from mocks import Relay, shut_backdrops
from mock_stack import KEEP, LIBS, LOCK, SCRATCH, TREE, preserved

TOP = "http://localhost:3092/privacy-manager/home"
PAGE = "http://localhost:3092/privacy-mirror/pages/home/index.html"


class Req(SimpleNamespace):
    def is_navigation_request(self): return self.nav
    def all_headers(self): return self.headers
    @property
    def frame(self):
        if self.frames is None: raise RuntimeError("frame not available")
        fr = None
        for url in reversed(self.frames): fr = SimpleNamespace(url=url, parent_frame=fr)
        return fr


class Route:
    def __init__(self, url, method="GET", frame_url=TOP, parents=(), nav=False, referer=None, no_frame=False):
        frames = None if no_frame else [frame_url, *parents]
        self.request = Req(url=url, method=method, frames=frames, nav=nav, headers={"referer": referer} if referer else {})
        self.done = None

    def abort(self): self.done = "abort"
    def fulfill(self, **kw): self.done = "fulfill"
    def continue_(self): self.done = "continue"


def relay():
    failures = []
    return Relay(lambda where, msg: failures.append(msg)), failures


def test_planted_off_host_request_is_aborted_and_fails():
    r, failures = relay()
    route = Route("https://example.org/oi-plant.png", frame_url=PAGE)
    r(route)
    assert route.done == "abort"
    assert failures == ["request off localhost aborted: GET https://example.org/oi-plant.png"]


def test_planted_post_from_the_frame_is_aborted_and_fails():
    r, failures = relay()
    route = Route("http://localhost:3092/admin/settings", "POST", PAGE)
    r(route)
    assert route.done == "abort"
    assert failures == ["non-GET request from the mirror aborted: POST http://localhost:3092/admin/settings"]


def test_app_post_and_local_get_pass():
    r, failures = relay()
    post, get = Route("http://localhost:3092/admin/settings", "POST"), Route(PAGE)
    nav = Route("http://localhost:3092/privacy-manager/chat", frame_url=TOP, nav=True, referer=PAGE)
    img = Route("http://localhost:3092/img/a.png", frame_url=PAGE)
    for x in (post, get, nav, img): r(x)
    assert (post.done, get.done, nav.done, img.done, failures) == ("fulfill", "continue", "continue", "fulfill", [])


@pytest.mark.parametrize("route", [
    Route("http://localhost:3092/admin/oi-plant", "POST", "about:srcdoc", parents=[PAGE, TOP]),
    Route("http://localhost:3092/admin/oi-plant", "POST", TOP, nav=True),
    Route("http://localhost:3092/admin/oi-plant", "POST", TOP, referer=PAGE),
    Route("http://localhost:3092/admin/oi-plant", "POST", no_frame=True),
], ids=["srcdoc-child", "navigation", "referer", "no-frame"])
def test_non_get_from_a_mirror_descendant_navigation_or_unknown_frame_fails(route):
    r, failures = relay()
    r(route)
    assert route.done == "abort" and failures[0].startswith("non-GET request from the mirror aborted")


@pytest.mark.parametrize("url", ["http://localhost:4000/x", "http://127.0.0.1:3092/x", "http://localhost.example.org:3092/x"])
def test_local_means_the_base_netloc(url):
    r, failures = relay()
    route = Route(url)
    r(route)
    assert route.done == "abort" and failures


def test_get_from_the_mirror_outside_its_tree_fails():
    r, failures = relay()
    route = Route("http://localhost:3092/api/of/v2/users/me", frame_url="about:srcdoc", parents=[PAGE, TOP])
    r(route)
    assert route.done == "abort" and failures[0].startswith("request from the mirror outside")


def git(root, *args): subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def commit(root):
    git(root, "init", "-q"); git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "real")


def plant(root):
    (root / TREE / "pages").mkdir(parents=True)
    (root / TREE / "pages/real.html").write_text("real tree")
    (root / "app/lib").mkdir(parents=True, exist_ok=True)
    for f in KEEP: (root / f).write_text(f"real {f}")
    commit(root)


def assert_restored(root):
    assert sorted(p.relative_to(root / TREE).as_posix() for p in (root / TREE).rglob("*")) == ["pages", "pages/real.html"]
    assert (root / TREE / "pages/real.html").read_text() == "real tree"
    for f in KEEP: assert (root / f).read_text() == f"real {f}"


def mutate(root):
    (root / TREE / "pages/fixture.html").write_text("fixture")
    (root / TREE / "pages/real.html").write_text("overwritten")
    for f in KEEP: (root / f).write_text("fixture table")


def test_trap_restores_tree_and_libs_when_a_check_fails(tmp_path):
    plant(tmp_path)
    with pytest.raises(SystemExit):
        with preserved(tmp_path):
            assert not (tmp_path / TREE).exists()
            (tmp_path / TREE / "pages").mkdir(parents=True)
            mutate(tmp_path)
            sys.exit(1)
    assert_restored(tmp_path)


def test_trap_removes_a_generated_tree_when_none_existed_before(tmp_path):
    (tmp_path / "app/lib").mkdir(parents=True)
    for lib in LIBS: (tmp_path / lib).write_text(f"real {lib}")
    commit(tmp_path)
    with pytest.raises(RuntimeError):
        with preserved(tmp_path):
            (tmp_path / TREE / "pages").mkdir(parents=True)
            raise RuntimeError("generator failed")
    assert not (tmp_path / TREE).exists()
    for lib in LIBS: assert (tmp_path / lib).read_text() == f"real {lib}"


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP])
def test_trap_restores_on_a_signal(tmp_path, sig):
    plant(tmp_path)
    code = f"""
import os, signal, sys, time
from pathlib import Path
sys.path.insert(0, {str(HERE)!r})
from mock_stack import TREE, KEEP, preserved
root = Path({str(tmp_path)!r})
with preserved(root):
    (root / TREE / "pages").mkdir(parents=True)
    (root / TREE / "pages/fixture.html").write_text("fixture")
    for f in KEEP: (root / f).write_text("fixture table")
    os.kill(os.getpid(), {int(sig)})
    time.sleep(10)
"""
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert p.returncode != 0
    assert_restored(tmp_path)


def test_a_second_run_exits_busy_without_touching_the_tree(tmp_path):
    plant(tmp_path)
    (tmp_path / SCRATCH).mkdir(parents=True)
    held = open(tmp_path / LOCK, "w"); fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    with pytest.raises(SystemExit) as e:
        with preserved(tmp_path): mutate(tmp_path)
    held.close()
    assert "busy" in str(e.value.code)
    assert_restored(tmp_path)
    assert not (tmp_path / SCRATCH / "bak").exists()


def leftover(root):
    plant(root)
    bak = root / SCRATCH / "bak"; bak.mkdir(parents=True)
    for f in KEEP: shutil.copy2(root / f, bak / Path(f).name)
    shutil.move(root / TREE, bak / "tree")
    (root / TREE / "pages").mkdir(parents=True)
    mutate(root)
    return bak


def test_a_leftover_backup_matching_head_is_restored_first(tmp_path):
    bak = leftover(tmp_path)
    with preserved(tmp_path):
        assert (bak / "tree/pages/real.html").read_text() == "real tree"
        (tmp_path / TREE / "pages").mkdir(parents=True)
        mutate(tmp_path)
    assert_restored(tmp_path)
    assert not bak.exists()


def test_a_leftover_backup_differing_from_head_is_refused(tmp_path):
    bak = leftover(tmp_path)
    (bak / "tree/pages/real.html").write_text("stale")
    with pytest.raises(SystemExit) as e:
        with preserved(tmp_path): pass
    assert "differs from HEAD" in str(e.value.code)
    assert (bak / "tree/pages/real.html").read_text() == "stale"
    assert (tmp_path / TREE / "pages/fixture.html").exists()


@pytest.mark.parametrize("html, want", [
    ('<div style="display:contents"><p>Vault</p></div>', "Vault"),
    ('<div style="display:contents"><span>Saldo</span></div>', "Saldo"),
    ('<div style="display:contents">loose</div>', "loose"),
    ('<div style="display:none"><div style="display:contents"><p>gone</p></div></div>', ""),
    ('<div style="display:contents"><x-host></x-host></div><script>document.querySelector("x-host").attachShadow({mode:"open"}).innerHTML="<p>shadow</p>"</script>', "shadow"),
])
def test_text_reads_through_display_contents(html, want):
    from playwright.sync_api import sync_playwright
    from mocks import text
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(); pg.set_content(f"<body>{html}</body>")
            assert text(pg.main_frame).strip() == want
        finally:
            b.close()


def test_any_shut_backdrop_fails_even_a_covered_lower_one():
    drop, link = ("oi-state-backdrop", "/a"), ("oi-state-link", "/b")
    assert shut_backdrops([drop, link, drop], {0: "covered"}) == ["0 -> /a is covered"]
    assert shut_backdrops([link], {}) == []
