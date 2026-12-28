from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "service" / "tests"))
import _harness

_harness.bootstrap()
sys.path.insert(0, str(ROOT / "fanvue"))
sys.path.insert(0, str(ROOT / "loyalfans"))

import fanvue_ids
import loyalfans_ids as ids
from loyalfans_session import LoyalFansAPIError
from test_loyalfans_session import refusal

FAN = "SYNTHETIC-fan-uid-0000000000000000000000000a1"
MS = 1767323045187


def message(n: int) -> str:
    return f"695735a5{n:016x}"


def test_a_fan_uid_becomes_a_digit_string_and_comes_back_with_its_case() -> None:
    alias = ids.fan_alias("acct-Fan", FAN)
    assert type(alias) is str and alias.isdigit()
    assert ids.fan_alias("acct-Fan", FAN) == alias
    assert ids.fan_alias("acct-Fan", FAN.lower()) != alias
    fanvue_ids.clear_cache()
    assert ids.fan_uid("acct-Fan", alias) == ids.fan_uid("acct-Fan", int(alias)) == FAN


def test_two_creators_do_not_share_an_alias_and_account_case_matters() -> None:
    alias = ids.fan_alias("acct-Case", FAN)
    assert refusal(lambda: ids.fan_uid("acct-case", alias)).status_code == 404


def test_an_id_outside_the_character_rule_is_refused_not_cut() -> None:
    for raw in ("", "a" * 129, "a b", "a/b", "a\n", "é", "a.b", None, 5, True, ["a"]):
        assert type(refusal(lambda: ids.fan_alias("acct-Rule", raw))) is ids.BadId, raw
    assert ids.fan_uid("acct-Rule", ids.fan_alias("acct-Rule", "a" * 128)) == "a" * 128
    for raw in ("", message(1)[:-1], message(1) + "0", message(1).upper(), "g" * 24, message(1) + "\n", None):
        assert type(refusal(lambda: ids.message_aliases("acct-Rule", [(raw, MS)]))) is ids.BadId, raw


def test_a_fan_uid_the_map_would_lower_case_is_refused() -> None:
    shaped = "0f0f0f0f-0000-4000-8000-00000000000a"
    assert ids.fan_uid("acct-Shape", ids.fan_alias("acct-Shape", shaped)) == shaped
    assert type(refusal(lambda: ids.fan_alias("acct-Shape", shaped.upper()))) is ids.BadId


def test_an_unknown_alias_raises_and_is_never_guessed() -> None:
    fan = ids.fan_alias("acct-Unknown", FAN)
    for call in (lambda: ids.fan_uid("acct-Unknown", int(fan) + 1), lambda: ids.message_uid("acct-Unknown", fan),
                 lambda: ids.fan_uid("acct-Unknown", "x"), lambda: ids.fan_uid("acct-Unknown", ""),
                 lambda: ids.fan_uid("acct-Unknown", "9" * 40), lambda: ids.fan_uid("acct-Unknown", None)):
        e = refusal(call)
        assert type(e) is ids.UnknownAlias and isinstance(e, LoyalFansAPIError) and e.status_code == 404


def test_message_aliases_follow_real_milliseconds_then_uid() -> None:
    late, early, tie_b, tie_a = message(1), message(2), message(4), message(3)
    page = [(late, MS + 728), (tie_b, MS + 5), (early, MS), (tie_a, MS + 5)]
    got = dict(zip([u for u, _ in page], ids.message_aliases("acct-Ms", page)))
    assert got[early] == "1767323045187500"
    assert got[tie_a] == "1767323045192500" and got[tie_b] == "1767323045192501"
    assert got[late] == "1767323045915500"
    assert ids.sent_ms(got[late]) == MS + 728
    assert ids.message_uid("acct-Ms", got[late]) == late


def test_k_stays_inside_the_millisecond() -> None:
    first = ids.message_aliases("acct-K", [(message(n), MS) for n in range(500)])
    assert first[-1] == "1767323045187999"
    assert type(refusal(lambda: ids.message_aliases("acct-K", [(message(600), MS)]))) is ids.BadId
    older = ids.message_aliases("acct-K", [(message(700 + n), MS) for n in range(500)], older=True)
    assert min(older) == "1767323045187000"
    assert type(refusal(lambda: ids.message_aliases("acct-K", [(message(9999), MS)], older=True))) is ids.BadId


def test_a_message_without_an_alias_is_none_and_milliseconds_must_be_milliseconds() -> None:
    assert ids.known_message("acct-None", message(1)) is None
    alias, = ids.message_aliases("acct-None", [(message(1), MS)])
    assert ids.known_message("acct-None", message(1)) == alias
    for seconds in (1767323045, 0, -1, 10**14):
        assert type(refusal(lambda: ids.message_aliases("acct-None", [(message(2), seconds)]))) is ids.BadId
    assert ids.millis("1767323045187") == MS
    assert (ids.millis("1500000000000"), ids.millis("4999999999999")) == (1500000000000, 4999999999999)
    for raw in ("1767323045", 1767323045187, None, "1767323045187.0", "", "x", "17673230451870", "9999999999999",
                "0000000000000", "1499999999999", "5000000000000"):
        assert type(refusal(lambda: ids.millis(raw))) is ids.BadId, raw


def test_a_message_keeps_its_birth_second_when_its_time_moves_later() -> None:
    born = 1767323145
    uid = f"{born:08x}" + "0" * 16
    assert ids.born_ms(uid, (born + 300) * 1000 + 187) == born * 1000
    assert ids.born_ms(uid, born * 1000 + 187) == born * 1000 + 187
    assert ids.born_ms(uid, (born - 2) * 1000 + 187) == (born - 2) * 1000 + 187
    assert ids.born_ms("0" * 24, born * 1000) == born * 1000
