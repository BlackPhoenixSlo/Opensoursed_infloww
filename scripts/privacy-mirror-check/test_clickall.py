import json
import subprocess
import sys
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from clickall import COLLECT, INERT, INERT_REAL, MODAL, PROBE, classify, exit_code, inert_for, signature, strict_state_failures, summarize, sweep, unjudged
from mocks import mirror_pages


def row(result="dead", page="profile/index", sig="button.btn [page]", label="Save", vp="desktop", chrome=False):
    return {"viewport": vp, "page": page, "signature": sig, "label": label, "result": result, "chrome": chrome}


def test_dead_without_a_match_is_dead_broken():
    rows = [row()]
    assert classify(rows, [], {("desktop", "profile/index")}) == []
    assert rows[0]["result"] == "dead-broken"


def entry(pages="profile/*", sig="button.btn [page]", label=None, vps=("desktop", "phone"), kind="write", reason="profile Save writes"):
    return {"pages": pages, "sig": sig, "label": label, "viewports": vps, "kind": kind, "reason": reason}


SWEPT = {("desktop", "profile/index"), ("phone", "profile/index")}


def test_dead_with_a_match_is_inert_by_design_with_kind_and_reason():
    rows = [row()]
    assert classify(rows, [entry()], SWEPT) == []
    assert (rows[0]["result"], rows[0]["kind"], rows[0]["reason"]) == ("inert-by-design", "write", "profile Save writes")


def test_removing_the_entry_turns_its_controls_back_to_dead_broken():
    with_entry, without = [row(), row(vp="phone")], [row(), row(vp="phone")]
    classify(with_entry, [entry()], SWEPT)
    classify(without, [], SWEPT)
    assert [r["result"] for r in with_entry] == ["inert-by-design", "inert-by-design"]
    assert [r["result"] for r in without] == ["dead-broken", "dead-broken"]
    assert not any("kind" in r or "reason" in r for r in without)


@pytest.mark.parametrize("r, e, want", [
    (row(page="profile/index"), entry(pages="profile/index"), "inert-by-design"),
    (row(page="profile/index"), entry(pages="profile/state-edit"), "dead-broken"),
    (row(page="statistics/overview/state-custom-range"), entry(pages="statistics/*"), "inert-by-design"),
    (row(page="statistics/overview/index"), entry(pages="profile/*"), "dead-broken"),
    (row(page="messages/thread/index"), entry(pages=("profile/*", "messages/*")), "inert-by-design"),
    (row(page="home/index"), entry(pages=("profile/*", "messages/*")), "dead-broken"),
    (row(page="home/index", chrome=True), entry(pages="*"), "inert-by-design"),
    (row(label="Save"), entry(label=None), "inert-by-design"),
    (row(label="Save"), entry(label="Save"), "inert-by-design"),
    (row(label="Save"), entry(label="Cancel"), "dead-broken"),
    (row(label="[redacted]"), entry(label="[redacted]"), "inert-by-design"),
    (row(label="[redacted]"), entry(label=None), "inert-by-design"),
    (row(label="[redacted]"), entry(label="Save"), "dead-broken"),
    (row(vp="phone"), entry(vps=("desktop",)), "dead-broken"),
    (row(vp="desktop"), entry(vps=("desktop",)), "inert-by-design"),
    (row(sig="button.btn [div.modal-header]"), entry(sig="button.btn [page]"), "dead-broken"),
])
def test_entry_matches_by_page_signature_label_and_viewport(r, e, want):
    classify([r], [e], {(r["viewport"], r["page"])})
    assert r["result"] == want


def test_alive_with_a_match_stays_alive_and_leaves_the_entry_unused():
    rows, e = [row(result="alive")], entry()
    assert classify(rows, [e], SWEPT) == [e]
    assert rows[0]["result"] == "alive" and "kind" not in rows[0]


@pytest.mark.parametrize("result", ["unreachable", "gone", "error", "no-frame"])
def test_not_clicked_rows_are_left_alone(result):
    rows = [row(result=result)]
    classify(rows, [entry()], SWEPT)
    assert rows[0] == row(result=result)


def test_unused_entries_come_back_in_input_order():
    a, used, b = entry(sig="a.x [page]"), entry(), entry(sig="a.y [page]")
    assert classify([row()], [a, used, b], SWEPT) == [a, b]


@pytest.mark.parametrize("swept, unused", [
    ({("desktop", "home/index")}, False),
    ({("phone", "profile/index")}, False),
    ({("desktop", "profile/state-edit")}, True),
])
def test_an_entry_is_unused_only_where_its_viewports_and_pages_were_swept(swept, unused):
    e = entry(pages="profile/*", vps=("desktop",))
    assert classify([], [e], swept) == ([e] if unused else [])


@pytest.mark.parametrize("result", ["dead", "alive", "unreachable"])
def test_a_star_entry_over_page_content_raises(result):
    with pytest.raises(ValueError):
        classify([row(result=result, page="home/index", sig="a.footer-link [footer]", chrome=False)], [entry(pages="*", sig="a.footer-link [footer]")], SWEPT)


def test_a_star_entry_over_shared_chrome_matches():
    rows = [row(page="home/index", sig="a.footer-link [footer]", chrome=True)]
    assert classify(rows, [entry(pages="*", sig="a.footer-link [footer]")], SWEPT) == []
    assert rows[0]["result"] == "inert-by-design"


RESULTS = ("alive", "dead-broken", "inert-by-design", "unreachable", "gone", "error", "no-frame")


def summary(phone=None, unused=(), modal=0, uncovered=0):
    clean = {k: 0 for k in RESULTS} | {"alive": 40, "inert-by-design": 3, "unreachable": 1}
    return {"viewports": {"desktop": dict(clean), "phone": clean | (phone or {})},
            "unused_inert": list(unused), "dead_broken_in_state_modals": modal, "uncovered_unreachable": uncovered}


UNUSED = {"pages": "profile/*", "sig": "button.btn [page]", "label": None, "kind": "write"}


@pytest.mark.parametrize("s, failures, strict, strict_states, want", [
    (summary(), [], False, False, 0),
    (summary(), [], True, True, 0),
    (summary({"dead-broken": 1}), [], False, False, 0),
    (summary({"dead-broken": 1}), [], True, False, 1),
    (summary({"error": 1}), [], False, False, 0),
    (summary({"error": 1}), [], True, False, 1),
    (summary({"no-frame": 1}), [], False, False, 0),
    (summary({"no-frame": 1}), [], True, False, 1),
    (summary({"gone": 1}), [], False, False, 0),
    (summary({"gone": 1}), [], True, False, 1),
    (summary(unused=[UNUSED]), [], False, False, 0),
    (summary(unused=[UNUSED]), [], True, False, 1),
    (summary({"dead-broken": 1}), [], False, True, 0),
    (summary({"dead-broken": 1}, modal=1), [], False, False, 0),
    (summary({"dead-broken": 1}, modal=1), [], False, True, 1),
    (summary({"unreachable": 30}), [], True, True, 0),
    (summary({"unreachable": 2}, uncovered=1), [], False, False, 0),
    (summary({"unreachable": 2}, uncovered=1), [], False, True, 0),
    (summary({"unreachable": 2}, uncovered=1), [], True, False, 1),
    (summary(), ["phone home/index: request left localhost"], False, False, 1),
    (summary(), ["inert 0 reason: identity"], True, True, 1),
])
def test_exit_code(s, failures, strict, strict_states, want):
    assert exit_code(s, failures, strict, strict_states) == want


@pytest.mark.parametrize("tag, classes, landmark, want", [
    ("button", [], "page", "button [page]"),
    ("a", ["footer-link"], "footer", "a.footer-link [footer]"),
    ("div", ["e", "d", "c", "b", "a"], "page", "div.a.b.c.d [page]"),
    ("span", ["oi-state-link", "hover:x", "w-[2px]", "a/b", "x[1]", "keep"], "page", "span.keep [page]"),
    ("a", ["nav-item"], "nav.side-nav", "a.nav-item [nav.side-nav]"),
    ("a", ["nav-item"], "div", "a.nav-item [div]"),
    ("button", ["btn"], "div.modal-footer", "button.btn [div.modal-footer]"),
    ("button", ["btn", "v2", "text", "modal-close"], "div.modal-header", "button.btn.modal-close.text.v2 [div.modal-header]"),
    ("i", ["margin-left-1", "fa", "fa-pencil", "pointer", "blue-1-hover-only"], "div.modal-content", "i.blue-1-hover-only.fa.fa-pencil.margin-left-1 [div.modal-content]"),
    ("a", ["username-wrapper"], "page", "a.username-wrapper [page]"),
    ("a", ["username-wrapper", "col-name"], "page", "a.col-name.username-wrapper [page]"),
    ("div", ["btn", "large", "solid-blue"], "div.modal-content", "div.btn.large.solid-blue [div.modal-content]"),
    ("div", ["icon-right", "pointer"], "div.modal-content", "div.icon-right.pointer [div.modal-content]"),
    ("i", ["fa-fw", "fal", "fa-xmark", "blue-1-hover-only", "pointer", "hover-effect"], "div.modal-header", "i.blue-1-hover-only.fa-fw.fa-xmark.fal [div.modal-header]"),
])
def test_signature_keeps_todays_format(tag, classes, landmark, want):
    assert signature(tag, classes, landmark) == want


def test_a_page_scoped_entry_over_shared_chrome_raises():
    with pytest.raises(ValueError):
        classify([row(page="home/index", sig="a.footer-link [footer]", chrome=True)], [entry(pages="home/*", sig="a.footer-link [footer]")], SWEPT)



PHONE_MENUS = ("home/state-phone-menu", "chat/state-phone-floating-menu")


@pytest.mark.parametrize("page", PHONE_MENUS)
def test_sweeping_a_phone_menu_page_raises(page):
    with pytest.raises(ValueError, match="phone-menu State now swept"):
        classify([], INERT, {("phone", page)})


def test_phone_menu_entries_stay_quiet_while_their_pages_are_not_swept():
    assert [e["pages"] for e in INERT if e["sig"] is None] == list(PHONE_MENUS)
    assert classify([], [e for e in INERT if e["sig"] is None], {(vp, p) for vp in ("desktop", "phone") for p in ("home/index", "chat/index")}) == []


def test_phone_menu_pages_are_neither_in_the_derived_fixture_plan_nor_the_pages_table(tmp_path):
    subprocess.run([sys.executable, str(HERE / "derive_fixture.py"), str(tmp_path / "fx")], check=True, capture_output=True)
    ids = {p["id"] for p in json.loads((tmp_path / "fx/mirror_plan.json").read_text())}
    pages = mirror_pages()
    assert pages and ids
    assert not set(PHONE_MENUS) & (ids | set(pages))


def test_strict_states_requires_clicks_and_rejects_failed_state_probes():
    base = {"viewport": "desktop", "page": "home/state-post-create",
            "signature": "button", "label": "Save"}
    clicked = {**base, "modal": True, "result": "alive"}
    assert not strict_state_failures([clicked], ["desktop"])
    assert strict_state_failures([], ["desktop"])
    assert strict_state_failures([clicked], ["desktop", "phone"])
    for result in ("no-frame", "error"):
        assert strict_state_failures([clicked, {**base, "result": result}], ["desktop"])
    for result in ("dead", "gone", "unreachable"):
        assert strict_state_failures([clicked, {**base, "modal": True, "result": result}], ["desktop"])


DIALOG = "frame div.dialog-content [div.dialog-content]"
COVERED = entry(pages="home/state-post-create", sig="a [div.dialog-overlay]", label="backdrop", vps=("phone",), kind="covered", reason="the dialog covers its own backdrop at 390 px")
COVERED["covered_by"] = DIALOG


def state_rows(vp="phone", page="home/state-post-create", sig="a [div.dialog-overlay]", label="backdrop", result="unreachable", covered_by=DIALOG):
    clicked = {**row("alive", page, "button.btn [div.modal-body]", "Save", vp), "modal": True}
    probe = {**row(result, page, sig, label, vp), "modal": True, **({"covered_by": covered_by} if covered_by else {})}
    rows = [clicked, probe]
    unused = classify(rows, [COVERED], {(vp, page)})
    return rows, unused


def test_covered_phone_dialog_backdrop_passes_strict_states_and_uses_its_entry():
    rows, unused = state_rows()
    assert rows[1]["result"] == "unreachable" and rows[1]["kind"] == "covered"
    assert not strict_state_failures(rows, ["phone"])
    assert not any(e["kind"] == "covered" for e in unused)


@pytest.mark.parametrize("kw", [dict(vp="desktop"), dict(page="chat/state-filters"), dict(label="Fechar"),
                                dict(sig="a [div.dialog-content]"), dict(covered_by=None),
                                dict(covered_by="frame offscreen"), dict(covered_by="frame div.toast [div.toast]")])
def test_new_unreachable_state_modal_row_fails_strict_states(kw):
    rows, _ = state_rows(**kw)
    assert "kind" not in rows[1]
    assert strict_state_failures(rows, [rows[0]["viewport"]])


def test_uncovered_state_backdrop_fails_strict_through_summarize():
    rows, unused = state_rows(covered_by=None)
    assert exit_code(summarize(rows, unused, ["phone"]), [], True, False) == 1


def test_covered_state_backdrop_passes_strict_through_summarize():
    rows, unused = state_rows()
    assert exit_code(summarize(rows, unused, ["phone"]), [], True, False) == 0


def test_covered_entry_never_claims_a_dead_row():
    rows, _ = state_rows(result="dead")
    assert rows[1]["result"] == "dead-broken"


def test_unused_covered_entry_is_reported_when_the_backdrop_turns_reachable():
    _, unused = state_rows(result="alive")
    assert [e["label"] for e in unused if e["kind"] == "covered"] == ["backdrop"]


def test_viewport_with_zero_state_modal_clicks_fails_strict_states():
    rows, _ = state_rows()
    assert strict_state_failures(rows, ["phone", "desktop"]) == ["desktop: no State modal controls clicked"]


def test_dialog_save_counts_as_modal(tmp_path):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 640, "height": 320})
        page.set_content('<div role="dialog" aria-modal="true" class="dialog-content">'
                         '<button onclick="this.textContent = \'Saved\'">Save</button>'
                         '</div>')
        candidate, = page.evaluate(COLLECT, [MODAL, None])
        assert candidate["label"] == "Save" and candidate["modal"], candidate
        point = page.evaluate(PROBE, [0, MODAL])
        page.mouse.click(point["x"], point["y"])
        assert page.get_by_role("button", name="Saved", exact=True).count() == 1
        page.screenshot(path=str(tmp_path / "dialog-save.png"))
        browser.close()


def test_control_under_a_state_backdrop_inside_a_shadow_root_counts_as_behind():
    shade = '<button>Logo</button><x-chat></x-chat><script>document.querySelector("x-chat").attachShadow({mode: "open"}).innerHTML = `<div class="el-overlay" style="position:fixed;inset:0"><a class="oi-state-backdrop" href="#" style="position:absolute;inset:0"></a></div>`</script>'
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 640, "height": 320})
        for html, want in [(shade, True), (shade.replace("el-overlay", "cover").replace("oi-state-backdrop", "plain"), False)]:
            page.set_content(html)
            candidate, = page.evaluate(COLLECT, [MODAL, None])
            assert candidate["label"] == "Logo"
            assert page.evaluate(PROBE, [0, MODAL])["behind"] is want, html
        browser.close()


def test_snapshot_error_preserves_other_click_rows(monkeypatch):
    from queue import Queue
    from threading import Lock

    import clickall

    html = """<div role="dialog">
      <button onclick="this.classList.add('clicked')">First</button>
      <button onclick="document.body.dataset.snapFail = 'yes'">Broken</button>
      <button onclick="this.classList.add('clicked')">Last</button>
    </div>"""
    monkeypatch.setattr(clickall, "SNAP", clickall.SNAP.replace(
        "let n = 0", "if (document.body.dataset.snapFail) throw new Error('snapshot failed'); let n = 0",
    ))
    monkeypatch.setattr(clickall, "sign_in", lambda *_: None)
    monkeypatch.setattr(clickall, "mirror_frame", lambda page, *_: page.main_frame)

    def context(browser, _relay, **viewport):
        ctx = browser.new_context(**viewport)
        ctx.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        return ctx

    monkeypatch.setattr(clickall, "new_context", context)
    jobs, results = Queue(), Queue()
    jobs.put(("desktop", "home/state-post-create"))
    jobs.put(None)
    clickall.worker(jobs, results, {}, Lock())

    rows = results.get_nowait()["rows"]
    assert [(row["label"], row["result"]) for row in rows] == [
        ("First", "alive"), ("Broken", "error"), ("Last", "alive"),
    ], rows
    assert "snapshot failed" in rows[1]["why"]
    assert len(strict_state_failures(rows, ["desktop"])) == 1


@pytest.mark.parametrize(("status", "expected"), [(200, "alive"), (404, "dead")])
def test_modal_save_requires_successful_destination(monkeypatch, status, expected):
    from queue import Queue
    from threading import Lock

    import clickall

    monkeypatch.setattr(clickall, "sign_in", lambda *_: None)
    monkeypatch.setattr(clickall, "mirror_frame", lambda page, *_: page.main_frame)

    def context(browser, _relay, **viewport):
        ctx = browser.new_context(**viewport)
        ctx.route("**/*", lambda route: route.fulfill(
            content_type="text/html",
            body='<div role="dialog"><button onclick="location.href=\'/destination\'">Save</button></div>',
        ))
        ctx.route("**/destination", lambda route: route.fulfill(status=status, body="Destination"))
        return ctx

    monkeypatch.setattr(clickall, "new_context", context)
    jobs, results = Queue(), Queue()
    jobs.put(("desktop", "home/state-post-create"))
    jobs.put(None)
    clickall.worker(jobs, results, {}, Lock())

    row, = results.get_nowait()["rows"]
    assert row["label"] == "Save" and row["result"] == expected, row
    assert bool(strict_state_failures([row], ["desktop"])) == (status == 404)


def test_a_slow_failed_answer_of_a_control_that_reacts_at_once_is_reported(monkeypatch):
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from queue import Queue
    from threading import Lock, Thread

    import clickall

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            missing = self.path == "/missing"
            if missing: time.sleep(1)
            self.send_response(404 if missing else 200); self.send_header("content-type", "text/html"); self.end_headers()
            try: self.wfile.write(b"""<button onclick="this.style.width='99px'; fetch('/missing')">Go</button>""")
            except OSError: pass

        def log_message(self, *_): pass

    site = ThreadingHTTPServer(("127.0.0.1", 0), Site); Thread(target=site.serve_forever, daemon=True).start()
    monkeypatch.setattr(clickall, "BASE", f"http://127.0.0.1:{site.server_port}")
    monkeypatch.setattr(clickall, "sign_in", lambda *_: None)
    monkeypatch.setattr(clickall, "mirror_frame", lambda page, *_: page.main_frame)
    monkeypatch.setattr(clickall, "new_context", lambda browser, _relay, **viewport: browser.new_context(**viewport))
    jobs, results = Queue(), Queue(); jobs.put(("desktop", "home/index")); jobs.put(None)
    clickall.worker(jobs, results, {}, Lock()); site.shutdown()
    out = results.get_nowait()
    assert [r["result"] for r in out["rows"]] == ["alive"]
    assert any("404" in f and "/missing" in f for f in out["failures"]), out["failures"]


@pytest.mark.parametrize(("error", "times", "want"), [
    ('Navigation to "x" is interrupted by another navigation to "y"', 3, "opened"),
    ("net::ERR_ABORTED at x", 1, "opened"),
    ('Navigation to "x" is interrupted by another navigation to "y"', 4, "raised"),
    ("net::ERR_CONNECTION_REFUSED at x", 1, "raised"),
])
def test_a_late_navigation_of_the_last_click_does_not_fail_the_next_controls(error, times, want):
    import clickall

    class Page:
        left = times

        def goto(self, *_a, **_k):
            if self.left:
                self.left -= 1
                raise RuntimeError(error)
            return "opened"

        def wait_for_load_state(self, *_a, **_k): pass
        def wait_for_timeout(self, _ms): pass

    if want == "opened":
        assert clickall.go(Page(), "x") == "opened"
    else:
        with pytest.raises(RuntimeError, match="interrupted|REFUSED"):
            clickall.go(Page(), "x")


def test_no_worker_and_no_judged_control_are_not_a_pass():
    with pytest.raises(SystemExit) as e: sweep([("desktop", "home/index")], 0, None)
    assert "--jobs" in str(e.value.code)
    assert unjudged([row("alive"), {**row("unreachable"), "viewport": "phone"}], ["desktop", "phone"]) == ["phone: no control was judged"]


def test_real_tree_flag_selects_the_real_inert_list_and_the_fixture_list_stays_the_default():
    assert inert_for(["--capture", "x", "--real-tree"]) is INERT_REAL
    assert inert_for(["--capture", "x", "--strict"]) is INERT
    assert not any(e in INERT for e in INERT_REAL)


def test_every_real_tree_entry_carries_a_kind_and_a_reason_and_each_covered_one_its_cover():
    for e in INERT_REAL:
        assert e["kind"] in ("external", "not-mirrored", "write", "covered", "platform-disabled") and e["reason"].strip()
        assert ("covered_by" in e) == (e["kind"] == "covered")


PERIOD, AVATAR = "myprivacy/state-extrato-period", "home/state-avatar-menu"
PICKER = "frame div.el-date-range-picker__header [div.el-popper]"
REAL_ROWS = [
    *(dict(page=p, sig="div.privacy-header--logo [page]", label="Privacy home page", result="unreachable", covered_by=f"frame privacy-web-{w} [page]") for p, w in (("follow/subscriptions", "onboarding"), ("settings/becomecreator", "stepflow"))),
    dict(page="profile/index", sig="button.text-menu-profile.text-muted-tabs.view-switch [page]", label="7 Media", vps=("desktop",)),
    *(dict(page=PERIOD, sig=f"td.{c} [div.el-popper]", label="3", modal=True) for c in ("disabled.normal", "disabled.prev-month", "disabled.next-month", "available", "available.today", "prev-month")),
    *(dict(page=PERIOD, sig=f"button.{a}.el-picker-panel__icon-btn [div.el-popper]", label="", modal=True) for a in ("arrow-left", "arrow-right", "d-arrow-left", "d-arrow-right")),
    *(dict(page=PERIOD, sig=f"button.{a}.el-picker-panel__icon-btn.is-disabled [div.el-popper]", label="", result="unreachable", covered_by=PICKER, modal=True) for a in ("arrow-left", "arrow-right", "d-arrow-left", "d-arrow-right")),
]


def real_rows():
    rows = []
    for spec in REAL_ROWS:
        spec = dict(spec)
        vps, extra = spec.pop("vps", ("desktop", "phone")), {k: spec.pop(k) for k in ("covered_by", "modal") if k in spec}
        rows += [{**row(vp=vp, **spec), **extra} for vp in vps]
    return rows


def test_every_real_tree_entry_matches_a_row_of_its_own_shape_so_strict_passes_with_none_unused():
    rows = real_rows()
    swept = {(r["viewport"], r["page"]) for r in rows}
    unused = classify(rows, INERT_REAL, swept)
    assert unused == []
    assert all(r["result"] == "inert-by-design" or r.get("kind") == "covered" for r in rows)
    assert exit_code(summarize(rows, unused, ["desktop", "phone"]), [], True, True) == 0
    assert not strict_state_failures(rows + [row(result="alive", page=AVATAR, vp=vp) | {"modal": True} for vp in ("desktop", "phone")], ["desktop", "phone"])


def test_the_fixture_list_leaves_the_real_tree_rows_failing():
    rows = real_rows()
    unused = classify(rows, INERT, {(r["viewport"], r["page"]) for r in rows})
    assert exit_code(summarize(rows, unused, ["desktop", "phone"]), [], True, True) == 1
