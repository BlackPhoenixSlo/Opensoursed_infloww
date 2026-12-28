import json
import sys
from functools import partial
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import clickall
from clickall import INERT, INERT_REAL, KINDS, base, check_inert, entry, load_inert, pages_of, patched, unlisted, without_text


def row(result="dead-broken", page="home", sig="button.go [page]", label="Caio Mareviva", vp="desktop", chrome=False, **more):
    return {"viewport": vp, "page": page, "signature": sig, "label": label, "result": result, "chrome": chrome, **more}


def test_the_committed_lists_have_a_known_kind_and_a_reason():
    assert check_inert(INERT) is INERT and check_inert(INERT_REAL) is INERT_REAL


@pytest.mark.parametrize("bad", [
    entry("home", "button.go [page]", "not-yet", " "),
    entry("home", "button.go [page]", "write", "posts"),
    entry("home", "button.go [page]", "covered", "a dialog lies over it"),
    entry("home", "button.go [page]", "not-yet", "later", covered_by="frame div [page]"),
    entry("home", "button.go [page]", "covered", "off to the side", covered_by="frame offscreen"),
])
def test_an_entry_without_a_reason_or_with_a_wrong_kind_is_refused(bad):
    with pytest.raises(ValueError):
        check_inert([bad])


def test_the_list_file_gives_one_entry_per_control_and_page(tmp_path):
    f = tmp_path / "inert.json"
    f.write_text(json.dumps([
        {"kind": "not-yet", "reason": "not captured", "controls": {"a [page]": ["home", "fans"], "a [nav.x]": ["*"]}},
        {"kind": "covered", "reason": "under the menu", "covered_by": "frame div [page]", "controls": {"a [page]": ["home"]}},
    ]))
    assert check_inert(load_inert(f)) == [
        entry("home", "a [page]", "not-yet", "not captured"), entry("fans", "a [page]", "not-yet", "not captured"), entry("*", "a [nav.x]", "not-yet", "not captured"),
        entry("home", "a [page]", "covered", "under the menu", covered_by="frame div [page]")]


def test_the_paste_list_names_every_page_and_chrome_once():
    assert pages_of([row(page=p) for p in ("messages/thread", "home", "messages", "home")]) == ["home", "messages", "messages/thread"]
    assert pages_of([row(page=f"settings/{p}") for p in "dcba"]) == [f"settings/{p}" for p in "abcd"]
    assert pages_of([row(chrome=True), row(page="fans", chrome=True)]) == ["*"]


def test_unlisted_groups_by_signature_and_leaves_alive_listed_and_covered_out():
    rows = [row(), row(vp="phone"), row(page="fans"), row("alive"), row("inert-by-design", kind="not-yet"),
            row("unreachable", sig="a.x [page]", why="covered", covered_by="frame div.veil [page]"),
            row("unreachable", sig="a.y [page]", why="covered", covered_by="frame div [page]", kind="covered")]
    assert unlisted(rows) == [("button.go [page]", "dead", ["fans", "home"], ["desktop", "phone"], 3),
                              ("a.x [page]", "frame div.veil [page]", ["home"], ["desktop"], 1)]


def test_real_tree_rows_carry_no_text():
    rows = [row(), row("error", why="Timeout clicking Caio Mareviva"), row("unreachable", why="covered", covered_by="frame div [page]")]
    without_text(rows)
    assert "Caio" not in str(rows) and rows[2]["why"] == "covered"


STUB = """<body><app-header style="display:block"><button class="notifications">Bell</button></app-header>
<button class="go">Go</button><button class="publish" disabled>Post now</button>
<div class="cdk-overlay-pane"><button class="new-folder">New folder</button></div></body>"""


def collected(html):
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(); pg.set_content(html)
            return [(base.signature(c["tag"], c["classes"], c["landmark"]), c["chrome"], c["modal"]) for c in pg.evaluate(base.COLLECT, [base.MODAL, None])]
        finally:
            b.close()


def test_the_header_is_shared_chrome_and_the_cdk_overlay_a_modal():
    assert collected(STUB) == [("button.notifications [app-header]", True, False), ("button.go [page]", False, False),
                               ("button.publish [page]", False, False), ("button.new-folder [div.cdk-overlay-pane]", False, True)]


MENU = """<body style="margin:0"><button style="position:absolute;top:0;left:0;width:200px;height:40px">Page</button>
<app-menu-model><div style="position:fixed;top:0;left:0;width:100px;height:300px;z-index:5;background:#ddd"><button style="margin-top:100px">Media Cloud</button></div></app-menu-model>
<a class="oi-state-backdrop" style="position:fixed;inset:0;z-index:1"></a>OVER</body>"""
OVER = '<div class="cdk-overlay-container" style="position:fixed;inset:0;z-index:9"><mat-dialog-container style="position:absolute;top:60%;left:60%"><button>Close</button></mat-dialog-container></div>'


@pytest.mark.parametrize("over, want", [("", ["behind", "hit"]), (OVER, ["behind", "behind", "hit"])], ids=["menu open", "dialog over the menu"])
def test_what_lies_under_the_menu_or_under_a_dialog_is_behind_not_unreachable(over, want):
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(); pg.set_content(MENU.replace("OVER", over)); found = pg.evaluate(base.COLLECT, [base.MODAL, None])
            at = [pg.evaluate(base.PROBE, [i, base.MODAL]) for i, c in enumerate(found) if c["tag"] == "button"]
            assert ["hit" if "x" in a else "behind" if a["behind"] else a for a in at] == want
        finally:
            b.close()


@pytest.mark.parametrize("style, want", [
    ("position:fixed;left:-300px;width:300px;height:100%", ("parked", ["drawer"])),
    ("position:fixed;left:-100px;width:300px;height:100%", ("frame", None)),
    ("position:absolute;left:-300px;width:300px;height:100%", ("frame", None)),
], ids=["closed drawer", "drawer half out", "no drawer"])
def test_only_a_fixed_panel_wholly_off_screen_names_itself(style, want):
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(); pg.set_content(f'<body style="margin:0"><div class="drawer" style="{style}"><button style="width:50px;height:20px">Back</button></div></body>')
            pg.evaluate(base.COLLECT, [base.MODAL, None])
            at = pg.evaluate(base.PROBE, [0, base.MODAL])
            assert (at["where"], at["by"] and at["by"]["classes"]) == want
        finally:
            b.close()


@pytest.mark.parametrize("name", clickall.SWITCHES)
def test_a_planted_button_is_collected_and_no_list_covers_it(name):
    found = collected(f"<body>{clickall.PLANTS[name]}</body>")
    assert len({sig for sig, *_ in found}) == 1
    rows = [row("dead", sig=found[0][0])]
    base.classify(rows, INERT, {("desktop", "home")})
    assert rows[0]["result"] == "dead-broken"


SWEPT = [row("alive"), row("dead", sig="button.notifications [app-header]", chrome=True), row("dead", sig="button.notifications [app-header]", chrome=True, vp="phone")]


CONTROLS = ["<input type=button value=x>", "<input type=submit>", "<input type=reset>", "<input type=image alt=x>", "<input type=checkbox>", "<input type=radio>", "<select><option>x</select>",
            "<details><summary>x</summary></details>", *(f"<span role={r}>x</span>" for r in ("button", "menuitem", "menuitemcheckbox", "option", "tab", "switch", "checkbox", "radio", "link")), '<div class="oi-dead">x</div>']


def test_every_kind_of_control_is_collected_whatever_its_cursor():
    assert len(collected(f"<body><style>*{{cursor:default!important}}</style>{''.join(f'<p>{c}</p>' for c in CONTROLS)}</body>")) == len(CONTROLS)


TWINS = '<body><style>.t{display:block;width:90px;height:30px}</style>%s</body>'


def judged(monkeypatch, html, vp="desktop"):
    from queue import Queue
    from threading import Lock
    monkeypatch.setattr(base, "SETTLE_MS", 300); monkeypatch.setattr(base, "sign_in", lambda pg, *_: pg.goto(base.BASE)); monkeypatch.setattr(base, "mirror_frame", lambda pg, *_: pg.main_frame)
    def context(browser, _relay, **viewport):
        ctx = browser.new_context(**viewport); ctx.route("**/*", lambda r: r.fulfill(content_type="text/html", body=html)); return ctx
    monkeypatch.setattr(base, "new_context", context)
    jobs, results = Queue(), Queue(); jobs.put((vp, "home")); jobs.put(None)
    base.worker(jobs, results, {}, Lock())
    return [r["result"] for r in results.get_nowait()["rows"]]


def test_a_page_without_a_control_is_an_error_and_a_focus_trap_is_no_control(monkeypatch):
    assert judged(monkeypatch, TWINS % '<div class="cdk-visually-hidden" tabindex="0">x</div>') == ["error"]


def test_a_page_of_words_only_passes_when_it_is_named(monkeypatch):
    assert base.WORDS_ONLY == {("phone", "scheduled-posts")}
    monkeypatch.setattr(base, "WORDS_ONLY", {("desktop", "home")})
    assert judged(monkeypatch, TWINS % "Nothing to show") == ["words-only"]
    assert judged(monkeypatch, TWINS % "") == ["error"]
    monkeypatch.setattr(base, "WORDS_ONLY", None)
    assert judged(monkeypatch, TWINS % "") == []


@pytest.mark.parametrize("html, want", [
    ('<button class="t" onclick="this.style.width=\'99px\'">Go</button><button class="t">Go</button>', ["alive", "dead"]),
    ('<a class="t" href="/x">Go</a><a class="t" href="/y">Go</a><a class="t">Go</a>', ["alive", "alive", "dead"]),
    ('<a class="t" href="/x">Go</a><a class="t" href="/x">Go</a>', ["alive"]),
    ('<button class="t">One</button><button class="t">Two</button>', ["dead"]),
    ('<label class="t" style="cursor:pointer"><input type="checkbox" disabled hidden>One</label><label class="t" style="cursor:pointer"><input type="checkbox" hidden>Two</label>', ["dead", "alive"]),
    ('<div style="position:relative;height:40px"><button class="t">One</button><p style="position:absolute;inset:0;margin:0">x</p></div><button class="t">Two</button>', ["unreachable", "dead"]),
    ('<style>@keyframes spin{to{transform:rotate(360deg)}}</style><div style="width:40px;height:20px;animation:spin 1s linear infinite"><i>x</i></div><button class="t">Go</button>', ["dead"]),
    ('<style>@keyframes grow{to{width:200px}}</style><div id="d" style="width:40px;height:20px"></div><button class="t" onclick="d.style.animation=\'grow .2s forwards\'">Go</button>', ["alive"]),
    ('<button class="t" role="tab" aria-selected="true">Posts</button>', ["dead"]),
    ('<div aria-current="page"><button class="t">Home</button></div>', ["dead"]),
], ids=["wired and inert", "other targets", "same target", "other text", "disabled and live box", "covered and free", "endless spinner", "finite animation", "selected tab", "current item"])
def test_each_instance_is_judged_unless_its_wiring_is_the_same(monkeypatch, html, want):
    assert judged(monkeypatch, TWINS % html) == want


HOVER = "<meta name=viewport content='width=device-width'><style>i{display:block;width:9px;height:9px;transition:width .5s}.t:hover+i{width:180px}</style><button class='t'%s>Go</button><i></i>"


@pytest.mark.parametrize("vp", ["desktop", "phone"])
def test_a_slow_hover_effect_is_no_reaction_to_a_click(monkeypatch, vp):
    assert judged(monkeypatch, TWINS % HOVER % "", vp) == ["dead"]
    assert judged(monkeypatch, TWINS % HOVER % " onclick=\"this.style.height='99px'\"", vp) == ["alive"]


def run(monkeypatch, tmp_path, rows, *args, failures=()):
    calls = []
    monkeypatch.setattr(base, "OUT", str(tmp_path)); monkeypatch.setattr(clickall, "mirror_pages", lambda: ["home", "messages"])
    monkeypatch.setattr(base, "sweep", lambda work, n, worker: calls.append((work, n, worker)) or ([dict(r) for r in rows], [], list(failures), 0))
    with pytest.raises(SystemExit) as e: clickall.main(["--pages", "messages", *args])
    return e.value.code, calls


def test_the_sweep_covers_both_viewports_and_hands_the_plants_to_its_workers(monkeypatch, tmp_path):
    _, [(work, n, worker)] = run(monkeypatch, tmp_path, SWEPT, "--pages", "home", "--plant-dead")
    assert (work, n) == ([("desktop", "home"), ("phone", "home")], 2)
    assert isinstance(worker, partial) and worker.args == (["dead"],)


def test_a_plant_that_no_swept_page_carries_fails(monkeypatch, tmp_path):
    code, calls = run(monkeypatch, tmp_path, SWEPT, "--plant-dead")
    assert "home" in code and not calls


def test_a_dead_control_a_failed_request_and_an_unused_entry_each_fail(monkeypatch, tmp_path):
    assert run(monkeypatch, tmp_path, [*SWEPT, row("dead", page="messages")])[0] == 1
    assert run(monkeypatch, tmp_path, SWEPT, failures=["home: non-GET request"])[0] == 1
    assert run(monkeypatch, tmp_path, SWEPT[:1])[0] == 1


def test_no_worker_and_a_viewport_with_nothing_judged_fail(monkeypatch, tmp_path):
    monkeypatch.setattr(clickall, "mirror_pages", lambda: ["home"])
    with pytest.raises(SystemExit) as e: clickall.main(["--jobs", "0"])
    assert "--jobs" in str(e.value.code)
    monkeypatch.setattr(clickall, "INERT", [])
    assert run(monkeypatch, tmp_path, [row("alive"), row("alive", vp="phone")])[0] == 0
    assert run(monkeypatch, tmp_path, [row("alive")])[0] == 1


def test_real_tree_prints_the_unlisted_controls_without_their_text(monkeypatch, tmp_path, capsys):
    assert run(monkeypatch, tmp_path, [row("dead", page="messages")], "--real-tree")[0] == 1
    out = capsys.readouterr().out
    assert "unlisted: button.go [page] | dead | messages | desktop | 1" in out
    assert "Caio" not in out + (tmp_path / "report.md").read_text() + (tmp_path / "report.json").read_text()


def test_the_patched_sweep_collects_dead_controls_and_the_header_and_refuses_js_it_cannot_patch():
    assert ".oi-dead" in base.COLLECT and all("app-header" in js for js in (base.COLLECT, base.PROBE))
    with pytest.raises(SystemExit, match="no longer contains"): patched(f"{base.CHROME} {base.CONTROLS}", base.CHROME, base.CONTROLS, base.CURRENT)
