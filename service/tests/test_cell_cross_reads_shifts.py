from __future__ import annotations

import _harness

import _cell_cross_reads as x  # noqa: E402
import actor_token  # noqa: E402
import auth  # noqa: E402
import cell_mode  # noqa: E402
from _cell_cross_reads import A, B, C, CELLS, OWNER, _cell, _env, client  # noqa: E402

ROUTE = "POST /admin/stats/shift-sales"


def _shift_sales() -> set[str]:
    client.cookies.clear()
    if cell_mode.cells_on():
        client.cookies.set(actor_token.COOKIE, x.ACTOR[OWNER])
    else:
        client.cookies.set(auth.COOKIE_NAME, auth._make_cookie(OWNER))
    events = [{"clock_event_id": i, "employee_id": x._EMP["ana"], "account_id": aid,
               "in_utc": "2026-11-02T09:00:00Z", "out_utc": "2026-11-02T14:00:00Z"}
              for i, aid in enumerate((A, B, C), start=1)]
    r = client.post(ROUTE.split(" ", 1)[1], json={"events": events})
    assert r.status_code == 200, (r.status_code, r.text[:300])
    return {s["account_id"] for s in r.json()["shares"] if s["cents"] > 0}


def case_shift_sales_answer_for_own_creators_only() -> None:
    with _env():
        whole = _shift_sales()
    assert whole == {A, B}, whole
    for sid, owned in CELLS.items():
        with _cell(sid):
            got = _shift_sales()
        assert got == set(owned) & whole, (ROUTE, sid, got)


_harness.run()
