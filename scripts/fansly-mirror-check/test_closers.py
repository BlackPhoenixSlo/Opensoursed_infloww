import re

import pytest

from closers import discover, exit_code, generated, no_reach, pick, plant_closer, plant_failures, plant_x, public, result_of, round_of, row_lines, summary


def wire(path, label, tag="div", classes=(), backdrop=False):
    return {"backdrop": backdrop, "label": label, "path": path, "tag": tag, "classes": list(classes)}


P = "/fansly-manager/profile"
EDIT = [
    wire("/fansly-manager/messages", "Open", classes=("nav-bar-item", "sm-mobile-hidden")),
    wire(P, "Open", classes=("nav-dropdown-item", "dropdown-item")),
    wire(P, "Toggle", classes=("edit-profile",)),
    wire(P, "Open", classes=("tab-nav-item2", "flex-1", "selected")),
    wire("/fansly-manager/profile/media", "Open", classes=("tab-nav-item2", "flex-1")),
    wire(P, "Close", classes=("xdModal", "back-drop"), backdrop=True),
    wire(P, "Close", tag="i", classes=("fa-fw", "fal", "fa-xmark", "blue-1-hover-only", "pointer", "hover-effect")),
    wire(P, "Close", classes=("btn", "large")),
    wire(P, "Close", classes=("btn", "solid-blue", "save-changes", "large")),
]


def test_profile_edit_closers_are_the_backdrop_the_toggle_and_the_close_wires_not_the_openers():
    got = [(c["sig"], c["wrong"]) for c in discover("profile/state-edit", EDIT)]
    assert got == [
        ("div.edit-profile", False),
        ("backdrop", False),
        ("i.blue-1-hover-only.fa-fw.fa-xmark.fal", False),
        ("div.btn.large", False),
        ("div.btn.large.save-changes.solid-blue", False),
    ]


T = "/fansly-manager/messages/thread"


@pytest.mark.parametrize("w, want", [
    (wire(T, "Lorem ipsum", tag="i", classes=("fa-fw", "fa", "fa-xmark")), (False, "i.fa.fa-fw.fa-xmark")),
    (wire("/fansly-manager/messages/thread/state-menu", "Lorem ipsum"), None),
    (wire(T, "Open"), None),
    (wire("/fansly-mirror/pages/messages/thread/state-notes-edit.html", "Close", tag="i", classes=("fa-xmark",)), (True, "i.fa-xmark")),
    (wire("/fansly-manager/messages", "Toggle", classes=("avatar-container",)), (True, "div.avatar-container")),
    (wire("/fansly-manager/home", "Close", classes=("back-drop",), backdrop=True), (False, "backdrop")),
])
def test_only_a_closer_found_by_label_pointing_off_the_parent_is_a_wrong_target_a_backdrop_is_clicked(w, want):
    got = [(c["wrong"], c["sig"]) for c in discover("messages/thread/state-notes-edit", [w])]
    assert got == ([want] if want else [])


def test_same_signature_closers_on_one_state_are_numbered_in_document_order():
    ws = [wire(P, "Close", classes=("btn", "large")), wire(P, "Close", classes=("back-drop",), backdrop=True),
          wire(P, "Close", classes=("large", "btn")), wire(P, "Close", classes=("btn", "large")),
          wire(P, "Close", classes=("back-drop",), backdrop=True)]
    assert [c["sig"] for c in discover("profile/state-edit", ws)] == [
        "div.btn.large", "backdrop", "div.btn.large#2", "div.btn.large#3", "backdrop#2"]


B2 = [wire(P, "Close", classes=("btn", "large")), wire(P, "Close", classes=("back-drop",), backdrop=True), wire(P, "Close", classes=("btn", "large"))]


@pytest.mark.parametrize("fresh, sig, want", [
    (B2, "div.btn.large#2", "div.btn.large#2"),
    (B2, "backdrop", "backdrop"),
    (B2[1:], "div.btn.large", None),
    (B2[1:], "backdrop", "backdrop"),
    (B2 + [wire(P, "Close", classes=("large", "btn"))], "div.btn.large", None),
    (B2[:2], "div.btn.large#2", None),
    ([wire("/x", "Close", classes=("btn", "large")), B2[1], B2[2]], "div.btn.large", None),
])
def test_a_round_refinds_its_closer_only_when_its_same_signature_group_kept_its_size(fresh, sig, want):
    group = sum(c["sig"].split("#")[0] == sig.split("#")[0] for c in discover("profile/state-edit", B2))
    got = pick(discover("profile/state-edit", fresh), sig, group)
    assert (got and got["sig"]) == want


@pytest.mark.parametrize("reached, landed, want", [
    (True, True, "closed"),
    (True, False, "not-closed"),
    (False, False, "unreachable"),
    (None, False, "not-closed"),
])
def test_a_round_is_unreachable_only_when_the_probe_found_no_point_and_a_missing_frame_or_error_is_not_closed(reached, landed, want):
    assert round_of(reached, landed) == want


@pytest.mark.parametrize("rounds, want", [
    (["closed"], "closed"),
    (["closed", "closed", "closed"], "closed"),
    (["not-closed"], "not-closed"),
    (["closed", "not-closed", "not-closed"], "not-closed"),
    (["unreachable"], "unreachable"),
    (["unreachable", "unreachable", "unreachable"], "unreachable"),
    (["closed", "unreachable", "closed"], "not-closed"),
    (["unreachable", "not-closed", "unreachable"], "not-closed"),
])
def test_a_closer_is_closed_only_when_every_round_closed_and_unreachable_only_when_no_round_reached_it(rounds, want):
    assert result_of(rounds) == want


X = "i.blue-1-hover-only.fa-fw.fa-xmark.fal"
EDIT_URL, EDIT_DOC = "/fansly-manager/profile/state-edit", "/fansly-mirror/pages/profile/state-edit.html"
OK = ("closed", P, "/fansly-mirror/pages/profile/index.html")
NO = ("not-closed", EDIT_URL, EDIT_DOC)
UN = ("unreachable", EDIT_URL, EDIT_DOC)
W = f"FAIL: desktop profile/state-edit {X}: wrong target"


@pytest.mark.parametrize("vp, rounds, wrong, want", [
    ("desktop", [OK], None, []),
    ("desktop", [OK, OK, OK], None, [f"repeat desktop profile/state-edit {X}: 3/3"]),
    ("desktop", [NO], None, [f"FAIL: desktop profile/state-edit {X}: not closed (top {EDIT_URL}, frame {EDIT_DOC})"]),
    ("phone", [NO, OK, ("not-closed", EDIT_URL, None)], None,
     [f"repeat phone profile/state-edit {X}: 1/3", f"FAIL: phone profile/state-edit {X}: not closed (top {EDIT_URL}, frame None)"]),
    ("desktop", [OK, UN], None,
     [f"repeat desktop profile/state-edit {X}: 1/2", f"FAIL: desktop profile/state-edit {X}: not closed (top {EDIT_URL}, frame {EDIT_DOC})"]),
    ("desktop", [UN], None, []),
    ("desktop", [UN, UN, UN], None, [f"repeat desktop profile/state-edit {X}: 0/3"]),
    ("desktop", [], EDIT_DOC, [f"{W} {EDIT_DOC}"]),
    ("desktop", [], "/fansly-manager/messages/thread", [f"{W} /fansly-manager/messages/thread"]),
    ("desktop", [], "/somewhere/else", [f"{W} (other path)"]),
    ("desktop", [], "/fansly-mirror/assets/a.png", [f"{W} (other path)"]),
    ("desktop", [], "/fansly-manager/Nova%20Alpha", [f"{W} (other path)"]),
    ("desktop", [], "/fansly-manager/nova-alpha", [f"{W} (other path)"]),
    ("desktop", [], "/fansly-mirror/pages/nova-alpha.html", [f"{W} (other path)"]),
    ("desktop", [("not-closed", "/fansly-manager/nova-alpha", "/fansly-mirror/pages/x/y.html")], None,
     [f"FAIL: desktop profile/state-edit {X}: not closed (top (other path), frame (other path))"]),
])
def test_row_lines_follow_the_spec_formats_and_print_only_generated_route_paths(vp, rounds, wrong, want):
    known = generated(["profile/index", "profile/state-edit", "messages/thread", "messages/thread/state-notes-edit"])
    assert row_lines(vp, "profile/state-edit", X, rounds, known, wrong) == want


def res(result, vp="desktop", state="profile/state-edit", sig=X):
    return {"viewport": vp, "state": state, "sig": sig, "result": result}


H = "home/state-avatar-menu"
ROWS = [res("closed"), res("closed", sig="backdrop"), res("not-closed", sig="div.btn.large"),
        res("unreachable", sig="div.edit-profile"), res("wrong-target", sig="div.btn.large#2"),
        res("closed", state=H, sig="backdrop"), res("closed", state=H, sig="backdrop", vp="phone")]
LOG = [{"method": "GET", "url": "u"}, {"method": "GET", "url": "v", "aborted": "off localhost"}, {"method": "GET", "url": "w"}]


def test_summary_counts_closed_over_reachable_per_viewport_and_both():
    states = [("desktop", "profile/state-edit"), ("desktop", H), ("phone", "profile/state-edit"), ("phone", H)]
    assert summary(ROWS, states, LOG) == [
        "closers desktop: closed 3/4 reachable, unreachable 1, States 2",
        "closers phone: closed 1/1 reachable, unreachable 0, States 2",
        "closers: closed 4/5 (desktop+phone)",
        "requests: 3 logged, 1 aborted",
    ]


def test_summary_of_one_viewport_names_only_that_viewport():
    assert summary(ROWS[:1], [("desktop", "profile/state-edit")], []) == [
        "closers desktop: closed 1/1 reachable, unreachable 0, States 1",
        "closers: closed 1/1 (desktop)",
        "requests: 0 logged, 0 aborted",
    ]


@pytest.mark.parametrize("vp, state, want", [
    ("desktop", "profile/state-edit", None),
    ("desktop", H, None),
    ("phone", "profile/state-edit", "FAIL: phone profile/state-edit: no reachable Closer"),
    ("desktop", "tracking-links/state-create", "FAIL: desktop tracking-links/state-create: no Closer checked"),
])
def test_a_state_whose_closers_are_all_unreachable_or_wrong_has_no_reachable_closer_and_one_with_no_rows_was_not_checked(vp, state, want):
    rows = ROWS + [res("unreachable", vp="phone"), res("wrong-target", vp="phone", sig="div.btn.large#2")]
    assert no_reach(vp, state, rows) == want


ONE = [("desktop", "profile/state-edit")]
OK_LOG = [{"method": "GET", "url": "u"}]


@pytest.mark.parametrize("rows, states, log, failures, want", [
    ([res("closed")], ONE, OK_LOG, [], 0),
    ([res("closed"), res("unreachable", sig="backdrop")], ONE, OK_LOG, [], 0),
    ([res("closed"), res("not-closed", sig="backdrop")], ONE, OK_LOG, [], 1),
    ([res("closed"), res("wrong-target", sig="backdrop")], ONE, OK_LOG, [], 1),
    ([res("unreachable")], ONE, OK_LOG, [], 1),
    ([{"viewport": "phone", "state": "home/state-avatar-menu", "result": "unreachable"}], [("phone", "home/state-avatar-menu")], OK_LOG, [], 0),
    ([], [("phone", "home/state-avatar-menu")], OK_LOG, [], 1),
    ([], ONE, OK_LOG, [], 1),
    ([res("closed")], ONE + [("phone", "profile/state-edit")], OK_LOG, [], 1),
    ([res("closed"), res("unreachable", vp="phone")], ONE + [("phone", "profile/state-edit")], OK_LOG, [], 1),
    ([res("closed"), res("unreachable", vp="phone", sig="backdrop"), res("not-closed", vp="phone")], ONE + [("phone", "profile/state-edit")], OK_LOG, [], 1),
    ([res("closed")], ONE, [], [], 1),
    ([res("closed")], ONE, OK_LOG, ["setup: request off localhost aborted"], 1),
    ([], [], OK_LOG, [], 1),
])
def test_exit_is_zero_only_when_every_state_had_a_closer_checked_every_reachable_closer_closed_and_the_relay_is_clean(rows, states, log, failures, want):
    assert exit_code(rows, states, log, failures) == want


def test_a_closers_json_row_carries_exactly_the_spec_fields_and_never_the_href():
    r = {**res("closed"), "href": "/fansly-manager/profile?creator=fa1", "top": P, "frame": "/fansly-mirror/pages/profile/index.html", "default_prevented": True,
         "href_has_creator": True, "frame_ready_state": "complete", "top_before": EDIT_URL, "top_after": P}
    assert list(public(r)) == ["viewport", "state", "sig", "result", "top", "frame", "default_prevented", "href_has_creator",
                               "frame_ready_state", "top_before", "top_after"]
    assert "/fansly-manager/profile?creator=fa1" not in public(r).values()


EDIT_HTML = ('<div class="xdModal back-drop"><a class="oi-state-backdrop" href="/fansly-manager/profile" target="_top" aria-label="Close"></a>'
             '<i _ngcontent-ng-c1="" class="fa-fw fal fa-xmark blue-1-hover-only pointer hover-effect"><a class="oi-state-link" href="/fansly-manager/profile" target="_top" aria-label="Close"></a></i>'
             '<div class="btn large"><a class="oi-state-link" href="/fansly-manager/profile" target="_top" aria-label="Close"></a></div>')


def test_the_plant_points_only_the_x_at_hash_keeping_its_class_and_label():
    html, n = plant_x(EDIT_HTML)
    assert n == 1
    x = re.search(r'<i\b[^>]*\bfa-xmark\b[^>]*>\s*<a ([^>]*)>', html).group(1)
    assert re.search(r'href="([^"]*)"', x).group(1) == "#"
    assert 'class="oi-state-link"' in x and 'aria-label="Close"' in x


def test_the_plant_reports_zero_when_no_x_is_there():
    assert plant_x("<p>no closer</p>") == ("<p>no closer</p>", 0)


@pytest.mark.parametrize("host, status, ok", [
    ("localhost", 200, True),
    ("127.0.0.1", 200, True),
    ("example.invalid", 200, False),
    ("localhost", 302, False),
    ("localhost", 404, False),
])
def test_plant_fetch_is_local_and_does_not_follow_redirects(host, status, ok):
    from unittest.mock import Mock

    route = Mock()
    path = "/fansly-mirror/pages/profile/state-edit.html"
    route.request.url = f"http://localhost{path}"
    response = route.fetch.return_value
    response.url = f"http://{host}{path}"
    response.status = status
    response.text.return_value = '<i class="fa-xmark"><a class="oi-state-link" href="/profile"></a></i>'
    failures = []
    assert plant_closer(route, {}, failures)
    route.fetch.assert_called_once_with(max_redirects=0)
    assert route.fulfill.called is ok
    assert route.abort.called is not ok
    assert bool(failures) is not ok


@pytest.mark.parametrize("log, failed", [
    ([], True),
    ([{"method": "GET", "url": "http://localhost/fansly-manager/home"}], True),
    ([{"method": "GET", "url": "http://localhost/x", "planted": 0}], True),
    ([{"method": "GET", "url": "http://localhost/x", "planted": 1}], False),
])
def test_a_plant_run_that_substituted_no_closer_fails(log, failed):
    assert bool(plant_failures(log)) == failed
