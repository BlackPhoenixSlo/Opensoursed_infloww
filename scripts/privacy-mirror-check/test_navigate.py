import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mocks import OVERLAY, OVERLAY_OUTSIDE, SHOWN, TAB_BAR, deep

HIDDEN_BAR = '<x-float></x-float><script>const r = document.querySelector("x-float").attachShadow({mode: "open"}); r.innerHTML = `<style>.pwt-tab-bar{visibility:hidden}.pwt-tab-bar__item--prominent{visibility:visible}</style><div class="pwt-tab-bar"><button class="pwt-tab-bar__item--prominent">Post</button></div>`</script>'


def test_a_tab_bar_hidden_by_visibility_counts_as_not_shown_even_with_a_visible_item_inside():
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            for html, want in [(HIDDEN_BAR, [False]), (HIDDEN_BAR.replace("visibility:hidden}", "}"), [True])]:
                pg = b.new_page()
                pg.set_content(html)
                assert deep(pg.main_frame, SHOWN, TAB_BAR) == want
        finally:
            b.close()


def test_overlay_room_is_measured_inside_the_overlay_not_the_viewport():
    drawer = '<div class="el-overlay" style="position:fixed;top:56px;left:0;right:0;bottom:0"><div role="dialog" aria-modal="true" style="position:absolute;inset:0"></div></div>'
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": 640, "height": 320})
            for html, want in [(drawer, False), (drawer.replace("inset:0", "top:0;left:0;bottom:0;width:50%"), True)]:
                pg.set_content(html)
                assert deep(pg.main_frame, OVERLAY_OUTSIDE, OVERLAY) is want, html
        finally:
            b.close()
