import html
import re
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from clickall import COLLECT, HOME, INERT, PROBE, SIG_MARKS, classify, empty_pages, exit_code, modal_selector, signature, strict_state_failures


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


@pytest.mark.parametrize("result", ["skipped-risky", "unreachable", "gone", "error", "no-frame"])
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


@pytest.mark.parametrize("result", ["dead", "alive", "unreachable", "skipped-risky"])
def test_a_star_entry_over_page_content_raises(result):
    with pytest.raises(ValueError):
        classify([row(result=result, page="home/index", sig="a.footer-link [footer]", chrome=False)], [entry(pages="*", sig="a.footer-link [footer]")], SWEPT)


def test_a_star_entry_over_shared_chrome_matches():
    rows = [row(page="home/index", sig="a.footer-link [footer]", chrome=True)]
    assert classify(rows, [entry(pages="*", sig="a.footer-link [footer]")], SWEPT) == []
    assert rows[0]["result"] == "inert-by-design"


RESULTS = ("alive", "dead-broken", "inert-by-design", "skipped-risky", "unreachable", "gone", "error", "no-frame")


def summary(phone=None, unused=(), modal=0, empty=()):
    clean = {k: 0 for k in RESULTS} | {"alive": 40, "inert-by-design": 3, "skipped-risky": 2, "unreachable": 1}
    return {"viewports": {"desktop": dict(clean), "phone": clean | (phone or {})},
            "empty_pages": list(empty), "unused_inert": list(unused), "dead_broken_in_state_modals": modal}


UNUSED = {"pages": "profile/*", "sig": "button.btn [page]", "label": None, "kind": "write"}


@pytest.mark.parametrize("s, failures, strict, strict_states, want", [
    (summary(), [], False, False, 0),
    (summary(), [], True, True, 0),
    (summary(empty=[("phone", "profile/index")]), [], True, False, 1),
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


@pytest.mark.parametrize("classes, marks, want", [
    (["e", "d", "c", "b", "a"], ["pencil"], "div.a.b.c.d{pencil} [page]"),
    (["small", "outline-dark-blue", "mark-read-btn", "margin-right-1", "btn"], [], "div.btn.margin-right-1.mark-read-btn.outline-dark-blue [page]"),
    (["bubble", "{pencil}"], [], "div.bubble [page]"),
])
def test_marks_follow_the_capped_classes_and_never_collide_with_a_real_class(classes, marks, want):
    assert signature("div", classes, "page", marks) == want


def test_collect_marks_only_the_controls_the_table_names():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.set_content('<style>div[tabindex] { height: 20px; }</style>'
                         '<div class="nav-bar-item" tabindex="0"><div class="nav-bar-icon"><i class="fa-magnifying-glass"></i></div></div>'
                         '<div class="nav-bar-item" tabindex="0"><div class="nav-bar-icon"><i class="fa-square-plus"></i></div></div>'
                         '<div class="nav-bar-item" tabindex="0"><div class="nav-bar-icon"><i class="fa-house-window"></i></div></div>'
                         '<div class="bubble" tabindex="0"><i class="fa-pencil"></i></div>'
                         '<div class="btn mark-read-btn" tabindex="0">Mark as read</div>')
        got = [signature(c["tag"], c["classes"], c["landmark"], c["marks"]) for c in page.evaluate(COLLECT, [modal_selector(), None, SIG_MARKS])]
        browser.close()
    assert got == ["div.nav-bar-item{magnifying-glass} [page]", "div.nav-bar-item{square-plus} [page]", "div.nav-bar-item [page]", "div.bubble{pencil} [page]", "div.btn.mark-read-btn [page]"]


@pytest.mark.parametrize("vp", ["desktop", "phone"])
@pytest.mark.parametrize("page", HOME)
@pytest.mark.parametrize("sig", ["app-account-avatar{create-story} [page]", "app-account-avatar{story} [page]", "div.bubble{arrows-rotate} [page]",
                                 "div.bubble{pencil} [page]", "div.pointer{filter-list} [page]"])
def test_feed_controls_dead_by_design_are_inert_on_home_and_its_dropdown_states(vp, page, sig):
    rows = [row(page=page, sig=sig, label="", vp=vp)]
    classify(rows, INERT, {(vp, page)})
    assert rows[0]["result"] == "inert-by-design" and rows[0]["reason"].strip()


@pytest.mark.parametrize("vp", ["desktop", "phone"])
@pytest.mark.parametrize("page, sig", [*((p, "div.bubble.xd-drag-ignore{pencil} [page]") for p in ("profile/index", "profile/media", "profile/media/pictures")),
                                       ("profile/followers", "div.bubble{arrows-rotate} [page]")])
def test_profile_edit_and_refresh_bubbles_are_inert(vp, page, sig):
    rows = [row(page=page, sig=sig, label="", vp=vp)]
    classify(rows, INERT, {(vp, page)})
    assert rows[0]["result"] == "inert-by-design"


def test_mark_as_read_keeps_its_real_class_and_its_entry():
    rows = [row(page="messages/index", sig=signature("div", ["btn", "outline-dark-blue", "small", "margin-right-1", "mark-read-btn"], "page"), label="Mark as read (1)")]
    unused = classify(rows, INERT, {("desktop", "messages/index")})
    assert rows[0]["result"] == "inert-by-design" and not any("mark-read-btn" in e["sig"] for e in unused)


@pytest.mark.parametrize("vp, page, sig", [
    ("phone", "home/index", "div.nav-bar-item [page]"),
    ("phone", "home/state-post-create", "div.nav-bar-item [page]"),
    ("desktop", "home/state-balance-menu", "app-account-avatar [page]"),
    ("phone", "home/index", "div.bubble [page]"),
])
def test_unmarked_home_controls_are_not_exempted(vp, page, sig):
    rows = [row(page=page, sig=sig, label="", vp=vp)]
    classify(rows, INERT, {(vp, page)})
    assert rows[0]["result"] == "dead-broken"


EARNINGS = "/fansly-manager/statistics/earnings"


@pytest.mark.parametrize("rows, swept, want", [
    ([], {("desktop", EARNINGS), ("phone", EARNINGS)}, [("desktop", EARNINGS), ("phone", EARNINGS)]),
    ([], {("desktop", "/fansly-manager/lists")}, [("desktop", "/fansly-manager/lists")]),
    ([row("unreachable", "profile/state-edit") | {"why": "behind"}], {("desktop", "profile/state-edit")}, [("desktop", "profile/state-edit")]),
    ([row("gone", "profile/index")], {("desktop", "profile/index")}, [("desktop", "profile/index")]),
    ([row("unreachable", "profile/state-edit"), row("alive", "profile/state-edit")], {("desktop", "profile/state-edit")}, []),
    ([row("inert-by-design", "profile/index", vp="phone")], {("desktop", "profile/index"), ("phone", "profile/index")}, [("desktop", "profile/index")]),
])
def test_a_page_counts_as_empty_unless_a_control_on_it_was_exercised(rows, swept, want):
    assert empty_pages(rows, swept) == want


@pytest.mark.parametrize("page, empty", [("/fansly-manager/scheduled", False), ("profile/index", True), ("profile/state-edit", True)])
def test_a_shared_chrome_click_elsewhere_fills_only_a_built_page(page, empty):
    rows = [row("unreachable", page) | {"why": "behind"}]
    assert empty_pages(rows, {("desktop", page)}, {("desktop", page)}) == ([("desktop", page)] if empty else [])


def test_a_page_scoped_entry_over_shared_chrome_raises():
    with pytest.raises(ValueError):
        classify([row(page="home/index", sig="a.footer-link [footer]", chrome=True)], [entry(pages="home/*", sig="a.footer-link [footer]")], SWEPT)



@pytest.mark.parametrize("vp, page, sig, label", [
    ("desktop", "statistics/overview/state-custom-range", "button.btn.modal-close.text.v2 [div.modal-header]", "Close"),
    ("desktop", "profile/state-edit", "i.blue-1-hover-only.fa.fa-pencil.margin-left-1 [div.modal-content]", ""),
    ("phone", "profile/state-edit", "i.blue-1-hover-only.fa.fa-pencil.margin-left-1 [div.modal-content]", ""),
    ("phone", "profile/state-edit", "div.btn.large.save-changes.solid-blue [div.modal-footer]", "Save"),
    *((vp, "messages/thread/state-notes-edit", sig, label) for vp in ("desktop", "phone") for sig, label in (
        ("a [div.xdModal]", "backdrop"),
        ("i.blue-1-hover-only.fa.fa-fw.fa-xmark [div.modal-header]", ""),
        ("div.btn.large.solid-blue [div.modal-content]", "Lorem ipsum dolor sit amet."),
        ("a.username-wrapper [page]", "Fan 5 Fan 2 Fan 3 Fan 4"))),
    ("desktop", "statistics/overview", "button.segment [page]", "Custom"),
    ("phone", "statistics/overview", "button.segment [page]", "Custom"),
    ("desktop", "messages/thread/state-menu", "div.dropdown-item [page]", "Fan 3"),
    ("phone", "messages/thread/state-menu", "div.dropdown-item [page]", "Lorem ipsum"),
    ("desktop", "messages/thread/state-menu", "div.dropdown-item [page]", "Notes"),
])
def test_story_18_controls_and_held_state_openers_stay_dead_broken_under_the_inert_list(vp, page, sig, label):
    rows = [row(page=page, sig=sig, label=label, vp=vp)]
    classify(rows, INERT, {(vp, page)})
    assert rows[0]["result"] == "dead-broken"


@pytest.mark.parametrize("vp", ["desktop", "phone"])
@pytest.mark.parametrize("sig, label", [
    ("a.username-wrapper [div.modal-header]", "Fan 5 Fan 2 Fan 3 Fan 4"),
    ("div.icon-right.pointer [div.modal-content]", ""),
])
def test_notes_popup_fan_link_and_clear_icon_are_inert_not_mirrored(vp, sig, label):
    rows = [row(page="messages/thread/state-notes-edit", sig=sig, label=label, vp=vp)]
    classify(rows, INERT, {(vp, "messages/thread/state-notes-edit")})
    assert (rows[0]["result"], rows[0]["kind"]) == ("inert-by-design", "not-mirrored")
    assert rows[0]["reason"].strip()


@pytest.mark.parametrize("vp", ["desktop", "phone"])
def test_the_thread_header_fan_link_and_the_other_notes_controls_are_not_claimed_by_the_notes_entries(vp):
    rows = [row(page="messages/thread", sig="a.username-wrapper [div.modal-header]", label="Fan 5 Fan 2 Fan 3 Fan 4", vp=vp),
            row(page="messages/thread/state-notes-edit", sig="div.icon-right.pointer [div.modal-header]", label="", vp=vp),
            row(page="messages/thread/state-notes-edit", sig="div.icon-right.pointer [div.modal-content]", label="Save", vp=vp)]
    classify(rows, INERT, {(vp, "messages/thread"), (vp, "messages/thread/state-notes-edit")})
    assert [r["result"] for r in rows] == ["dead-broken", "dead-broken", "dead-broken"]


PAGES = Path(__file__).resolve().parents[2] / "app/public/fansly-mirror/pages"


def wired_owner_label(page):
    m = re.search(r'<a[^>]*class="username-wrapper col-name" href="/fansly-manager/profile"[^>]*>(.*?)</a>', (PAGES / f"{page}.html").read_text(), re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", m.group(1)))).strip()[:40]


@pytest.mark.parametrize("vp", ["desktop", "phone"])
@pytest.mark.parametrize("page", ["home/index", "home/state-avatar-menu", "home/state-balance-menu", "home/state-post-create", "profile/followers", "profile/following"])
def test_the_name_link_wired_to_the_mirrored_profile_stays_dead_broken_when_dead(vp, page):
    rows = [row(page=page, sig="a.col-name.username-wrapper [page]", label=wired_owner_label(page), vp=vp)]
    classify(rows, INERT, {(vp, page)})
    assert rows[0]["result"] == "dead-broken"


def test_strict_states_requires_clicks_and_rejects_failed_state_probes():
    base = {"viewport": "desktop", "page": "tracking-links/state-edit",
            "signature": "button", "label": "Save"}
    clicked = {**base, "modal": True, "result": "alive"}
    assert not strict_state_failures([clicked], ["desktop"])
    assert strict_state_failures([], ["desktop"])
    assert strict_state_failures([clicked], ["desktop", "phone"])
    for result in ("no-frame", "error"):
        assert strict_state_failures([clicked, {**base, "result": result}], ["desktop"])
    for result in ("dead-broken", "gone", "unreachable"):
        assert strict_state_failures([clicked, {**base, "modal": True, "result": result}], ["desktop"])


EDIT_MODAL = "frame app-profile-edit-modal.active-modal [app-profile-edit-modal.active-modal]"


def state_rows(vp="phone", page="profile/state-edit", sig="a [div.xdModal]", label="backdrop", result="unreachable", covered_by=EDIT_MODAL):
    clicked = {**row("alive", page, "button.btn [div.modal-body]", "Save", vp), "modal": True}
    probe = {**row(result, page, sig, label, vp), "modal": True, **({"covered_by": covered_by} if covered_by else {})}
    rows = [clicked, probe]
    unused = classify(rows, INERT, {(vp, page)})
    return rows, unused


def test_covered_phone_edit_backdrop_passes_strict_states_and_uses_its_entry():
    rows, unused = state_rows()
    assert rows[1]["result"] == "unreachable" and rows[1]["kind"] == "covered"
    assert not strict_state_failures(rows, ["phone"])
    assert not any(e["kind"] == "covered" for e in unused)


@pytest.mark.parametrize("kw", [dict(vp="desktop"), dict(page="tracking-links/state-edit"), dict(label="Close"),
                                dict(sig="a [div.modal-content]"), dict(covered_by=None),
                                dict(covered_by="frame offscreen"), dict(covered_by="frame div.toast [div.toast]")])
def test_new_unreachable_state_modal_row_fails_strict_states(kw):
    rows, _ = state_rows(**kw)
    assert "kind" not in rows[1]
    assert strict_state_failures(rows, [rows[0]["viewport"]])


def test_covered_entry_never_claims_a_dead_row():
    rows, _ = state_rows(result="dead")
    assert rows[1]["result"] == "dead-broken"


def test_unused_covered_entry_is_reported_when_the_backdrop_turns_reachable():
    _, unused = state_rows(result="alive")
    assert [e["label"] for e in unused if e["kind"] == "covered"] == ["backdrop"]


def test_viewport_with_zero_state_modal_clicks_fails_strict_states():
    rows, _ = state_rows()
    assert strict_state_failures(rows, ["phone", "desktop"]) == ["desktop: no State modal controls clicked"]


def test_promotion_save_counts_as_modal(tmp_path):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 640, "height": 320})
        page.set_content('<app-promo-modal class="active-modal"><div class="modal-body">'
                         '<button onclick="this.textContent = \'Saved\'">Save</button>'
                         '</div></app-promo-modal>')
        candidate, = page.evaluate(COLLECT, [modal_selector(), None, SIG_MARKS])
        assert candidate["label"] == "Save" and candidate["modal"], candidate
        point = page.evaluate(PROBE, [0, modal_selector()])
        page.mouse.click(point["x"], point["y"])
        assert page.get_by_role("button", name="Saved", exact=True).count() == 1
        page.screenshot(path=str(tmp_path / "promotion-save.png"))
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
    jobs.put(("desktop", "tracking-links/state-edit", False))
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
    jobs.put(("desktop", "tracking-links/state-edit", False))
    jobs.put(None)
    clickall.worker(jobs, results, {}, Lock())

    row, = results.get_nowait()["rows"]
    assert row["label"] == "Save" and row["result"] == expected, row
    assert bool(strict_state_failures([row], ["desktop"])) == (status == 404)


@pytest.mark.parametrize("candidate", [
    row(page="statistics/content", sig="button.segment [page]", label="Custom"),
    row(page="home/state-avatar-menu", sig="div.pointer [page]", label="Another action"),
])
def test_uncaptured_controls_do_not_exempt_other_dead_controls(candidate):
    classify([candidate], INERT, {(candidate["viewport"], candidate["page"])})
    assert candidate["result"] == "dead-broken"
