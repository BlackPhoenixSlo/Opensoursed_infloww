import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mocks import BASE, DARK_FRAME, DARK_FRAME_EARLY, OVERLAY, OVERLAY_OUTSIDE, deep, reach
from navigate import PLAIN, WIRE, closers, onward, openers, reachable, wires

M = "/loyalfans-manager"
STATE = f"""<body style="margin:0;min-height:600px"><a class="oi-state-backdrop" aria-label="Close" target="_top" href="{M}/home?creator=of1" style="position:fixed;inset:0;z-index:1"></a>
<a class="oi-state-link" aria-label="Toggle" target="_top" href="{M}/home?creator=of1">t</a>
<a class="oi-state-link" aria-label="Close" target="_top" href="{M}/home?creator=of1">x</a>
<a class="oi-state-link" aria-label="Open" target="_top" href="{M}/home/state-photos?creator=of1">p</a>
<a target="_top" href="{M}/messages?creator=of1" style="position:relative;z-index:2">m</a><a target="_top" href="{M}/home/state-photos">s</a><a href="#">none</a></body>"""


def on(html, check):
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": 640, "height": 480})
            pg.route("**/*", lambda r: r.fulfill(content_type="text/html", body=html)); pg.goto(f"{BASE}/x")
            return check(pg.main_frame)
        finally:
            b.close()


def test_a_state_closes_by_its_close_control_then_the_backdrop_then_the_toggle():
    ws = on(STATE, lambda fr: wires(fr, WIRE))
    assert closers(ws) == [2, 0, 1]
    assert openers(ws) == {f"{M}/home/state-photos": [3]}


def test_onward_links_skip_states_visited_pages_and_unwired_anchors():
    ws = on(STATE, lambda fr: wires(fr, PLAIN))
    pages = {f"{M}/home", f"{M}/messages", f"{M}/home/state-photos"}
    assert onward(ws, pages, {f"{M}/home"}) == [0]
    assert onward(ws, pages, {f"{M}/home", f"{M}/messages"}) == []


def test_a_covered_link_is_not_reachable():
    assert on(STATE, lambda fr: reachable(fr, PLAIN, [0])) == 0
    assert on(STATE.replace("z-index:2", "z-index:0"), lambda fr: reachable(fr, PLAIN, [0])) is None


def test_a_wire_shown_on_hover_is_reached_and_one_that_stays_hidden_is_not():
    card = '<body style="margin:0"><style>a{display:none;width:40px;height:20px}CSS</style><div class="card" style="width:200px;height:100px"><a href="#x">e</a></div></body>'
    at = lambda css: on(card.replace("CSS", css), lambda fr: reach(fr, "a", 0)[1])
    assert "x" in at(".card:hover a{display:block}")
    assert at("")["why"] == "hidden"


def test_a_link_on_the_back_of_a_flip_card_is_reached_once_the_card_has_turned():
    card = """<body style="margin:0"><style>.card{width:200px;height:100px;perspective:600px}.in{position:relative;height:100%;transform-style:preserve-3d;transition:transform 1.2s}
.card:hover .in{transform:rotateY(180deg)}.in>*{position:absolute;inset:0;backface-visibility:hidden}.back{transform:rotateY(180deg)}</style>
<div class="card"><div class="in"><div class="front">f</div><div class="back"><a href="#x" style="position:absolute;left:0;top:60px;width:60px;height:20px">m</a></div></div></div></body>"""

    assert on(card, lambda fr: reach(fr, "a", 0)[1]) == {"x": 30, "y": 10}


def test_the_dark_keys_are_loyalfans_own():
    page = '<html data-theme="dark" class="CLS"><body class="darkMode">x</body></html>'
    assert on(page.replace("CLS", "dark"), lambda fr: (fr.evaluate(DARK_FRAME_EARLY), fr.evaluate(DARK_FRAME))) == (True, True)
    assert on(page.replace("CLS", ""), lambda fr: (fr.evaluate(DARK_FRAME_EARLY), fr.evaluate(DARK_FRAME))) == (True, False)


def test_a_cdk_dialog_with_room_around_it_is_an_overlay_with_an_outside():
    pane = '<body><div class="cdk-overlay-container" style="position:fixed;inset:0"><mat-dialog-container style="position:absolute;SIZE">x</mat-dialog-container></div></body>'
    assert on(pane.replace("SIZE", "top:40px;left:40px"), lambda fr: deep(fr, OVERLAY_OUTSIDE, OVERLAY)) is True
    full = pane.replace("SIZE", "inset:0")
    assert on(full, lambda fr: deep(fr, OVERLAY_OUTSIDE, OVERLAY)) is False
    assert on(full.replace("<body>", '<body><p role="dialog" style="margin:40px;height:0;width:0"></p>'), lambda fr: deep(fr, OVERLAY_OUTSIDE, OVERLAY)) is False
