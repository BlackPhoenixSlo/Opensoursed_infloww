from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import event as sa_event  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import audit_log  # noqa: E402
import auth  # noqa: E402
import employees  # noqa: E402
from db.engine import engine  # noqa: E402

IDS = fx.seed_two_agencies()
OWNER, OTHER, AID = IDS["agency_a_owner"], IDS["agency_b_owner"], IDS["creator_a"]
MINE = asyncio.run(employees._ensure_owner_employee(OWNER, "a"))
EMP = asyncio.run(employees.get_or_create_mirror_employee("agent-x", OWNER, display_name="x", color=None))
THEIRS = asyncio.run(employees.get_or_create_mirror_employee("agent-y", OTHER, display_name="y", color=None))
PATH = "/api/of/v2/chats/1/messages"
_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _count(_conn, _cursor, statement, *_a):
    _sql.append(statement)


def _elsewhere(statement: str, *params) -> None:
    code = "import sqlite3,sys\nc=sqlite3.connect(sys.argv[1],timeout=10)\nc.execute(sys.argv[2],sys.argv[3:])\nc.commit()\n"
    subprocess.run([sys.executable, "-c", code, str(_harness.DB_PATH), statement, *map(str, params)],
                   check=True, timeout=30)


def _send_as(emp_id: int, admin: bool = False) -> tuple[int | None, int | None, int]:
    user = SimpleNamespace(id=OWNER, username="a", is_admin=admin)
    req = SimpleNamespace(headers={"x-employee-id": str(emp_id)}, state=SimpleNamespace(), query_params={})

    async def ask():
        token = auth._request_user.set(user)
        try:
            return (await employees.resolve_outbound_employee_id(req, AID),
                    await audit_log._actor_employee_id(req, PATH, AID, user, None))
        finally:
            auth._request_user.reset(token)
    _sql.clear()
    sent, audited = asyncio.run(ask())
    return sent, audited, len([q for q in _sql if "FROM employees" in q])


def case_a_send_reads_the_employee_once_then_not_at_all():
    _elsewhere("UPDATE accounts SET color = color || '0' WHERE id = ?", AID)
    assert _send_as(EMP) == (EMP, EMP, 1)
    assert _send_as(EMP) == (EMP, EMP, 0)


def case_someone_elses_or_missing_employee_falls_back_to_the_owner():
    for emp in (THEIRS, 987654):
        for _ in range(2):
            assert _send_as(emp)[:2] == (MINE, MINE), emp
    assert _send_as(THEIRS, admin=True)[:2] == (THEIRS, THEIRS)
    assert _send_as(987654, admin=True)[:2] == (MINE, MINE)


def case_an_employee_moved_or_deleted_by_another_process_stops_at_once():
    assert _send_as(EMP)[0] == EMP
    _elsewhere("UPDATE employees SET user_id = ? WHERE id = ?", OTHER, EMP)
    assert _send_as(EMP)[:2] == (MINE, MINE)
    _elsewhere("UPDATE employees SET user_id = ? WHERE id = ?", OWNER, EMP)
    assert _send_as(EMP)[:2] == (EMP, EMP)
    _elsewhere("DELETE FROM employees WHERE id = ?", EMP)
    with sqlite3.connect(_harness.DB_PATH) as db:
        assert not db.execute("SELECT 1 FROM employees WHERE id = ?", (EMP,)).fetchone()
    assert _send_as(EMP)[:2] == (MINE, MINE)


_harness.run()
