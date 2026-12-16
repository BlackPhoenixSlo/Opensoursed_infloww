import _harness

from automations import full_ai_sell as fs


def case_price_ok_handles_huge_numbers_without_overflow():
    huge = "$" + "9" * 309
    assert fs.price_ok(huge, 1000) is False
    assert fs.price_ok(huge, None) is False
    assert fs.quoted_cents(huge) is None


def case_clamp_quote_never_exceeds_list_price():
    for list_cents in (300, 500, 999, 1000, 1500, 5000):
        for asked in (None, 0, 100, list_cents, list_cents + 500):
            got = fs.clamp_quote(list_cents, asked)
            assert got <= list_cents, (list_cents, asked, got)
            assert got >= 0, (list_cents, asked, got)


_harness.run()
