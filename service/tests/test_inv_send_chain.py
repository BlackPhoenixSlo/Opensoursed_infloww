#!/usr/bin/env python3
from __future__ import annotations

import _harness

import send_chain


def case_html_wrapped_restricted_offplatform_is_refused() -> None:
    v = send_chain.chain("<p><b>meet</b> me</p>", [], False, restrict=True)
    assert v.text is None and v.stage == "offplatform", v


def case_emoji_split_restricted_word_is_rewritten_after_strip() -> None:
    v = send_chain.chain("m🔥eet", [], True, restrict=True)
    assert v.text == "meeet", v


if __name__ == "__main__":
    _harness.run()
