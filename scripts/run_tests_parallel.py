#!/usr/bin/env python3
from __future__ import annotations

import argparse
import atexit
import ctypes
import faulthandler
import fnmatch
import gc
import importlib
import json
import os
import queue
import random
import select
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import types
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SERIAL: dict[str, str] = {
    "test_chats_recent_stall.py": "times a 100-load herd against a relay subprocess; parallel neighbours skew it",
}
REPO = Path(__file__).resolve().parents[1]
CELL_PROBE_DIR = REPO / "service" / "tests" / "_cell_probe"
RUN_FILE = "_run.json"
_PREFORK_MIN_SCRIPTS = 8
_PREFORK_IMPORTS = (
    "sqlalchemy",
    "sqlalchemy.orm",
    "sqlalchemy.ext.asyncio",
    "sqlalchemy.pool",
    "sqlalchemy.dialects.sqlite.aiosqlite",
    "sqlalchemy.dialects.sqlite.pysqlite",
    "pydantic",
    "fastapi",
    "fastapi.testclient",
    "starlette",
    "httpx",
    "httpcore",
    "h11",
    "requests",
    "aiosqlite",
    "alembic",
    "alembic.config",
    "alembic.command",
    "anyio",
    "anyio._backends._asyncio",
    "uvicorn",
    "dotenv",
    "websockets",
    "PIL",
    "PIL.Image",
    "PIL.ImageDraw",
    "cryptography",
    "cryptography.fernet",
    "cryptography.hazmat.primitives.asymmetric.ed25519",
    "curl_cffi",
    "unittest.mock",
)


_LIVE: set[subprocess.Popen] = set()
_LIVE_PIDS: set[int] = set()


def _read_exact(fd: int, n: int) -> bytes:
    chunks: list[bytes] = []
    left = n
    while left > 0:
        b = os.read(fd, left)
        if not b:
            break
        chunks.append(b)
        left -= len(b)
    return b"".join(chunks)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    chunks: list[bytes] = []
    left = n
    while left > 0:
        b = sock.recv(left)
        if not b:
            break
        chunks.append(b)
        left -= len(b)
    return b"".join(chunks)


def _zygote_run_child(script: str, env: dict[str, str], out_fd: int) -> None:
    os.setsid()
    devnull = os.open(os.devnull, os.O_RDONLY)
    os.dup2(devnull, 0)
    os.close(devnull)
    os.dup2(out_fd, 1)
    os.dup2(out_fd, 2)
    os.close(out_fd)
    os.environ.clear()
    os.environ.update(env)
    tempfile.tempdir = None
    faulthandler.enable()
    random.seed()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(line_buffering=True)
    sys.argv = [script]
    abs_script = str(Path(script).resolve())
    script_dir = str(Path(abs_script).parent)
    if sys.path:
        sys.path[0] = script_dir
    else:
        sys.path.insert(0, script_dir)
    rc = 0
    try:
        mod = types.ModuleType("__main__")
        mod.__file__ = abs_script
        mod.__package__ = None
        mod.__cached__ = None
        sys.modules["__main__"] = mod
        code = compile(Path(abs_script).read_bytes(), abs_script, "exec", dont_inherit=True)
        exec(code, mod.__dict__)
    except SystemExit as exc:
        if exc.code is None:
            rc = 0
        elif isinstance(exc.code, int):
            rc = exc.code
        else:
            sys.stderr.write(f"{exc.code}\n")
            rc = 1
    except BaseException:
        traceback.print_exc()
        rc = 1
    finally:
        try:
            try:
                threading._shutdown()
            finally:
                atexit._run_exitfuncs()
        finally:
            try:
                sys.stdout.flush()
                sys.stderr.flush()
            except Exception:
                pass
            os._exit(rc)


def _warm_children() -> None:
    sys.path.insert(0, str(REPO / "service" / "tests"))
    sys.path.insert(0, str(REPO / "service"))
    try:
        importlib.import_module("_schema_key").schema_key(REPO / "service")
        importlib.import_module("db.models")
        importlib.import_module("sqlalchemy.orm").configure_mappers()
    except Exception:
        pass
    finally:
        del sys.path[:2]
    gc.collect()
    gc.freeze()
    gc.set_threshold(20_000, 20, 20)


def _zygote_main(sock_fd: int) -> int:
    sock = socket.socket(fileno=sock_fd)
    for mod_name in _PREFORK_IMPORTS:
        try:
            importlib.import_module(mod_name)
        except Exception:
            pass
    _warm_children()
    if threading.active_count() != 1:
        sock.close()
        return 2
    w_r, w_w = os.pipe()
    os.set_blocking(w_r, False)
    os.set_blocking(w_w, False)
    signal.signal(signal.SIGCHLD, lambda *_: None)
    signal.set_wakeup_fd(w_w, warn_on_full_buffer=False)
    children: dict[int, int] = {}
    sock.sendall(b"R")

    def _reap() -> None:
        while True:
            try:
                pid, status = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                break
            if pid == 0:
                break
            exit_fd = children.pop(pid, None)
            if exit_fd is not None:
                rc = os.waitstatus_to_exitcode(status)
                try:
                    os.write(exit_fd, struct.pack("!i", rc))
                except OSError:
                    pass
                try:
                    os.close(exit_fd)
                except OSError:
                    pass

    try:
        while True:
            try:
                readable, _, _ = select.select([sock, w_r], [], [])
            except InterruptedError:
                _reap()
                continue
            if w_r in readable:
                try:
                    while os.read(w_r, 4096):
                        pass
                except BlockingIOError:
                    pass
                _reap()
            if sock in readable:
                head, fds, _flags, _addr = socket.recv_fds(sock, 4, 2)
                if not head:
                    break
                head += _recv_exact(sock, 4 - len(head))
                out_fd, exit_fd = fds
                req = json.loads(_recv_exact(sock, struct.unpack("!I", head)[0]).decode("utf-8"))
                pid = os.fork()
                if pid == 0:
                    signal.set_wakeup_fd(-1)
                    signal.signal(signal.SIGCHLD, signal.SIG_DFL)
                    sock.close()
                    os.close(w_r)
                    os.close(w_w)
                    os.close(exit_fd)
                    for other_fd in children.values():
                        os.close(other_fd)
                    _zygote_run_child(req["path"], req["env"], out_fd)
                os.close(out_fd)
                children[pid] = exit_fd
                sock.sendall(struct.pack("!q", pid))
    finally:
        for pid, exit_fd in list(children.items()):
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass
            try:
                os.close(exit_fd)
            except OSError:
                pass
        sock.close()
        os.close(w_r)
        os.close(w_w)
    return 0


class _Zygote:
    def __init__(self, py: str) -> None:
        self._lock = threading.Lock()
        p_sock, c_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock = p_sock
        self._proc = subprocess.Popen(
            [py, str(Path(__file__).resolve()), "--_zygote", str(c_sock.fileno())],
            pass_fds=(c_sock.fileno(),),
        )
        c_sock.close()
        ready = _recv_exact(self._sock, 1)
        if ready != b"R":
            self.close()
            raise RuntimeError("prefork zygote failed to start")

    def spawn(self, path: Path, env: dict[str, str]) -> tuple[int, int, int]:
        out_r, out_w = os.pipe()
        exit_r, exit_w = os.pipe()
        payload = json.dumps({"path": str(path), "env": env}).encode("utf-8")
        try:
            with self._lock:
                socket.send_fds(self._sock, [struct.pack("!I", len(payload))], [out_w, exit_w])
                self._sock.sendall(payload)
                raw = _recv_exact(self._sock, 8)
            if len(raw) != 8:
                raise RuntimeError("prefork zygote closed unexpectedly")
            pid = struct.unpack("!q", raw)[0]
        except Exception:
            os.close(out_r)
            os.close(exit_r)
            raise
        finally:
            os.close(out_w)
            os.close(exit_w)
        return pid, out_r, exit_r

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass
        try:
            self._proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait()


def _run_prefork(zygote: _Zygote, path: Path, timeout: float) -> tuple[int, float, bytes, bool]:
    env = {**os.environ, "PYTHONFAULTHANDLER": "1", "PYTHONUNBUFFERED": "1"}
    t0 = time.monotonic()
    pid, out_r, exit_r = zygote.spawn(path, env)
    _LIVE_PIDS.add(pid)
    out: list[bytes] = []

    def _drain() -> None:
        try:
            while True:
                chunk = os.read(out_r, 65536)
                if not chunk:
                    break
                out.append(chunk)
        finally:
            os.close(out_r)

    reader = threading.Thread(target=_drain, daemon=True)
    reader.start()
    timed_out = False
    rc = 1
    try:
        ready, _, _ = select.select([exit_r], [], [], timeout)
        if ready:
            raw = _read_exact(exit_r, 4)
            rc = struct.unpack("!i", raw)[0] if len(raw) == 4 else 1
        else:
            timed_out = True
            try:
                os.kill(pid, signal.SIGABRT)
            except ProcessLookupError:
                pass
            ready, _, _ = select.select([exit_r], [], [], 10.0)
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            if not ready:
                ready, _, _ = select.select([exit_r], [], [], 5.0)
            raw = _read_exact(exit_r, 4) if ready else b""
            rc = struct.unpack("!i", raw)[0] if len(raw) == 4 else -signal.SIGKILL
    finally:
        os.close(exit_r)
        reader.join(timeout=10)
        _LIVE_PIDS.discard(pid)
    return rc, time.monotonic() - t0, b"".join(out), timed_out


def _run(py: str, path: Path, timeout: float, pytest: bool = False) -> tuple[int, float, bytes, bool]:
    env = {**os.environ, "PYTHONFAULTHANDLER": "1", "PYTHONUNBUFFERED": "1"}
    if env.get("CELL_PROBE"):
        env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(CELL_PROBE_DIR), env.get("PYTHONPATH"))))
    t0 = time.monotonic()
    cmd = [py, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(path)] if pytest else [py, str(path)]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         env=env, start_new_session=True)
    _LIVE.add(p)
    out: list[bytes] = []
    reader = threading.Thread(target=lambda: out.append(p.stdout.read()), daemon=True)
    reader.start()
    timed_out = False
    try:
        p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        p.send_signal(signal.SIGABRT)
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()
    reader.join(timeout=10)
    _LIVE.discard(p)
    return p.returncode, time.monotonic() - t0, b"".join(out), timed_out


def discover_scripts(directory: Path) -> list[Path]:
    return sorted(directory.glob("test_*.py"))


def times_path(tests_dir: Path, pytest: bool) -> Path:
    d = tests_dir.resolve()
    rel = d.relative_to(REPO) if d.is_relative_to(REPO) else d
    key = "__".join(p for p in rel.parts if p != "/") + ("-pytest" if pytest else "")
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "oi-test-times" / f"{key}.tsv"


def load_times(path: Path) -> dict[str, float]:
    times: dict[str, float] = {}
    try:
        for line in path.read_text().splitlines():
            secs, name = line.split("\t")
            times[name] = float(secs)
    except (OSError, ValueError):
        return {}
    return times


def save_times(path: Path, new: dict[str, float]) -> None:
    merged = {**load_times(path), **new}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text("".join(f"{merged[n]:.1f}\t{n}\n" for n in sorted(merged)))
        tmp.replace(path)
    except OSError:
        pass


def longest_first(scripts: list[Path], times: dict[str, float]) -> list[Path]:
    return sorted(scripts, key=lambda s: -times.get(s.name, float("inf")))


def skip_disk_sync() -> bool:
    if sys.platform != "linux" or os.environ.get("RUN_TESTS_FSYNC"):
        return False
    try:
        ctypes.CDLL("libeatmydata.so")
    except OSError:
        return False
    os.environ["LD_PRELOAD"] = " ".join(filter(None, ("libeatmydata.so", os.environ.get("LD_PRELOAD"))))
    return True


def _needs_fresh_python(path: Path) -> bool:
    try:
        head = path.read_bytes()[:2048]
    except OSError:
        return False
    return b"import _clock" in head or b"from _clock" in head


def resolve_targets(targets: list[str]) -> tuple[list[Path], Path, bool, str]:
    if not targets:
        raise ValueError("tests_dir or file list is required")
    first = Path(targets[0])
    if len(targets) == 1 and first.is_dir():
        return discover_scripts(first), first, True, ""
    if len(targets) == 2 and first.is_dir():
        second = Path(targets[1])
        if "/" not in targets[1] and not (second.is_file() and second.suffix == ".py"):
            pat = targets[1]
            match_pat = pat if any(c in pat for c in "*?[") else f"*{pat}*"
            scripts = [p for p in discover_scripts(first) if fnmatch.fnmatch(p.name, match_pat)]
            return scripts, first, False, pat
    scripts: list[Path] = []
    seen: set[Path] = set()
    dirs: list[Path] = []
    for raw in targets:
        p = Path(raw)
        if p.is_file():
            rp = p.resolve()
            if rp not in seen:
                seen.add(rp)
                scripts.append(p)
                dirs.append(p.parent)
        elif p.is_dir():
            found = discover_scripts(p)
            if not found:
                raise ValueError(f"no {p}/test_*.py found")
            for s in found:
                rs = s.resolve()
                if rs not in seen:
                    seen.add(rs)
                    scripts.append(s)
            dirs.append(p)
        else:
            raise FileNotFoundError(raw)
    common = dirs[0] if dirs else Path(".")
    return scripts, common, False, ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("targets", nargs="*", help="tests dir [pattern], or one or more test files/dirs")
    ap.add_argument("-j", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--timeout", type=float, default=600.0)
    ap.add_argument("--slowest", type=int, default=10)
    ap.add_argument("--times", type=Path, help="write `seconds<TAB>status<TAB>name` per script")
    ap.add_argument("--pytest", action="store_true", help="run each file under pytest")
    ap.add_argument("--_zygote", type=int, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a._zygote is not None:
        return _zygote_main(a._zygote)
    if not a.targets:
        ap.error("tests_dir or test files required")

    try:
        scripts, cache_dir, is_full_dir, pat = resolve_targets(a.targets)
    except FileNotFoundError as exc:
        print(f"✗ path not found: {exc}")
        return 1
    except ValueError as exc:
        print(f"✗ {exc}")
        return 1
    if not scripts:
        hint = f" (pass {pat}/ to run that directory)" if Path(pat).is_dir() else ""
        print(f"✗ no {cache_dir}/test_*.py matches {pat!r}{hint}")
        return 1
    py = sys.executable
    if os.environ.get("CELL_PROBE"):
        out = os.environ.get("CELL_PROBE_OUT")
        if not out:
            print("✗ CELL_PROBE set without CELL_PROBE_OUT")
            return 1
        Path(out).mkdir(parents=True, exist_ok=True)
        (Path(out) / "_rc.tsv").unlink(missing_ok=True)
        (Path(out) / RUN_FILE).write_text(json.dumps({"mode": os.environ["CELL_PROBE"].strip(), "run_id": uuid.uuid4().hex}))
        for stale in Path(out).glob("*.jsonl"):
            stale.unlink()
        (Path(out) / "_scripts.txt").write_text("".join(s.stem + "\n" for s in scripts))
    cache = times_path(cache_dir, a.pytest)
    times = load_times(cache)
    par = longest_first([s for s in scripts if s.name not in SERIAL], times)
    ser = [s for s in scripts if s.name in SERIAL]
    use_prefork = (
        sys.platform == "linux"
        and not a.pytest
        and not os.environ.get("CELL_PROBE")
        and not os.environ.get("RUN_TESTS_NO_PREFORK")
        and (len(par) >= _PREFORK_MIN_SCRIPTS or os.environ.get("RUN_TESTS_PREFORK") == "1")
    )
    no_sync = skip_disk_sync()
    zygote: _Zygote | None = None
    if use_prefork:
        try:
            zygote = _Zygote(py)
        except Exception:
            zygote = None
    mode = (", prefork" if zygote is not None else "") + (", no fsync" if no_sync else "")
    print(f"{len(scripts)} scripts: {len(par)} at -j {a.j}, {len(ser)} serial{mode}, timeout {a.timeout:.0f} s, "
          f"{'longest first' if times else 'no timing cache'} ({cache})")

    results: dict[Path, tuple[int, float, bytes, bool]] = {}
    finished: queue.Queue[Path] = queue.Queue()

    def job(s: Path) -> None:
        if zygote is not None and not _needs_fresh_python(s):
            results[s] = _run_prefork(zygote, s, a.timeout)
        else:
            results[s] = _run(py, s, a.timeout, a.pytest)
        finished.put(s)

    t0, w0 = time.monotonic(), time.time()
    order = sorted(par) + ser

    def printer() -> None:
        for _ in order:
            s = finished.get()
            rc, dt, out, to = results[s]
            sys.stdout.write(f"▶ {s.name}\n")
            sys.stdout.flush()
            sys.stdout.buffer.write(out)
            if to:
                sys.stdout.write(f"  ✗ TIMEOUT after {a.timeout:.0f} s\n")
            elif rc != 0:
                sys.stdout.write("  ✗ FAILED\n")
            sys.stdout.flush()

    pt = threading.Thread(target=printer, daemon=True)
    pt.start()
    ex = ThreadPoolExecutor(max_workers=a.j)
    try:
        list(ex.map(job, par))
        ex.shutdown()
        for s in ser:
            job(s)
    except KeyboardInterrupt:
        ex.shutdown(wait=False, cancel_futures=True)
        for p in list(_LIVE):
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        for pid in list(_LIVE_PIDS):
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if zygote is not None:
            zygote.close()
        sys.stdout.write("\n✗ interrupted\n")
        sys.stdout.flush()
        os._exit(130)
    finally:
        if zygote is not None:
            zygote.close()
    pt.join()
    if is_full_dir:
        recorded = {s.name: results[s][1] for s in order if results[s][0] == 0 or results[s][3]}
        if recorded:
            save_times(cache, recorded)
    wall = time.monotonic() - t0
    slept = (time.time() - w0) - wall

    failed = [s.name for s in order if results[s][0] != 0 and not results[s][3]]
    timed = [s.name for s in order if results[s][3]]
    slow = sorted(order, key=lambda s: -results[s][1])[: a.slowest]
    print(f"──── {a.slowest} slowest ────")
    for s in slow:
        print(f"  {results[s][1]:7.1f} s  {s.name}")
    if os.environ.get("CELL_PROBE"):
        (Path(os.environ["CELL_PROBE_OUT"]) / "_rc.tsv").write_text("".join(
            f"{'TIMEOUT' if results[s][3] else results[s][0]}\t{s.stem}\n" for s in order))
    if a.times:
        a.times.write_text("".join(
            f"{results[s][1]:.1f}\t{'TIMEOUT' if results[s][3] else 'PASS' if results[s][0] == 0 else 'FAIL'}\t{s.name}\n"
            for s in order))
    print(f"{'pytest' if a.pytest else 'backend'}: {len(order) - len(failed) - len(timed)} files passed, {len(failed)} failed, "
          f"{len(timed)} timed out, wall {wall:.0f} s awake"
          + (f" (+{slept:.0f} s machine asleep)" if slept > 30 else ""))
    for n in failed:
        print(f"  ✗ FAILED   {n}")
    for n in timed:
        print(f"  ✗ TIMEOUT  {n}")
    return 0 if not failed and not timed else 1


if __name__ == "__main__":
    sys.exit(main())
