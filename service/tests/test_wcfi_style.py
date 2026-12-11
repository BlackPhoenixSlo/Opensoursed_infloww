#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from automations import wcfi_style as ws  # noqa: E402
from automations._bubbles import _strip_html  # noqa: E402

BIG = '<span class="m-editor-fs__l m-editor-fc__blue-1"><strong>'


def case_rating_score_goes_big_blue_and_llm_text_is_escaped():
    out = ws.rating_html("omg <3 its so thick & veiny 🥵\n9/10 easy")
    assert out == f"<p>omg &lt;3 its so thick &amp; veiny 🥵<br />{BIG}9/10</strong></span> easy</p>", out


def case_rating_only_last_score_is_styled_and_no_score_stays_plain():
    out = ws.rating_html("last time 8/10\nthis one 9.5/10")
    assert out.count(BIG) == 1 and f"{BIG}9.5/10</strong>" in out and "8/10" in out, out
    assert ws.rating_html("so nice 🥵") == "so nice 🥵"


def case_caption_headline_rich_plain_and_empty():
    body = "ok u get it cause i like ur dick"
    assert ws.caption("{pct}% OFF 😈", body, 30, True) == f"<p>{BIG}30% OFF 😈</strong></span><br />{body}</p>"
    assert ws.caption("{pct}% OFF 😈", body, 30, False) == f"30% OFF 😈\n{body}"
    assert ws.caption("", "ok u get {pct}% off", 30, True) == "ok u get 30% off"
    assert ws.caption("{pct}% OFF 😈", "take {pct}% off", 30, True) == "take 30% off"


def case_bold_pct_only_plain_lines_with_a_pct_off():
    assert ws.bold_pct("if i like it u get 30% off 😈") == "<p>if i like it u get <strong>30% off</strong> 😈</p>"
    assert ws.bold_pct("lol no 😂") == "lol no 😂"
    assert ws.bold_pct("<p>30% off</p>") == "<p>30% off</p>"


def case_second_repeat_emoji_dropped_across_parts_and_prev_message():
    got = ws.drop_repeat_emoji(["u want more? 😈", "send me a pic, u get 30% off 😈"])
    assert got == ["u want more? 😈", "send me a pic, u get 30% off"], got
    assert ws.drop_repeat_emoji(["ok 30% off 😈😈"]) == ["ok 30% off 😈"]
    assert ws.drop_repeat_emoji(["send it 😈 now"], prev="ill rate it 😈") == ["send it now"]
    assert ws.drop_repeat_emoji(["<p>so hot 🥵<br />x</p>"], prev="🥵") == ["<p>so hot<br />x</p>"]


def case_emoji_only_part_is_kept_not_dropped():
    assert ws.drop_repeat_emoji(["😈"], prev="hey 😈") == ["😈"]


def case_dress_dedupes_always_and_bolds_only_when_rich():
    parts = ["u want more? 😈", "u get 30% off 😈"]
    assert ws.dress(parts, "", False) == ["u want more? 😈", "u get 30% off"]
    assert ws.dress(parts, "", True) == ["u want more? 😈", "<p>u get <strong>30% off</strong></p>"]


def case_strip_html_turns_breaks_into_newlines():
    assert _strip_html(f"<p>{BIG}9/10</strong></span><br />easy<br>ok</p>") == "9/10\neasy\nok"


def case_dropped_emoji_leaves_no_space_inside_the_bold():
    cap = ws.caption("{pct}% OFF 😈", "ok u get it", 60, True)
    assert "OFF </strong>" not in ws.drop_repeat_emoji([cap], "nice 😈")[0]


if __name__ == "__main__":
    _harness.run()
