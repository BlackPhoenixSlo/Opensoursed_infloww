import importlib.util
import json
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

SRC = Path(__file__).parents[2] / "scripts/media-memory-bench/bench.py"
spec = importlib.util.spec_from_file_location("media_memory_bench", SRC)
mb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mb)


@pytest.mark.parametrize("only, profile, jobs, want", [
    ("chat,of_home", "desktop,phone", 1, ["desktop:chat", "desktop:of_home", "phone:chat", "phone:of_home"]),
    ("sweep", "phone", 4, [f"phone:sweep{i}" for i in range(4)]), ("sweep2", "phone", 2, ["phone:sweep2"]),
    ("chta", "phone", 1, None), ("chat,", "phone", 1, None), ("sweep9", "phone", 1, None), ("chat", "phnoe", 1, None), ("chat", "phone", 0, None), ("chat", "phone", 2, None)])
def test_an_unknown_name_or_job_count_is_refused(only, profile, jobs, want):
    if want:
        assert mb.pick(only, profile, jobs) == want
    else:
        with pytest.raises(SystemExit) as e:
            mb.pick(only, profile, jobs)
        assert e.value.code not in (0, None)


def test_every_screen_runs_by_default():
    assert mb.pick("", "phone", 1) == [f"phone:{n}" for n in mb.SCREENS]


def test_a_busy_port_is_refused():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.listen()
        with pytest.raises(SystemExit, match=f"port {port} is taken"):
            mb.need_free(port)
    mb.need_free(port)


@pytest.mark.parametrize("runs, failed, want", [
    ({"phone": {"chat": {"pss_mb": 1}}}, [], []), ({"phone": {"chat": {"pss_mb": 1}}}, ["phone:of_home"], ["no result from phone:of_home"]),
    ({"phone": {"chat": {"error": "HTTP 500"}}}, [], ["phone chat: HTTP 500"]), ({}, [], ["nothing ran"])])
def test_problems_names_what_was_not_measured(runs, failed, want):
    assert mb.problems(runs, failed) == want


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = SimpleNamespace(exits={}, result=None, procs=[], tmp=tmp_path / "tmp", out=tmp_path / "out.json")
    w.tmp.mkdir()

    class Proc:
        def __init__(self, args, env=None, **_):
            self.args, self.stopped = args, False
            self.kind = "relay" if "relay_guarded" in args[1] else "next" if args[0] == "node" else "work"
            if self.kind == "work" and w.result is not None:
                (Path(env["DEMO_SHOTS_TMP"]) / "phone-chat.json").write_text(json.dumps(w.result))
            w.procs.append(self)

        def poll(self):
            return w.exits.get(self.kind)

        def terminate(self):
            self.stopped = True

        def wait(self, _s=None):
            pass

    monkeypatch.setattr(mb, "subprocess", SimpleNamespace(Popen=Proc, run=lambda *_, **__: None, STDOUT=None, TimeoutExpired=TimeoutError))
    monkeypatch.setattr(mb, "urllib", SimpleNamespace(request=SimpleNamespace(urlopen=lambda *_, **__: SimpleNamespace(read=lambda: b""))))
    monkeypatch.setattr(mb.signal, "signal", lambda *_: None)
    monkeypatch.setattr(mb, "head", lambda: "a" * 40)
    monkeypatch.setattr(mb, "need_free", lambda *_: None)
    monkeypatch.setattr(mb, "BUILT", tmp_path / "built")
    mb.BUILT.write_text("a" * 40)
    for k in ("DEMO_SHOTS_ROOT", "DEMO_SHOTS_TMP", "DEMO_SHOTS_APP", "DEMO_SHOTS_RELAY"):
        monkeypatch.setenv(k, "")
    w.args = SimpleNamespace(only="chat", profile="phone", jobs=1, port=1, tmp=str(w.tmp), out=str(w.out), keep=False, settle=0, flag=[], inject=[],
                             detail=False, gpu=False, pressure=False, unmatched=False, shots=None)
    return w


@pytest.mark.parametrize("result, code", [({"chat": {"pss_mb": 1}}, None), (None, 1), ({"chat": {"error": "HTTP 500"}}, 1)])
def test_a_failed_job_exits_1_after_the_file_is_written(world, result, code):
    world.exits, world.result = {"work": 0 if result else 1}, result
    if code is None:
        mb.run(world.args)
    else:
        with pytest.raises(SystemExit) as e:
            mb.run(world.args)
        assert e.value.code == code
    assert json.loads(world.out.read_text()) == {"commit": "a" * 10, "runs": {"phone": result} if result else {}}
    assert list(world.tmp.iterdir()) == []


def test_a_stop_signal_ends_every_process_and_clears_the_folder(world, monkeypatch):
    monkeypatch.setattr(mb, "time", SimpleNamespace(time=lambda: 0, sleep=lambda _s: mb.on_term()))
    with pytest.raises(SystemExit) as e:
        mb.run(world.args)
    assert e.value.code == 143 and [p.kind for p in world.procs if p.stopped] == ["relay", "next", "work"]
    assert list(world.tmp.iterdir()) == []


def test_a_server_that_dies_at_the_start_keeps_its_logs(world):
    world.exits = {"next": 1}
    with pytest.raises(SystemExit, match="logs in"):
        mb.run(world.args)
    assert [f.name for d in world.tmp.iterdir() for f in sorted(d.iterdir())] == ["next.log", "relay.log"]


@pytest.mark.parametrize("built", ["b" * 40, None])
def test_a_build_of_another_commit_is_refused(world, built):
    mb.BUILT.write_text(built) if built else mb.BUILT.unlink()
    with pytest.raises(SystemExit, match="bench.py build"):
        mb.run(world.args)
    assert world.procs == []


@pytest.mark.parametrize("status, url, err", [(200, "http://x/creators", None), (404, "http://x/creators", "HTTP 404"), (200, "http://x/login", "landed on /login")])
def test_a_screen_that_did_not_load_is_an_error(status, url, err):
    page = SimpleNamespace(url=url, goto=lambda *_, **__: SimpleNamespace(status=status), wait_for_timeout=lambda _ms: None)
    step = mb.screens(SimpleNamespace(thread={"account_id": 1, "fan_id": 2}))["notifications"][0][1]
    if err:
        with pytest.raises(RuntimeError, match=err):
            step(page, "http://x")
    else:
        step(page, "http://x")


def test_a_memory_dump_that_never_ends_is_an_error(monkeypatch):
    ticks = iter(range(0, 999, 10))
    monkeypatch.setattr(mb, "time", SimpleNamespace(time=lambda: next(ticks)))
    m = mb.Meter.__new__(mb.Meter)
    m.browser_cdp, m.page = SimpleNamespace(on=lambda *_: None, send=lambda *_: None), SimpleNamespace(wait_for_timeout=lambda _ms: None)
    with pytest.raises(RuntimeError, match="never finished"):
        m.dump()
