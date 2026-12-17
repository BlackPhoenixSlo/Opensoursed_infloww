import _harness
_harness.bootstrap()

import asyncio
from unittest.mock import patch

import automation_executor as ax
from db.engine import get_session
from db.models import Account, Employee


def case_wake_burst_coalesces_drain_and_skips_redundant_housekeeping():
    async def _go():
        drain_calls = 0
        mat_calls = 0
        sweep_calls = 0

        orig_due = ax._due_job_pairs
        orig_mat = ax._materialize_due_rules
        orig_sweep = ax._sweep_expired_leases

        async def _count_due(*a, **kw):
            nonlocal drain_calls
            drain_calls += 1
            return await orig_due(*a, **kw)

        async def _count_mat(*a, **kw):
            nonlocal mat_calls
            mat_calls += 1
            return await orig_mat(*a, **kw)

        async def _count_sweep(*a, **kw):
            nonlocal sweep_calls
            sweep_calls += 1
            return await orig_sweep(*a, **kw)

        gap_ctx = patch.object(ax, "_WAKE_MIN_GAP_S", 0.2) if hasattr(ax, "_WAKE_MIN_GAP_S") else patch.dict({}, {})
        with (
            gap_ctx,
            patch.object(ax, "_due_job_pairs", _count_due),
            patch.object(ax, "_materialize_due_rules", _count_mat),
            patch.object(ax, "_sweep_expired_leases", _count_sweep),
        ):
            sup = asyncio.create_task(ax.automation_supervisor())
            try:
                await asyncio.sleep(0.05)
                for _ in range(15):
                    ax.wake_supervisor()
                    await asyncio.sleep(0.01)
                await asyncio.sleep(0.28)
            finally:
                sup.cancel()
                try:
                    await sup
                except asyncio.CancelledError:
                    pass
                ax._wake_event = None
        return drain_calls, mat_calls, sweep_calls

    drain_calls, mat_calls, sweep_calls = asyncio.run(_go())
    assert drain_calls <= 4, f"expected wake burst to coalesce to <=4 drains, got {drain_calls}"
    assert mat_calls <= 1, f"expected <=1 _materialize_due_rules during quiet wake burst, got {mat_calls}"
    assert sweep_calls <= 1, f"expected <=1 _sweep_expired_leases during quiet wake burst, got {sweep_calls}"


def case_first_wake_from_idle_still_drains_promptly():
    async def _go():
        aid = "ndb_sup_wake_fast"
        async with get_session() as s:
            s.add(Account(id=aid))
            emp = Employee(display_name="Op", color="#aaaaaa")
            s.add(emp)
            await s.flush()
            emp_id = emp.id
        ran = asyncio.Event()
        from automation_registry import register

        @register("ndb_sup_test_noop")
        async def _noop(account_id, payload, *, run_id):
            ran.set()
            return {}

        sup = asyncio.create_task(ax.automation_supervisor())
        try:
            await asyncio.sleep(0.05)
            await ax.enqueue_job(aid, "ndb_sup_test_noop", payload={})
            ax.wake_supervisor()
            await asyncio.wait_for(ran.wait(), timeout=0.5)
        finally:
            sup.cancel()
            try:
                await sup
            except asyncio.CancelledError:
                pass
            ax._wake_event = None

    asyncio.run(_go())


def case_poke_and_operator_jobs_bypass_wake_gap_immediately():
    async def _go():
        aid = "ndb_sup_wake_op"
        async with get_session() as s:
            s.add(Account(id=aid))
            emp = Employee(display_name="Op", color="#aaaaaa")
            s.add(emp)
            await s.flush()
            emp_id = emp.id
        ran = asyncio.Event()
        from automation_registry import register

        @register("ndb_sup_test_op_noop")
        async def _op_noop(account_id, payload, *, run_id):
            ran.set()
            return {}

        poked_drain = asyncio.Event()
        orig_mat = ax._materialize_due_rules

        async def _watch_mat(notes):
            if (aid, "ndb_sup_test_op_noop") in ax._poked:
                ax._poked.discard((aid, "ndb_sup_test_op_noop"))
                poked_drain.set()
            return await orig_mat(notes)

        with (
            patch.object(ax, "_WAKE_MIN_GAP_S", 2.0),
            patch.object(ax, "_materialize_due_rules", _watch_mat),
        ):
            sup = asyncio.create_task(ax.automation_supervisor())
            try:
                await asyncio.sleep(0.05)
                ax.wake_supervisor()
                await asyncio.sleep(0.05)
                ax.wake_supervisor()
                await asyncio.sleep(0.02)
                ax.poke_rule(aid, "ndb_sup_test_op_noop")
                await asyncio.wait_for(poked_drain.wait(), timeout=0.4)

                ax.wake_supervisor()
                await asyncio.sleep(0.02)
                await ax.enqueue_job(aid, "ndb_sup_test_op_noop", payload={}, created_by_employee_id=emp_id)
                ax.wake_supervisor()
                await asyncio.wait_for(ran.wait(), timeout=0.4)
            finally:
                sup.cancel()
                try:
                    await sup
                except asyncio.CancelledError:
                    pass
                ax._wake_event = None
                ax._urgent_wake_event = None

    asyncio.run(_go())


if __name__ == "__main__":
    _harness.run(
        case_wake_burst_coalesces_drain_and_skips_redundant_housekeeping,
        case_first_wake_from_idle_still_drains_promptly,
        case_poke_and_operator_jobs_bypass_wake_gap_immediately,
    )
