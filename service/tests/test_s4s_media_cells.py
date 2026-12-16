from __future__ import annotations

import _harness

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import os  # noqa: E402

import httpx  # noqa: E402

import _cell_cross_reads as x  # noqa: E402
import actor_token  # noqa: E402
import auth  # noqa: E402
import cell_mode  # noqa: E402
import s4s_cells  # noqa: E402
import s4s_media  # noqa: E402
from _cell_cross_reads import B, C, OWNER, _cell, _env, client  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import S4SMedia  # noqa: E402

CONTROL = {**x._CELL_ENV, "OI_CELL_ROLE": "control", "OI_CELL_ID": "ctl", "OI_ACCOUNTS": ""}
KEY_FILE = "OI_CELL_ACTOR_KEY_FILE"
READS: list[tuple[str, int]] = []


def _fake_still(account_id: str, vault_id: int):
    READS.append((account_id, vault_id))
    if vault_id == 500:
        raise TimeoutError("cdn")
    return None if vault_id == 404 else (f"still {account_id}/{vault_id}".encode(), "image/png")


s4s_media._still = _fake_still


async def _mirror(account_id: str, vault_id: int) -> int:
    async with get_session() as s:
        row = S4SMedia(account_id=account_id, vault_media_id=vault_id, media_type="photo")
        s.add(row)
        await s.flush()
        return row.id


B_ROW = asyncio.run(_mirror(B, 77))
C_ROW = asyncio.run(_mirror(C, 78))


@contextlib.contextmanager
def _control():
    try:
        with _env(**CONTROL, **{KEY_FILE: str(x._tmp / "keys" / "actor_ed25519.pem")}):
            actor_token.configure("acme")
            yield
    finally:
        os.environ.pop(KEY_FILE, None)
        actor_token.configure("acme")


@contextlib.contextmanager
def _http(answer):
    seen: list[httpx.Request] = []
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        got = answer(request)
        if isinstance(got, Exception):
            raise got
        return got
    httpx.AsyncClient = lambda **kw: real(**{**kw, "transport": httpx.MockTransport(handler)})
    try:
        yield seen
    finally:
        httpx.AsyncClient = real


def _get(path: str, user: str = OWNER):
    client.cookies.clear()
    if cell_mode.cells_on() and not cell_mode.is_control():
        client.cookies.set(actor_token.COOKIE, x.ACTOR[user])
    else:
        client.cookies.set(auth.COOKIE_NAME, auth._make_cookie(user))
    return client.get(path)


def _cell_answer(request: httpx.Request) -> httpx.Response:
    assert actor_token.call_ok(request.headers.get("authorization"), s4s_cells.STILL_AUD)
    return httpx.Response(200, content=b"from s03", headers={"content-type": "image/webp"})


def case_control_serves_a_mirror_row_still_from_the_owners_cell() -> None:
    READS.clear()
    with _control(), _http(_cell_answer) as seen:
        r = _get(f"/admin/s4s/media/{B_ROW}")
    assert r.status_code == 200, (r.status_code, r.text[:300])
    assert (r.content, r.headers["content-type"]) == (b"from s03", "image/webp")
    assert [str(q.url) for q in seen] == [f"http://127.0.0.1:3/fleet/s4s/stills/{B}/77"]
    assert READS == [], "Control holds no OF session for another Cell's Creator"


def case_control_authorizes_on_its_mirror_before_asking_a_cell() -> None:
    with _control(), _http(_cell_answer) as seen:
        assert _get(f"/admin/s4s/media/{C_ROW}").status_code == 404
        assert _get("/admin/s4s/media/999999").status_code == 404
    assert seen == []


def case_owners_cell_down_or_refusing_reads_as_no_preview() -> None:
    for answer in (lambda _r: httpx.ConnectError("down"), lambda _r: httpx.Response(409, json={})):
        with _control(), _http(answer):
            r = _get(f"/admin/s4s/media/{B_ROW}")
        assert r.status_code == 404, (r.status_code, r.text[:300])


def case_the_cell_streams_its_own_creators_still_for_a_control_call_only() -> None:
    with _control():
        good = {"Authorization": f"Bearer {actor_token.mint_call(s4s_cells.STILL_AUD)}"}
        other = {"Authorization": f"Bearer {actor_token.mint_call('leak-creator')}"}
    READS.clear()
    with _cell("s03"):
        client.cookies.clear()
        r = client.get(f"/fleet/s4s/stills/{B}/77", headers=good)
        assert r.status_code == 200 and r.content == f"still {B}/77".encode(), (r.status_code, r.text[:300])
        assert r.headers["content-type"] == "image/png"
        assert client.get(f"/fleet/s4s/stills/{B}/77", headers=other).status_code == 403
        assert client.get(f"/fleet/s4s/stills/{B}/77").status_code == 403
        assert client.get(f"/fleet/s4s/stills/{B}/404", headers=good).status_code == 404
        assert client.get(f"/fleet/s4s/stills/{B}/500", headers=good).status_code == 404
    with _cell("s02"):
        assert client.get(f"/fleet/s4s/stills/{B}/77", headers=good).status_code == 409
    assert READS == [(B, 77), (B, 404), (B, 500)]


def case_box_reads_the_still_with_the_owners_own_session() -> None:
    READS.clear()
    with _env(), _http(lambda _r: AssertionError("a Box calls no Cell")) as seen:
        r = _get(f"/admin/s4s/media/{B_ROW}")
    assert r.status_code == 200 and r.content == f"still {B}/77".encode(), (r.status_code, r.text[:300])
    assert READS == [(B, 77)] and seen == []


_harness.run()
