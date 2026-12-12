from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402

import accounts as account_registry  # noqa: E402
import bg_lane  # noqa: E402
import purchase_notifications  # noqa: E402

_harness.make_client()
import server  # noqa: E402

account_registry.get_account = lambda aid: {"id": aid, "nickname": aid}
account_registry.get_platform = lambda aid: "onlyfans"

CAP = server._ACCOUNT_LANE_TOTAL
CAP_BG = server._ACCOUNT_LANE_BACKGROUND


def _get(aid: str, priority: str, entered: list[str], name: str) -> threading.Thread:
    req = types.SimpleNamespace(method="GET", headers={"x-account-id": aid, "x-priority": priority},
                                query_params={}, url=types.SimpleNamespace(path=f"/api/of/v2/chats/{name}"))

    def run() -> None:
        token = server._request_ctx.set(req)
        try:
            server._proxy(lambda: entered.append(name))
        finally:
            server._request_ctx.reset(token)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def _until(pred, what: str, timeout: float = 5.0) -> None:
    end = time.monotonic() + timeout
    while not pred():
        if time.monotonic() > end:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(0.005)


def _hold_all(total) -> int:
    held = 0
    while total.acquire(blocking=False):
        held += 1
    return held


def case_chat_open_enters_before_queued_refresh_work():
    aid = "acc_lane_user_first"
    total, bg = server._lanes_for(aid)
    held = _hold_all(total)
    assert held == CAP
    entered: list[str] = []
    refresh = [_get(aid, "background", entered, f"bg{i}") for i in range(CAP_BG)]
    _until(lambda: bg.held == CAP_BG, "refresh work to queue on the full lane")
    time.sleep(0.05)
    click = _get(aid, "user", entered, "click")
    time.sleep(0.05)
    assert entered == [], entered
    total.release()
    _until(lambda: entered, "a freed slot")
    assert entered[0] == "click", f"the chatter's click waited behind refresh work: {entered}"
    for _ in range(held - 1):
        total.release()
    for t in (*refresh, click):
        t.join(5)
    assert sorted(entered) == sorted(["click", *(f"bg{i}" for i in range(CAP_BG))]), entered
    assert total._value == CAP and bg.held == 0


def case_queued_users_keep_arrival_order():
    aid = "acc_lane_user_fifo"
    total, _bg = server._lanes_for(aid)
    held = _hold_all(total)
    entered: list[str] = []
    users = []
    for i in range(3):
        users.append(_get(aid, "user", entered, f"u{i}"))
        time.sleep(0.05)
    total.release()
    for t in users:
        t.join(5)
    assert entered == ["u0", "u1", "u2"], entered
    for _ in range(held - 1):
        total.release()
    assert total._value == CAP


def case_background_takes_a_free_slot_without_waiting():
    aid = "acc_lane_bg_free"
    entered: list[str] = []
    _get(aid, "background", entered, "bg").join(5)
    assert entered == ["bg"]
    total, bg = server._lanes_for(aid)
    assert total._value == CAP and bg.held == 0


def case_requestless_work_never_takes_a_creator_lane_slot():
    aid = "acc_lane_requestless"
    gate = threading.Event()
    started: list[int] = []

    def boot_read() -> None:
        server._proxy(lambda: (started.append(1), gate.wait(5)))
    pumps = [threading.Thread(target=boot_read, daemon=True) for _ in range(CAP + 2)]
    for t in pumps:
        t.start()
    _until(lambda: len(started) == CAP + 2, "requestless reads in flight")
    assert aid not in server._account_lanes
    entered: list[str] = []
    _get(aid, "user", entered, "click").join(2)
    gate.set()
    for t in pumps:
        t.join(5)
    assert entered == ["click"], "a click must not wait behind requestless work"
    assert server._lanes_for(aid)[0]._value == CAP


def case_background_gets_a_slot_after_a_user_streak():
    lane = bg_lane.UserFirstLane(1)
    assert lane.acquire(blocking=False)
    order: list[str] = []
    queued: list[str] = []

    def waiter(name: str, user: bool) -> threading.Thread:
        def run() -> None:
            lane.acquire(user=user)
            order.append(name)
            lane.release()
        t = threading.Thread(target=run, daemon=True)
        t.start()
        queued.append(name)
        _until(lambda: len(lane._users) + len(lane._background) == len(queued), f"{name} queued")
        return t
    threads = [waiter("bg", False)] + [waiter(f"u{i}", True) for i in range(6)]
    lane.release()
    for t in threads:
        t.join(5)
    assert order == ["u0", "u1", "u2", "u3", "bg", "u4", "u5"], order
    assert lane._value == 1


def case_sale_poll_queues_with_clicks_not_behind_full_background_work():
    aid = "acc_lane_sale_poll"
    total, bg = server._lanes_for(aid)
    held = _hold_all(total)
    entered: list[str] = []

    class Feed:
        def get_json(self, _path):
            entered.append("sale")
            return {"list": []}

    def queued(n: int, what: str) -> None:
        _until(lambda: len(total._users) + len(total._background) == n, what)
    threads = [_get(aid, "background", entered, f"bg{i}") for i in range(CAP_BG)]
    queued(CAP_BG, "background sub-cap full")
    threads.append(_get(aid, "background", entered, "bg_more"))
    time.sleep(0.05)
    threads.append(_get(aid, "user", entered, "u0"))
    queued(CAP_BG + 1, "u0 queued")
    sale = threading.Thread(target=asyncio.run, args=(purchase_notifications.poll_purchases(aid, Feed(), urgent=True),), daemon=True)
    sale.start()
    threads.append(sale)
    queued(CAP_BG + 2, "sale poll queued")
    threads.append(_get(aid, "user", entered, "u1"))
    queued(CAP_BG + 3, "u1 queued")
    total.release()
    for t in threads:
        t.join(5)
    assert entered[:3] == ["u0", "sale", "u1"], f"the sale poll waited behind background work: {entered}"
    for _ in range(held - 1):
        total.release()
    assert total._value == CAP and bg.held == 0


class _Interrupted(BaseException):
    pass


def _lane_with_wait(on_wait):
    lane = bg_lane.UserFirstLane(1)
    assert lane.acquire(blocking=False)

    class Event(threading.Event):
        def wait(self, timeout=None):
            on_wait(lane)
            raise _Interrupted

    real, bg_lane.threading.Event = bg_lane.threading.Event, Event
    try:
        lane.acquire()
    except _Interrupted:
        pass
    else:
        raise AssertionError("the wait was meant to be interrupted")
    finally:
        bg_lane.threading.Event = real
    return lane


def case_interrupted_wait_leaves_no_queued_waiter():
    lane = _lane_with_wait(lambda _lane: None)
    assert not lane._users and not lane._background, "an interrupted waiter stayed queued"
    lane.release()
    assert lane._value == 1


def case_interrupted_wait_after_a_handoff_returns_the_slot():
    lane = _lane_with_wait(lambda lane: lane.release())
    assert lane._value == 1, "a slot handed to an interrupted waiter leaked"


def case_over_release_still_raises():
    total, _bg = server._lanes_for("acc_lane_over_release")
    try:
        total.release()
    except ValueError:
        return
    raise AssertionError("releasing a slot nobody holds must raise")


_harness.run()
