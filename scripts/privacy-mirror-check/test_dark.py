import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mocks import LIGHT_BLOCKS, LIGHT_PLACEHOLDERS, deep

FEED = '<body style="margin:0;background:#121212"><x-feed></x-feed><script>document.querySelector("x-feed").attachShadow({mode: "open"}).innerHTML = `<span><div class="app-wc" style="height:400px;background:FEED"><div class="card" style="height:40px;background:#fff"></div></div></span>`</script></body>'


def test_a_light_block_in_a_shadow_root_is_found_and_dark_or_small_ones_are_not():
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": 640, "height": 480})
            for feed, want in [("rgb(249, 246, 242)", ["div.app-wc rgb(249, 246, 242)"]), ("#1a1a1a", []), ("rgba(255, 255, 255, 0.1)", [])]:
                pg.set_content(FEED.replace("FEED", feed))
                assert deep(pg.main_frame, LIGHT_BLOCKS, 0.15) == want, feed
        finally:
            b.close()


ROWS = '<body style="margin:0;background:#000"><x-chat></x-chat><script>document.querySelector("x-chat").attachShadow({mode: "open"}).innerHTML = `<div class="app-wc"><div class="el-skeleton__item el-skeleton__circle" style="width:48px;height:48px;background:SKELETON"></div><div class="avatar-wrapper" style="width:70px;height:70px;background-color:AVATAR"></div><div class="el-switch__action" style="width:16px;height:16px;background:#fff"></div></div>`</script></body>'


def test_small_light_skeletons_and_avatars_are_found_but_dark_ones_and_other_light_bits_are_not():
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": 640, "height": 480})
            for skeleton, avatar, want in [
                ("#F5F2F0", "#F8F5F3", ["div.el-skeleton__item.el-skeleton__circle rgb(245, 242, 240)", "div.avatar-wrapper rgb(248, 245, 243)"]),
                ("linear-gradient(90deg, #f0f2f5 25%, #fff 37%)", "#2a2c2f", ["div.el-skeleton__item.el-skeleton__circle rgba(0, 0, 0, 0)"]),
                ("linear-gradient(90deg, #2a2c2f 25%, #3a3c3f 37%)", "#2a2c2f", []),
            ]:
                pg.set_content(ROWS.replace("SKELETON", skeleton).replace("AVATAR", avatar))
                assert deep(pg.main_frame, LIGHT_PLACEHOLDERS) == want, (skeleton, avatar)
                assert deep(pg.main_frame, LIGHT_BLOCKS, 0.15) == [], "the 15% rule misses these"
        finally:
            b.close()
