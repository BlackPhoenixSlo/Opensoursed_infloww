from __future__ import annotations

import asyncio
import contextlib
import fcntl
import functools
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
import uuid
import weakref
from collections.abc import Iterable
from enum import Enum
from typing import Any, Awaitable, Callable, NamedTuple, TypeVar

from fastapi import HTTPException

import send_tripwire

log = logging.getLogger("send-ops")

DDL = """CREATE TABLE IF NOT EXISTS send_ops (
  account TEXT NOT NULL, op_id TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL, digest TEXT NOT NULL,
  epoch INTEGER, data_gen INTEGER,
  state TEXT NOT NULL CHECK (state IN ('claimed','sent','refused','uncertain','resolved_sent','resolved_not_sent')),
  upstream_id TEXT, result TEXT, attempts INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, resolved_by TEXT, resolved_at TEXT, mass_run_id INTEGER,
  job_id INTEGER, automation_run_id INTEGER, boot_id TEXT, claimed_at TEXT,
  PRIMARY KEY (account, op_id))"""
PROOF_DDL = """CREATE TABLE IF NOT EXISTS mass_send_proofs (
  account TEXT NOT NULL, op_id TEXT NOT NULL, recipients TEXT, PRIMARY KEY (account, op_id))"""
_PRIVACY_MASS_DDL = """CREATE TABLE IF NOT EXISTS privacy_mass_daily (
  account TEXT PRIMARY KEY, utc_day TEXT NOT NULL, attempts INTEGER NOT NULL)"""
_PRIVACY_MASS_MAX = 5
_PRIVACY_MASS_DAY = "date('now')"
_NOW = "strftime('%Y-%m-%d %H:%M:%f','now')"
_ADVANCE = f"max({_NOW}, strftime('%Y-%m-%d %H:%M:%f', updated_at, '+0.001 seconds'))"
T = TypeVar("T")
CAPABILITY = {"composer": "send_message", "welcome_closing_ppv": "send_message", "native_schedule": "schedule_message",
              "publish_now": "publish_schedule", "manual_mass_send": "send_mass_message",
              "manual_mass_schedule": "schedule_mass_message", "vault_send": "send_message",
              "vault_carrier": "create_post", "feed_post": "create_post", "story": "create_story",
              **dict.fromkeys(("mass_premade", "mass_job"), "send_mass_message"),
              **dict.fromkeys(("scheduled_send", "priority_mass", "lifecycle", "lifecycle_initial",
                               "funnel", "full_ai_live", "full_ai_ppv", "send_welcome",
                               "autoreply", "nudge", "purchase_followup", "followup", "welcome_chatter"),
                              "send_message")}
MANUAL = frozenset({"composer", "manual_mass_send", "manual_mass_schedule", "native_schedule", "publish_now",
                    "vault_send", "vault_carrier", "restrict_ack"})
HUMAN_SENT = frozenset({"scheduled_send", "priority_mass", "mass_job"})
FEED = frozenset({"feed_post", "story"})
NOT_REPLY_CONTROLLED = MANUAL | HUMAN_SENT | FEED
REPLY_CONTROLLED = frozenset(CAPABILITY) - NOT_REPLY_CONTROLLED
QUEUE = frozenset({"manual_mass_send", "manual_mass_schedule", "native_schedule", "mass_job", "mass_premade",
                   "vault_carrier"}) | FEED
_HELD = "state IN ('uncertain','claimed')"
_KEY_UNDER_24H_RETENTION = "-23 hours"
_UNCONFIRMED = f"({_HELD} AND (state='uncertain' OR updated_at <= datetime('now','-1 hour')))"
_HELD_IDX = f"CREATE INDEX IF NOT EXISTS send_ops_held ON send_ops (account, target) WHERE {_HELD}"
_UPSTREAM_IDX = "CREATE INDEX IF NOT EXISTS send_ops_upstream ON send_ops (account, upstream_id)"
SENT_STATES = ("sent", "resolved_sent")
MANUAL_MASS = frozenset({"manual_mass_send", "manual_mass_schedule"})

_path: str | None = None
BOOT_ID = uuid.uuid4().hex
_boot_locks: dict[str, int] = {}
_db_failed = False
_claims_lock = threading.Lock()
_claiming = 0
_open_claims: weakref.WeakSet[Claim] = weakref.WeakSet()


def mark_db_failed() -> None:
    global _db_failed
    _db_failed = True


def claims_open() -> int:
    return _claiming + len(_open_claims)


@contextlib.contextmanager
def _counted_claim():
    global _claiming
    with _claims_lock:
        _claiming += 1
    try:
        yield
    finally:
        with _claims_lock:
            _claiming -= 1


class Sent(NamedTuple):
    result: Any
    replay: bool


class Reconciled(Enum):
    SEND = "reconciled"


RECONCILED = Reconciled.SEND


def is_reconciled(result: Any) -> bool:
    return result is RECONCILED


def manual_json(result: Any, *, explicit_reconciliation: bool = False) -> Any:
    if is_reconciled(result):
        return {"status": RECONCILED.value} if explicit_reconciliation else None
    return result


class SendRefused(send_tripwire.UnclaimedSend):
    def __init__(self, status: int, error: str, **extra):
        HTTPException.__init__(self, status_code=status, detail={"error": error, **extra})


def op_id(platform: str, account: str, kind: str, target: str, anchor: str, part: int = 0) -> str:
    return hashlib.sha256("|".join(("v1", platform, str(account), kind, str(target), anchor, str(part)))
                          .encode()).hexdigest()


def digest(body: Any) -> str:
    if isinstance(body, bytes):
        return hashlib.sha256(body).hexdigest()
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _connect(*, timeout: float = 30, durable: bool = True) -> sqlite3.Connection:
    if _path is None:
        raise sqlite3.OperationalError("send_ops store not installed")
    db = sqlite3.connect(_path, timeout=timeout, isolation_level=None, check_same_thread=False)
    db.execute("PRAGMA synchronous=FULL" if durable else "PRAGMA synchronous=NORMAL")
    return db


_POOL_MAX = 4
_pool_lock = threading.Lock()
_pool_path: str | None = None
_pool: dict[bool, list[sqlite3.Connection]] = {True: [], False: []}


def _clear_pool() -> None:
    global _pool_path
    with _pool_lock:
        stale, _pool_path = _pool[True] + _pool[False], _path
        _pool[True].clear()
        _pool[False].clear()
    for db in stale:
        with contextlib.suppress(sqlite3.Error):
            db.close()


def _retry_busy(fn: Callable[[], T], *, timeout_s: float = 30.0) -> T:
    deadline, attempt = time.monotonic() + timeout_s, 0
    while True:
        try:
            return fn()
        except sqlite3.OperationalError as e:
            if ("locked" not in str(e).lower() and "busy" not in str(e).lower()) or time.monotonic() >= deadline:
                raise
            attempt += 1
            time.sleep(min(0.002 * attempt, 0.01))


@contextlib.contextmanager
def _ledger(*, durable: bool):
    path = _path
    if _pool_path != path:
        _clear_pool()
    with _pool_lock:
        db = _pool[durable].pop() if _pool_path == path and _pool[durable] else None
    if db is None:
        db = _connect(timeout=0, durable=durable)
    ok = False
    try:
        yield db
        ok = True
    finally:
        if db.in_transaction:
            with contextlib.suppress(sqlite3.Error):
                db.execute("ROLLBACK")
        if ok and not db.in_transaction and _path == path:
            with _pool_lock:
                if _pool_path == path and len(_pool[durable]) < _POOL_MAX:
                    _pool[durable].append(db)
                    db = None
        if db is not None:
            with contextlib.suppress(sqlite3.Error):
                db.close()


def _boot_dir() -> str:
    db = os.path.abspath(_path or "")
    return os.path.join(os.path.dirname(db), "relay-boot", os.path.basename(db))


def _hold_boot_lock() -> None:
    d = _boot_dir()
    if d in _boot_locks:
        return
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, f"{BOOT_ID}.tmp")
    fd = os.open(tmp, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        os.rename(tmp, os.path.join(d, f"{BOOT_ID}.lock"))
    except BaseException:
        os.close(fd)
        raise
    _boot_locks[d] = fd


def _take_dead(d: str, boot: str) -> int | None:
    try:
        fd = os.open(os.path.join(d, f"{boot}.lock"), os.O_RDONLY)
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def has_other_boot_locks() -> bool:
    if _path is None:
        return False
    try:
        return any(n.endswith(".lock") and n[:-5] != BOOT_ID for n in os.listdir(_boot_dir()))
    except OSError:
        return False


def siblings_alive() -> bool:
    if _path is None:
        return False
    d = _boot_dir()
    try:
        names = [n for n in os.listdir(d) if n.endswith(".lock") and n[:-5] != BOOT_ID]
    except OSError:
        log.warning("boot locks in %s unreadable; treating a sibling relay as alive", d, exc_info=True)
        return True
    for name in names:
        try:
            fd = os.open(os.path.join(d, name), os.O_RDONLY)
        except FileNotFoundError:
            continue
        except OSError:
            log.warning("boot lock %s unreadable; treating its relay as alive", name, exc_info=True)
            return True
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            return True
        finally:
            os.close(fd)
    return False


def install(sync_url: str) -> None:
    global _path
    _path = sync_url.split("sqlite:///", 1)[1]
    _clear_pool()
    try:
        with contextlib.closing(_connect()) as db:
            db.execute(DDL)
            have = {c[1] for c in db.execute("PRAGMA table_info(send_ops)")}
            for col, typ in (("mass_run_id", "INTEGER"), ("job_id", "INTEGER"), ("automation_run_id", "INTEGER"),
                             ("boot_id", "TEXT"), ("claimed_at", "TEXT")):
                if col not in have:
                    db.execute(f"ALTER TABLE send_ops ADD COLUMN {col} {typ}")
            db.execute(PROOF_DDL)
            db.execute(_PRIVACY_MASS_DDL)
            db.execute(_HELD_IDX)
            db.execute(_UPSTREAM_IDX)
            db.execute("DROP INDEX IF EXISTS send_ops_uncertain")
        _hold_boot_lock()
    except BaseException:
        _path = None
        raise


def recover_orphans() -> int:
    d = _boot_dir()
    try:
        names = {n[:-5] for n in os.listdir(d) if n.endswith(".lock")}
    except OSError:
        names = set()
    taken: dict[str, int] = {}
    try:
        for boot in sorted(names - {BOOT_ID}):
            if boot.isalnum() and (fd := _take_dead(d, boot)) is not None:
                taken[boot] = fd
        dead = sorted(taken)
        with contextlib.closing(_connect()) as db:
            n = db.execute(f"UPDATE send_ops SET state='uncertain', updated_at={_ADVANCE} WHERE state='claimed'"
                           f" AND (boot_id IS NULL OR boot_id IN ({','.join('?' * len(dead))}))", dead).rowcount
        for boot in taken:
            with contextlib.suppress(OSError):
                os.unlink(os.path.join(d, f"{boot}.lock"))
    finally:
        for fd in taken.values():
            os.close(fd)
    return n


def recover_foreign() -> int:
    if _path is None:
        return 0
    with contextlib.closing(_connect()) as db:
        return db.execute(
            f"UPDATE send_ops SET state='uncertain', updated_at={_ADVANCE} WHERE state='claimed'"
            " AND (boot_id IS NULL OR boot_id != ?)",
            (BOOT_ID,),
        ).rowcount


def _owner_epoch(platform: str, account: str) -> int:
    import cell_mode
    epoch = os.environ.get("OI_EPOCH", "")
    if not cell_mode.owned(platform, account) or not epoch.isdigit() or int(epoch) < 1:
        raise SendRefused(409, "not_owner", account=f"{platform}:{account}")
    return int(epoch)


def check_privacy_mass_quota(account: str) -> None:
    try:
        with contextlib.closing(_connect()) as db:
            spent = db.execute(
                f"SELECT 1 FROM privacy_mass_daily WHERE account=? AND utc_day >= {_PRIVACY_MASS_DAY}"
                f" AND (utc_day > {_PRIVACY_MASS_DAY} OR attempts >= ?)",
                (str(account), _PRIVACY_MASS_MAX),
            ).fetchone()
    except sqlite3.Error as e:
        raise SendRefused(503, "claim_failed") from e
    if spent:
        raise _privacy_mass_quota_refusal()


def _privacy_mass_quota_refusal() -> SendRefused:
    return SendRefused(429, "privacy_mass_daily_limit", limit=_PRIVACY_MASS_MAX)


def reserve_privacy_mass(account: str) -> None:
    try:
        with contextlib.closing(_connect()) as db:
            reserved = db.execute(
                f"INSERT INTO privacy_mass_daily (account, utc_day, attempts) VALUES (?,{_PRIVACY_MASS_DAY},1)"
                " ON CONFLICT(account) DO UPDATE SET utc_day=excluded.utc_day,"
                " attempts=CASE WHEN privacy_mass_daily.utc_day < excluded.utc_day THEN 1 ELSE attempts+1 END"
                " WHERE privacy_mass_daily.utc_day < excluded.utc_day"
                " OR (privacy_mass_daily.utc_day = excluded.utc_day AND attempts < ?)",
                (str(account), _PRIVACY_MASS_MAX),
            ).rowcount
    except sqlite3.Error as e:
        raise SendRefused(503, "claim_failed") from e
    if not reserved:
        raise _privacy_mass_quota_refusal()


def _capable(account: str, kind: str, target: str) -> None:
    import side_effect_gate as gate
    from platforms import lacks_reason, refusal_for_account
    method = CAPABILITY[kind]
    if (why := refusal_for_account(account, method)) is not None and (
            not gate.live_check_gated(account, method)
            or gate.live_check_ungranted(account, method, gate.fan_target(method, target))):
        refused = SendRefused(501, "capability", reason=why)
        refused.detail = gate.refusal_detail(lacks_reason(account, method), account, refused.detail)
        raise refused


def paused() -> bool:
    path = os.environ.get("OI_CELL_SEND_PERMIT")
    if not cells() or not path:
        return False
    box = os.environ.get("OI_CELL_INSTANCE", "").partition(":")[0]
    try:
        with open(path, "rb") as fh:
            doc = json.loads(fh.read())
        until, named = doc["until"], doc["box"]
    except (OSError, ValueError, TypeError, KeyError):
        invalid = True
    else:
        invalid = (not box or named != box or not isinstance(until, (int, float)) or isinstance(until, bool)
                   or until <= time.time())
    return invalid and not _file_store()


def _file_store() -> bool:
    from cell_mode import read_placement
    try:
        doc = read_placement()
    except (KeyError, OSError, ValueError):
        return False
    return isinstance(doc, dict) and doc.get("store") == "file"


def check_permit() -> None:
    if paused():
        raise SendRefused(503, "writes_paused")


_terminating = False


def stop_admitting() -> None:
    global _terminating
    _terminating = True


def terminating() -> bool:
    return _terminating


def check_admission() -> None:
    if _terminating:
        raise SendRefused(503, "writes_paused")
    check_permit()


def _causes(e: BaseException | None, *, include_context: bool = False):
    seen = set()
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        yield e
        e = e.__cause__ or (e.__context__ if include_context else None)


_RUN_REFUSALS = frozenset({"writes_paused", "draining", "cell_held", "not_owner", "claim_failed", "capability"})
_FAN_REFUSALS = frozenset({"fan_held", "op_conflict", "op_pending", "op_uncertain", "peek_failed", "reply_control"})


def is_uncertain(e: BaseException) -> bool:
    detail = getattr(e, "detail", None)
    return isinstance(detail, dict) and detail.get("op_state") == "uncertain"


def refusal_reason(e: BaseException | None) -> str | None:
    for cause in _causes(e, include_context=True):
        if isinstance(cause, send_tripwire.CellHeld):
            return "cell_held"
        if is_uncertain(cause):
            return None
        if isinstance(cause, SendRefused):
            reason = cause.detail["error"]
            if reason in _RUN_REFUSALS or reason in _FAN_REFUSALS:
                return reason
    return None


def outcome(e: BaseException) -> tuple[str | None, bool]:
    refusal = refusal_reason(e)
    uncertain = refusal in {"op_uncertain", "op_pending", "op_conflict"} or any(
        is_uncertain(cause) for cause in _causes(e, include_context=True)
    )
    return refusal, uncertain


def skip_fan(e: Exception, *, reason: str | None = None) -> str | None:
    if reason is None:
        reason = refusal_reason(e)
    if reason in _RUN_REFUSALS:
        raise e
    return reason if reason in _FAN_REFUSALS else None


def _replayed_send(state: str, result: str | None) -> Sent:
    if state == "resolved_sent":
        return Sent(RECONCILED, True)
    return Sent(json.loads(result) if result else None, True)


def _db_timed(fn):
    @functools.wraps(fn)
    def timed(*args, **kwargs):
        from of_client import timing_add
        t0 = time.monotonic()
        try:
            return fn(*args, **kwargs)
        finally:
            timing_add("db_s", time.monotonic() - t0)
    return timed


@_db_timed
def _claim(platform: str, account: str, op: str, kind: str, target: str, dig: str,
           epoch: int | None, *, manual: bool | None = None, meta: Any = None) -> Sent | None:
    import cell_hold
    import cell_mode
    import platforms
    from of_write import in_run

    is_manual = (kind in MANUAL) if manual is None else manual
    pending_json = None if meta is None else json.dumps(meta, default=str)
    try:
        with _ledger(durable=True) as db:
            _retry_busy(lambda: db.execute("BEGIN IMMEDIATE"))
            if hold := cell_hold.blocking(cell_hold.holds(db), platform, account, not is_manual or in_run()):
                raise send_tripwire.CellHeld(hold)
            row = db.execute("SELECT state, digest, result, created_at <= strftime('%Y-%m-%d %H:%M:%f', 'now', ?)"
                             " FROM send_ops WHERE account=? AND op_id=?", (_KEY_UNDER_24H_RETENTION, account, op)).fetchone()
            again = row is not None and row[0] in ("refused", "resolved_not_sent")
            if again and platforms.get(platform).binds_op_body and (
                    reason := "op_conflict" if row[1] != dig else
                    "op_key_expired" if row[0] == "resolved_not_sent" and row[3] else None):
                db.execute("ROLLBACK")
                raise SendRefused(409, reason, op_id=op)
            if (row is None or again) and not is_manual:
                import restore_reconcile
                restore_reconcile.refuse_queue(platform, kind, db)
            fan_hold = not is_manual or kind in MANUAL_MASS and platforms.get(platform).manual_mass_fan_hold
            if (row is None or again) and fan_hold and db.execute(
                    f"SELECT 1 FROM send_ops WHERE account=? AND target=? AND {_HELD} LIMIT 1",
                    (account, target)).fetchone():
                db.execute("ROLLBACK")
                raise SendRefused(409, "fan_held", target=target)
            if row is None:
                db.execute(f"INSERT INTO send_ops (account, op_id, kind, target, digest, epoch, data_gen, state,"
                           f" result, attempts, created_at, updated_at, boot_id)"
                           f" VALUES (?,?,?,?,?,?,?,'claimed',?,0,{_NOW},{_NOW},?)",
                           (account, op, kind, target, dig, epoch, cell_mode.data_gen(), pending_json, BOOT_ID))
            elif again:
                db.execute(f"UPDATE send_ops SET state='claimed', digest=?, epoch=?, result=?, boot_id=?,"
                           f" resolved_by=NULL, resolved_at=NULL, claimed_at={_NOW}, updated_at={_ADVANCE}"
                           " WHERE account=? AND op_id=?", (dig, epoch, pending_json, BOOT_ID, account, op))
                if row[0] == "resolved_not_sent" and platforms.get(platform).unsends_mass_by_record \
                        and CAPABILITY.get(kind) == "send_mass_message":
                    db.execute("INSERT OR IGNORE INTO mass_send_proofs (account, op_id, recipients) VALUES (?,?,NULL)",
                               (account, op))
            db.execute("COMMIT")
    except sqlite3.Error as e:
        raise SendRefused(503, "claim_failed", op_id=op) from e
    if row is None or again:
        return None
    state, have, result, _ = row
    if have != dig:
        raise SendRefused(409, "op_conflict", op_id=op)
    if state in ("sent", "resolved_sent"):
        return _replayed_send(state, result)
    raise SendRefused(409, "op_pending" if state == "claimed" else "op_uncertain", op_id=op, state=state)


def completed(account: str, op: str, dig: str) -> Sent | None:
    try:
        with _ledger(durable=False) as db:
            row = _retry_busy(lambda: db.execute(
                "SELECT state, result FROM send_ops WHERE account=? AND op_id=? AND digest=?"
                " AND state IN ('sent', 'resolved_sent')", (str(account), op, dig)).fetchone())
    except sqlite3.Error as e:
        raise SendRefused(503, "claim_failed", op_id=op) from e
    if row is None:
        return None
    return _replayed_send(*row)


def pin_mass_proof(account: str, op: str, recipients: frozenset[str] | None) -> frozenset[str] | None:
    proof = None if recipients is None else json.dumps(sorted(recipients))
    with contextlib.closing(_connect()) as db:
        db.execute("INSERT OR IGNORE INTO mass_send_proofs (account, op_id, recipients) VALUES (?,?,?)",
                   (str(account), op, proof))
        (first,) = db.execute("SELECT recipients FROM mass_send_proofs WHERE account=? AND op_id=?",
                              (str(account), op)).fetchone()
    return recipients if proof is not None and first == proof else None


def pin_request_id(account: str, op: str, target: str, request_id: str) -> bool:
    with contextlib.closing(_connect()) as db:
        return db.execute("UPDATE send_ops SET result=json_set(coalesce(result, '{}'), '$.request_id', ?)"
                          " WHERE account=? AND op_id=? AND target=? AND state='claimed'"
                          " AND json_extract(result, '$.request_id') IS NULL",
                          (request_id, str(account), op, str(target))).rowcount == 1


def _digits(x: Any) -> bool:
    return isinstance(x, str) and x.isascii() and x.isdigit()


def _sent_shape(audience_filter: str | None, result: str | None) -> tuple[str, frozenset[str]] | None:
    lists, sent = json.loads(audience_filter or "{}"), json.loads(result or "{}")
    if not isinstance(lists, dict) or not isinstance(sent, dict):
        return None
    lists, recipients = lists.get("user_lists"), sent.get("recipients")
    if not isinstance(lists, list) or len(lists) != 1 or not isinstance(recipients, list):
        return None
    only = str(lists[0]) if type(lists[0]) is int else lists[0]
    if not _digits(only) or not all(map(_digits, recipients)):
        return None
    return only, frozenset(recipients)


def mass_ledger(account: str, queue_ids: Iterable[Any]) -> dict[int, list[tuple[str | None, str, str | None]]]:
    ids = sorted({int(q) for q in queue_ids})
    kinds = sorted(k for k, m in CAPABILITY.items() if m == "send_mass_message")
    out: dict[int, list[tuple[str | None, str, str | None]]] = {q: [] for q in ids}
    if ids:
        with contextlib.closing(_connect()) as db:
            for q, *row in db.execute(
                    "SELECT m.queue_id, m.audience_filter, s.state, s.result FROM mass_runs m JOIN send_ops s"
                    " ON s.account = m.account_id AND s.upstream_id = CAST(m.queue_id AS TEXT)"
                    f" WHERE m.account_id = ? AND m.queue_id IN ({','.join('?' * len(ids))})"
                    f" AND s.kind IN ({','.join('?' * len(kinds))}) ORDER BY s.updated_at DESC, s.op_id",
                    (str(account), *ids, *kinds)):
                out[q].append(tuple(row))
    return out


def sent_proof(rows: list[tuple[str | None, str, str | None]]) -> tuple[str, frozenset[str]] | None:
    try:
        seen = {_sent_shape(a, r) for a, _, r in rows}
    except (TypeError, ValueError):
        return None
    if len(seen) != 1 or None in seen or any(st not in SENT_STATES for _, st, _ in rows):
        return None
    return next(iter(seen))


def sent_mass_audience(account: str, queue_id: Any) -> tuple[str, frozenset[str]] | None:
    try:
        return sent_proof(mass_ledger(account, [queue_id])[int(queue_id)])
    except (sqlite3.Error, TypeError, ValueError):
        return None


class MassRecord(NamedTuple):
    recipients: frozenset[str]
    media: frozenset[int]


def sent_mass_record(account: str, queue_id: Any) -> MassRecord | None:
    try:
        rows = mass_ledger(account, [queue_id])[int(queue_id)]
        proof = sent_proof(rows)
        media = json.loads(rows[0][2]).get("media") if proof is not None else None
    except (sqlite3.Error, TypeError, ValueError, AttributeError):
        return None
    if proof is None:
        return None
    ok = isinstance(media, list) and all(type(m) is int for m in media)
    return MassRecord(proof[1], frozenset(media) if ok else frozenset())


def record_uncertain(db: sqlite3.Connection, platform: str, account: str, kind: str, target: str,
                     data_gen: int, upstream_id: str, result: dict) -> None:
    epoch = os.environ.get("OI_EPOCH", "")
    db.execute(
        "INSERT OR IGNORE INTO send_ops (account, op_id, kind, target, digest, epoch, data_gen, state,"
        f" upstream_id, result, attempts, created_at, updated_at) VALUES (?,?,?,?,?,?,?,'uncertain',?,?,1,{_NOW},{_NOW})",
        (account, op_id(platform, account, kind, target, upstream_id), kind, target,
         digest({"kind": kind, "message_id": upstream_id}), int(epoch) if epoch.isdigit() else None,
         data_gen, upstream_id, json.dumps(result)))


@_db_timed
def _finish(account: str, op: str, state: str, budget: send_tripwire.Budget, result: Any = None) -> None:
    head = result[0] if isinstance(result, (list, tuple)) and result else result
    if isinstance(head, dict) and head.get("id") is None and isinstance(head.get("story"), dict):
        head = head["story"]
    upstream = head.get("id") if isinstance(head, dict) else None
    try:
        res_sql = "COALESCE(?, result)" if state == "uncertain" and result is None else "?"
        with _ledger(durable=False) as db:
            _retry_busy(lambda: db.execute(f"UPDATE send_ops SET state=?, upstream_id=?, result={res_sql}, attempts=attempts+?, updated_at={_ADVANCE}"
                       " WHERE account=? AND op_id=? AND state='claimed'",
                       (state, None if upstream is None else str(upstream),
                        None if result is None else json.dumps(result, default=str), budget.sent, account, op)))
    except sqlite3.Error:
        log.exception("send_ops: op %s stays claimed (boot turns it uncertain); its %s mark failed", op, state)


def _uncertain(e: Exception, op: str) -> HTTPException:
    if isinstance(e, HTTPException):
        detail = e.detail if isinstance(e.detail, dict) else {"upstream_body": e.detail}
        return HTTPException(status_code=e.status_code, headers=e.headers,
                             detail={**detail, "op_state": "uncertain", "op_id": op})
    return HTTPException(status_code=502, detail={"upstream_status": "uncertain", "op_state": "uncertain",
                                                  "op_id": op})


def pre_wire(e: BaseException | None) -> bool:
    import of_pacing
    import proxies
    from audiences import lacks_reason
    from automations._wordfilter import OutboundWordsBlocked
    from platforms import pre_send_refused
    from of_client import OFDeniedError
    from relay_shim import BroadcastPreparationFailed
    known = (OFDeniedError, OutboundWordsBlocked, BroadcastPreparationFailed, of_pacing.SendDispatchExpired,
             send_tripwire.UnclaimedSend, proxies.NoProxyRefused, proxies.EgressRefused)
    return any(isinstance(cause, known) or lacks_reason(cause) or pre_send_refused(cause)
               for cause in _causes(e))


def surely_unsent(e: BaseException) -> bool:
    from of_write import _may_have_sent
    return pre_wire(e) or not _may_have_sent(e)


def legacy_front() -> bool:
    if not os.environ.get("OI_LEGACY_CELL"):
        return False
    from cell_mode import front
    return front()


def ledger_on() -> bool:
    return cells() or legacy_front()


def anchor(request, kind: str, *, ledger: bool = False, manual: bool | None = None) -> str | None:
    front = legacy_front()
    is_manual = (kind in MANUAL) if manual is None else manual
    raw = request.headers.get("x-op-id") if request is not None else None
    value = raw if raw is not None and (ledger or ledger_on() or (bool(_path) and siblings_alive())) else None
    if front and is_manual and not value:
        raise SendRefused(409, "no_anchor")
    return value


def part(headers) -> int:
    raw = headers.get("x-op-part") or "0"
    if not raw.isdigit():
        raise SendRefused(400, "bad_op_part")
    return int(raw)


class Claim:
    __slots__ = ("account", "op", "budget", "wire_state", "result", "__weakref__")

    def __init__(self, account: str, op: str, dig: str | None = None):
        self.account, self.op, self.budget = account, op, send_tripwire.Budget(op, check_permit, dig)
        self.wire_state, self.result = "unsent", None

    def _finish(self, state: str, result: Any = None) -> None:
        try:
            _finish(self.account, self.op, state, self.budget, result)
        finally:
            with _claims_lock:
                _open_claims.discard(self)

    def _failed(self, e: Exception) -> Exception:
        self.wire_state = "failed"
        if self.budget.upstream_refused() if self.budget.sent else pre_wire(e):
            self._finish("refused")
            return e
        self._finish("uncertain")
        return _uncertain(e, self.op)

    @contextlib.contextmanager
    def preparing(self):
        token = send_tripwire.preparation.set(self.budget)
        try:
            yield
        finally:
            send_tripwire.preparation.reset(token)

    @contextlib.contextmanager
    def _on_wire(self):
        token = send_tripwire.claim.set(self.budget)
        try:
            yield
        except Exception as e:
            if (out := self._failed(e)) is e:
                raise
            raise out from e
        except BaseException:
            self.wire_state = "failed"
            self._finish("uncertain")
            raise
        else:
            self.wire_state = "ok"
        finally:
            send_tripwire.claim.reset(token)

    def wire(self, send_fn: Callable[[], Any]) -> Any:
        with self._on_wire():
            self.result = send_fn()
        return self.result

    async def awire(self, send_fn: Callable[[], Awaitable[Any]]) -> Any:
        with self._on_wire():
            self.result = await send_fn()
        return self.result

    def done(self, result: Any) -> None:
        self._finish("sent", result)

    async def bind_run(self, session, run_id: int, *, job_id: int | None, automation_run_id: int | None) -> None:
        from sqlalchemy import text

        updated = await session.execute(text(
            "UPDATE send_ops SET mass_run_id=:run, job_id=:job, automation_run_id=:arun"
            " WHERE account=:account AND op_id=:op AND state='claimed'"
        ), {"run": run_id, "job": job_id, "arun": automation_run_id, "account": self.account, "op": self.op})
        if updated.rowcount != 1:
            raise SendRefused(503, "claim_failed", op_id=self.op)

    def abort(self) -> None:
        if self.wire_state == "ok":
            self.done(self.result)
        elif self.wire_state == "unsent":
            self._finish("refused")


def begin(platform: str, account: str, op: str, kind: str, target: str, dig: str,
          *, ledger: bool = False, manual: bool | None = None, meta: Any = None) -> Claim | Sent:
    account, target = str(account), str(target)
    is_manual = (kind in MANUAL) if manual is None else manual
    epoch = None if not cells() and (ledger or is_manual and legacy_front()) else _owner_epoch(platform, account)
    _capable(account, kind, target)
    if is_manual:
        check_admission()
    else:
        check_permit()
        return _automated_claim(platform, account, op, kind, target, dig, epoch, meta=meta)
    return _claim_or_replay(platform, account, op, kind, target, dig, epoch, manual=True, meta=meta)


def _automated_claim(platform: str, account: str, op: str, kind: str, target: str, dig: str,
                     epoch: int | None, *, meta: Any = None) -> Claim | Sent:
    import automation_executor as ax
    with _counted_claim():
        if ax.draining() and not ax.send_admitted():
            raise SendRefused(503, "draining")
        claim = _claim_or_replay(platform, account, op, kind, target, dig, epoch, manual=False, meta=meta)
        if isinstance(claim, Claim):
            with _claims_lock:
                _open_claims.add(claim)
        return claim


def _claim_or_replay(platform: str, account: str, op: str, kind: str, target: str, dig: str,
                     epoch: int | None, *, manual: bool | None = None, meta: Any = None) -> Claim | Sent:
    if (replay := _claim(platform, account, op, kind, target, dig, epoch, manual=manual, meta=meta)) is not None:
        log.info("send_ops: replay %s op=%s account=%s target=%s", kind, op, account, target)
        return replay
    return Claim(account, op, dig)


def dispatch(platform: str, account: str, op: str, kind: str, target: str, dig: str,
             send_fn: Callable[[], Any], *, ledger: bool = False, manual: bool | None = None,
             meta: Any = None) -> Sent:
    claim = begin(platform, account, op, kind, target, dig, ledger=ledger, manual=manual, meta=meta)
    if isinstance(claim, Sent):
        return claim
    result = claim.wire(send_fn)
    claim.done(result)
    return Sent(result, False)


def held_targets(account: str) -> set[str]:
    with contextlib.closing(_connect()) as db:
        rows = db.execute(f"SELECT DISTINCT target FROM send_ops WHERE account=? AND {_HELD}",
                          (str(account),)).fetchall()
    return {target for target, in rows}


def reconciled(account: str, kind: str, target: str, anchor: str) -> bool:
    _, op, _, _ = _automated_op(account, kind, target, anchor, 0, None)
    with contextlib.closing(_connect()) as db:
        return db.execute(
            "SELECT 1 FROM send_ops WHERE account=? AND op_id=? AND state='resolved_sent'",
            (account, op)).fetchone() is not None


_MASS_KINDS = sorted(MANUAL_MASS | {"mass_job", "mass_premade"})
_MASS_UNCONFIRMED = f"state='uncertain' AND target='mass' AND kind IN ({','.join('?' for _ in _MASS_KINDS)})"


def uncertain(account: str, *, mass_only: bool = False) -> list[dict]:
    if mass_only and _path is None:
        return []
    scope, kinds = (_MASS_UNCONFIRMED, _MASS_KINDS) if mass_only else (_UNCONFIRMED, [])
    with contextlib.closing(_connect()) as db:
        rows = db.execute("SELECT op_id, kind, target, created_at, attempts, updated_at FROM send_ops"
                          f" WHERE account=? AND {scope} ORDER BY created_at",
                          (str(account), *kinds)).fetchall()
    return [{"op_id": op, "kind": kind, "target": target, "created_at": at, "attempts": n, "updated_at": updated}
            for op, kind, target, at, n, updated in rows]


def in_flight() -> dict[str, int]:
    with contextlib.closing(_connect()) as db:
        got = dict(db.execute(f"SELECT state, COUNT(*) FROM send_ops WHERE {_HELD}"
                              " GROUP BY state").fetchall())
    return {"claimed": got.get("claimed", 0), "uncertain": got.get("uncertain", 0)}


def resolve(account: str, op: str, sent: bool, by: str, *, updated_at: str | None = None,
            mass_only: bool = False) -> bool:
    if mass_only and _path is None:
        return False
    scope, kinds = (_MASS_UNCONFIRMED, _MASS_KINDS) if mass_only else (_UNCONFIRMED, [])
    with contextlib.closing(_connect()) as db:
        return _resolve(db, account, op, sent, by, updated_at, scope, kinds)


def _resolve(db: sqlite3.Connection, account: str, op: str, sent: bool, by: str, updated_at: str | None,
             scope: str, kinds: list, upstream_id: str | None = None) -> bool:
    return db.execute(f"UPDATE send_ops SET state=?, upstream_id=coalesce(?, upstream_id), resolved_by=?,"
                      f" resolved_at={_NOW}, updated_at={_ADVANCE}"
                      f" WHERE account=? AND op_id=? AND updated_at=coalesce(?,updated_at) AND {scope}",
                      ("resolved_sent" if sent else "resolved_not_sent", upstream_id, by, str(account), op,
                       updated_at, *kinds)).rowcount == 1


HEAL_TICK_S = 120
_HEAL_FROM, _HEAL_TO, _HEAL_APART = "-5 seconds", "+60 seconds", "65 seconds"
_TS = "strftime('%Y-%m-%d %H:%M:%f', ?, ?)"


def _landed_message(db: sqlite3.Connection, account: str, op: str, target: str, at: str) -> str | None:
    if db.execute("SELECT 1 FROM send_ops WHERE account=? AND target=? AND op_id!=?"
                  f" AND ({_HELD} OR state IN ('sent','resolved_sent') AND upstream_id IS NULL)"
                  f" AND coalesce(claimed_at, created_at) BETWEEN {_TS} AND {_TS} LIMIT 1",
                  (account, target, op, at, f"-{_HEAL_APART}", at, f"+{_HEAL_APART}")).fetchone():
        return None
    hits = db.execute(
        "SELECT CAST(m.message_id AS TEXT) FROM messages m WHERE m.account_id=? AND m.fan_id=? AND m.direction='out'"
        f" AND m.created_at BETWEEN {_TS} AND {_TS}"
        " AND m.automation_kind IS NULL AND m.mass_run_id IS NULL AND m.sent_by_employee_id IS NULL"
        " AND NOT EXISTS (SELECT 1 FROM send_ops s WHERE s.account=m.account_id"
        " AND s.upstream_id=CAST(m.message_id AS TEXT)) LIMIT 2",
        (account, int(target), at, _HEAL_FROM, at, _HEAL_TO)).fetchall()
    return hits[0][0] if len(hits) == 1 else None


def heal_landed() -> int:
    # A synced row can't rebuild the composer digest (whole request body), so window + uniqueness is the evidence.
    import platforms

    if _path is None:
        return 0
    healed = 0
    with contextlib.closing(_connect()) as db:
        ops = db.execute("SELECT account, op_id, target, coalesce(claimed_at, created_at), updated_at FROM send_ops"
                         f" WHERE {_HELD} AND state='uncertain' AND kind='composer' AND upstream_id IS NULL"
                         " AND CASE WHEN json_valid(result) THEN json_extract(result, '$.request_id') END IS NULL").fetchall()
        for account, op, target, at, updated in ops:
            if not (target.isascii() and target.isdigit()) or not platforms.for_account(account).heals_sends_by_time:
                continue
            if _landed_message(db, account, op, target, at) is None:
                continue
            db.execute("BEGIN IMMEDIATE")
            try:
                msg = _landed_message(db, account, op, target, at)
                ok = msg is not None and _resolve(db, account, op, True, "auto:synced-message", updated,
                                                  _UNCONFIRMED, [], msg)
                db.execute("COMMIT")
            except BaseException:
                with contextlib.suppress(sqlite3.Error):
                    db.execute("ROLLBACK")
                raise
            if ok:
                healed += 1
                log.info("send_ops: uncertain composer op %s account=%s fan=%s landed as message %s: resolved sent",
                         op, account, target, msg)
    return healed


async def adispatch(platform: str, account: str, op: str, kind: str, target: str, dig: str,
                    send_fn: Callable[[], Awaitable[Any]], *, ledger: bool = False,
                    manual: bool | None = None) -> Sent:
    pending = asyncio.create_task(asyncio.to_thread(begin, platform, account, op, kind, target, dig,
                                                    ledger=ledger, manual=manual))
    try:
        claim = await asyncio.shield(pending)
    except asyncio.CancelledError:
        def release(task):
            try:
                claimed = task.result()
            except Exception:
                return
            if isinstance(claimed, Claim):
                claimed.abort()
        pending.add_done_callback(release)
        raise
    if isinstance(claim, Sent):
        return claim
    result = await claim.awire(send_fn)
    await asyncio.to_thread(claim.done, result)
    return Sent(result, False)


def op_state(account: str, op: str) -> str | None:
    try:
        with _ledger(durable=False) as db:
            row = _retry_busy(lambda: db.execute(
                "SELECT state FROM send_ops WHERE account=? AND op_id=?", (str(account), op)).fetchone())
    except sqlite3.Error:
        return None
    return row[0] if row else None


def cells() -> bool:
    return bool(os.environ.get("OI_CELL_MAP"))


_BOOTED_AT = time.time()


def _gate_opened_since_boot() -> bool:
    epoch, path = os.environ.get("OI_EPOCH", ""), os.environ.get("OI_CELL_OWNER_MARK", "")
    inst = os.environ.get("OI_CELL_INSTANCE", "")
    if not epoch.isdigit() or int(epoch) < 1 or not path:
        return False
    try:
        with open(path, "rb") as fh:
            opened_at, doc = os.fstat(fh.fileno()).st_mtime, json.loads(fh.read())
    except (OSError, ValueError):
        return False
    return (isinstance(doc, dict) and doc.get("epoch") == int(epoch) and (not inst or doc.get("instance") == inst)
            and opened_at >= _BOOTED_AT)


def readiness(cell: str) -> dict[str, Any]:
    own = os.environ.get("OI_CELL_ID", "")
    gated = cells() and bool(os.environ.get("OI_CELL_OWNER_MARK"))
    ledger = ledger_on()
    broken = ledger and _path is None
    holds_ok = True
    if cells():
        import cell_hold
        holds_ok = cell_hold.boot_ready()
    ready = (cell == own and not _db_failed and not broken and not _terminating and holds_ok
             and (not gated or _gate_opened_since_boot()) and not paused())
    return {"cell": own, "ready": ready, "ledger": "failed" if broken else "on" if ledger else "off"}


def _automated_op(account: str, kind: str, target: Any, anchor: Any, part: int,
                  body: Any) -> tuple[str, str, str, str]:
    if anchor in (None, ""):
        raise SendRefused(409, "no_anchor", kind=kind)
    import accounts
    platform, anchor, target = accounts.get_platform(account), str(anchor), str(target)
    return (platform, op_id(platform, account, kind, target, anchor, part), target,
            digest({"kind": kind, "anchor": anchor, "part": part} if body is None else body))


def automated_op_id(account: str, kind: str, target: Any, anchor: Any, *, part: int = 0) -> str:
    return _automated_op(str(account), kind, target, anchor, part, None)[1]


async def sent_broadcast_run(session, account: str, kind: str, anchor: str, body: Any) -> int | None:
    from sqlalchemy import text

    _, op, _, dig = _automated_op(account, kind, "mass", anchor, 0, body)
    return (await session.execute(text(
        "SELECT mass_run_id FROM send_ops"
        " WHERE account=:account AND op_id=:op AND digest=:digest AND state IN ('sent','resolved_sent')"),
        {"account": account, "op": op, "digest": dig})).scalar()


async def stranded_broadcasts(session, statuses: Iterable[str]) -> list[tuple[str, str, int, Any, str]]:
    from sqlalchemy import bindparam, text

    if _path is None:
        return []
    rows = await session.execute(text(
        "SELECT s.account, s.op_id, s.mass_run_id, s.result, s.updated_at FROM send_ops s JOIN mass_runs m"
        " ON m.id = s.mass_run_id AND m.account_id = s.account"
        " WHERE s.state = 'sent' AND s.result IS NOT NULL AND m.status IN :statuses"
        " AND s.updated_at >= strftime('%Y-%m-%d %H:%M:%f', 'now', :since) ORDER BY s.mass_run_id"
    ).bindparams(bindparam("statuses", expanding=True)),
        {"statuses": list(statuses), "since": _KEY_UNDER_24H_RETENTION})
    return [(account, op, run, json.loads(result), at) for account, op, run, result, at in rows]


async def jobs_with_run(session, ops: dict[int, tuple[str, str]], status: str) -> dict[int, int | None]:
    from sqlalchemy import bindparam, text

    if _path is None or not ops:
        return {}
    rows = await session.execute(text(
        "SELECT s.account, s.op_id, s.job_id, s.automation_run_id FROM send_ops s"
        " JOIN mass_runs m ON m.id = s.mass_run_id AND m.account_id = s.account"
        " WHERE s.op_id IN :ops AND s.job_id IN :jobs AND m.status = :status"
    ).bindparams(bindparam("ops", expanding=True), bindparam("jobs", expanding=True)),
        {"ops": sorted({op for _a, op in ops.values()}), "jobs": sorted(ops), "status": status})
    return {job: arun for account, op, job, arun in rows if ops.get(job) == (account, op)}


def require_id(result: Any, what: str) -> Any:
    head = result.get("story") if isinstance(result, dict) and "story" in result and result.get("id") is None else result
    val = head.get("id") if isinstance(head, dict) else None
    if isinstance(val, bool) or not isinstance(val, (int, str)):
        raise ValueError(f"{what} returned no usable id")
    try:
        uid = int(val)
    except ValueError as e:
        raise ValueError(f"{what} returned no usable id") from e
    if not (0 < uid <= 2**63 - 1):
        raise ValueError(f"{what} returned no usable id")
    return result


def retire_carrier(account: str, *, post_id: Any = None, op_id: str | None = None) -> int:
    if _path is None or (post_id is None and op_id is None):
        return 0
    where, val = ("op_id=?", op_id) if op_id is not None else ("upstream_id=?", str(post_id))
    with contextlib.closing(_connect()) as db:
        return db.execute(
            f"UPDATE send_ops SET result=json_set(COALESCE(result, '{{}}'), '$.carrier_deleted', 1), updated_at={_ADVANCE}"
            f" WHERE account=? AND kind='vault_carrier' AND state IN ('sent', 'resolved_sent')"
            f" AND COALESCE(json_extract(result, '$.carrier_deleted'), 0) = 0 AND {where}",
            (str(account), val),
        ).rowcount


def pending_carriers() -> tuple[dict[str, str], list[tuple[str, str, str]]]:
    if _path is None:
        return {}, []
    with contextlib.closing(_connect()) as db:
        unc = {a: ts for a, ts in db.execute(
            "SELECT account, MAX(updated_at) FROM send_ops WHERE kind='vault_carrier'"
            " AND (state='uncertain' OR (state='resolved_sent' AND upstream_id IS NULL"
            " AND COALESCE(json_extract(result, '$.carrier_deleted'), 0) = 0))"
            " GROUP BY account")}
        live = [(a, op, up) for a, op, up in db.execute(
            "SELECT account, op_id, upstream_id FROM send_ops"
            " WHERE kind='vault_carrier' AND state IN ('sent', 'resolved_sent')"
            " AND upstream_id IS NOT NULL AND COALESCE(json_extract(result, '$.carrier_deleted'), 0) = 0")]
    return unc, live


def resolve_carriers_scanned(account: str, *, before: str | None = None, by: str = "vault-sweep") -> int:
    if _path is None:
        return 0
    bound = " AND updated_at <= ?" if before is not None else ""
    args_unc = (by, str(account), before) if before is not None else (by, str(account))
    args_res = (str(account), before) if before is not None else (str(account),)
    with contextlib.closing(_connect()) as db:
        n1 = db.execute(
            f"UPDATE send_ops SET state='resolved_not_sent', resolved_by=?, resolved_at={_NOW}, updated_at={_ADVANCE}"
            f" WHERE account=? AND kind='vault_carrier' AND state='uncertain'{bound}",
            args_unc,
        ).rowcount
        n2 = db.execute(
            f"UPDATE send_ops SET result=json_set(COALESCE(result, '{{}}'), '$.carrier_deleted', 1), updated_at={_ADVANCE}"
            f" WHERE account=? AND kind='vault_carrier' AND state='resolved_sent' AND upstream_id IS NULL"
            f" AND COALESCE(json_extract(result, '$.carrier_deleted'), 0) = 0{bound}",
            args_res,
        ).rowcount
    return n1 + n2


def completed_automated_parts(account: str, kind: str, target: str, anchor: str | None,
                              count: int, *, body: Any = None) -> list[Sent | None]:
    if count <= 0:
        return []
    pairs = [(_automated_op(account, kind, target, anchor, p, body)[1::2]) for p in range(count)]
    ops = [op for op, _ in pairs]
    found: dict[tuple[str, str], tuple[str, str | None]] = {}
    try:
        with contextlib.closing(_connect()) as db:
            for i in range(0, len(ops), 200):
                chunk = ops[i:i + 200]
                for op, dig, state, res in db.execute(
                    f"SELECT op_id, digest, state, result FROM send_ops WHERE account=?"
                    f" AND state IN ('sent', 'resolved_sent') AND op_id IN ({','.join('?' * len(chunk))})",
                    (str(account), *chunk),
                ):
                    found[(op, dig)] = (state, res)
    except sqlite3.Error as e:
        raise SendRefused(503, "claim_failed", op_id=ops[0]) from e
    return [_replayed_send(*found[pair]) if pair in found else None for pair in pairs]


def automated_part_meta(account: str, kind: str, target: str, anchor: str | None,
                        count: int, *, body: Any = None) -> list[dict[str, Any] | None]:
    if count <= 0 or _path is None:
        return []
    pairs = [(_automated_op(account, kind, target, anchor, p, body)[1::2]) for p in range(count)]
    ops = [op for op, _ in pairs]
    found: dict[tuple[str, str], dict[str, Any] | None] = {}
    with contextlib.closing(_connect()) as db:
        for i in range(0, len(ops), 200):
            chunk = ops[i:i + 200]
            for op, dig, res in db.execute(
                f"SELECT op_id, digest, result FROM send_ops WHERE account=?"
                f" AND state='resolved_sent' AND result IS NOT NULL AND op_id IN ({','.join('?' * len(chunk))})",
                (str(account), *chunk),
            ):
                try:
                    parsed = json.loads(res)
                except ValueError:
                    parsed = None
                found[(op, dig)] = parsed if isinstance(parsed, dict) else None
    return [found.get(pair) for pair in pairs]


def preflight_automated(account: str, kind: str, target: str) -> None:
    import accounts
    import cell_hold
    import restore_reconcile

    account, target = str(account), str(target)
    platform = accounts.get_platform(account)
    _owner_epoch(platform, account)
    _capable(account, kind, target)
    check_permit()
    try:
        with contextlib.closing(_connect()) as db:
            if hold := cell_hold.blocking(cell_hold.holds(db), platform, account, True):
                raise send_tripwire.CellHeld(hold)
            restore_reconcile.refuse_queue(platform, kind, db)
            if db.execute(f"SELECT 1 FROM send_ops WHERE account=? AND target=? AND {_HELD} LIMIT 1",
                          (account, target)).fetchone():
                raise SendRefused(409, "fan_held", target=target)
    except sqlite3.Error as e:
        raise SendRefused(503, "claim_failed") from e


def completed_automated(account: str, kind: str, target: str, anchor: str, *, part: int = 0, body: Any) -> Sent | None:
    _, op, _, dig = _automated_op(account, kind, target, anchor, part, body)
    return completed(account, op, dig)


def started_automated(account: str, kind: str, target: str, anchor: str) -> bool:
    _, op, _, _ = _automated_op(account, kind, target, anchor, 0, None)
    with contextlib.closing(_connect()) as db:
        return db.execute(
            "SELECT 1 FROM send_ops WHERE account=? AND op_id=? AND state NOT IN ('refused', 'resolved_not_sent')",
            (account, op)).fetchone() is not None


async def held_fans(account: str) -> set[str]:
    if not cells():
        return set()
    import accounts
    _owner_epoch(accounts.get_platform(account), str(account))
    try:
        return await asyncio.to_thread(held_targets, account)
    except sqlite3.Error as e:
        raise SendRefused(503, "claim_failed") from e


def _dm_ledger(account: Any, kind: str) -> bool:
    from platforms import for_account

    return CAPABILITY.get(kind) == "send_message" and for_account(str(account)).dm_send_ledger


NO_INBOUND = object()


def _reply_stop(account: str, fan_id: int, inbound_at: Any = None) -> str | None:
    from sqlalchemy import func, select

    from db.engine import read_only_sync_engine
    from db.models import FanReplyControl, Message
    from fan_reply_control import GENUINE_INBOUND, _naive_utc, stop_reason
    with read_only_sync_engine().connect() as conn:
        control = conn.execute(select(FanReplyControl.mode, FanReplyControl.changed_at).where(
            FanReplyControl.account_id == account, FanReplyControl.fan_id == fan_id)).first()
        if control is None or control.mode == "human":
            return stop_reason(control, None)
        if inbound_at is NO_INBOUND:
            return "awaiting_new_message"
        if inbound_at is None:
            latest = conn.execute(select(func.max(Message.created_at)).where(
                Message.account_id == account, Message.fan_id == fan_id, *GENUINE_INBOUND)).scalar()
            return stop_reason(control, latest)
        anchor_dt = _naive_utc(inbound_at)
        if anchor_dt <= control.changed_at:
            return "awaiting_new_message"
        genuine = conn.execute(select(Message.message_id).where(
            Message.account_id == account, Message.fan_id == fan_id, *GENUINE_INBOUND,
            Message.created_at > control.changed_at, Message.created_at <= anchor_dt,
        ).limit(1)).scalar()
    return None if genuine is not None else "awaiting_new_message"


def reply_controlled(kind: str) -> bool:
    return kind not in NOT_REPLY_CONTROLLED


def check_reply_control(account: Any, kind: str, target: Any, inbound_at: Any = None,
                        *, force_reply_control: bool = False) -> None:
    if (not force_reply_control and not reply_controlled(kind)) or not str(target).isdigit():
        return
    try:
        reason = _reply_stop(str(account), int(target), inbound_at)
    except Exception:
        log.warning("send_ops: reply control read failed kind=%s account=%s target=%s", kind, account, target,
                    exc_info=True)
        reason = "read_failed"
    if reason is not None:
        raise SendRefused(409, "reply_control", reason=reason, target=str(target))


# Re-checked inside OFClient right before every write attempt, after pacing, slot waits and retries.
@contextlib.contextmanager
def reply_guard(account: Any, kind: str, target: Any, inbound_at: Any = None,
                *, force_reply_control: bool = False):
    if (not force_reply_control and not reply_controlled(kind)) or not str(target).isdigit():
        yield
        return
    from of_client import PRE_DISPATCH, OFDispatchRefused
    previous, stopped = PRE_DISPATCH.get(), []

    def last_check() -> str | None:
        try:
            check_reply_control(account, kind, target, inbound_at, force_reply_control=force_reply_control)
        except SendRefused as e:
            stopped.append(e)
            return f"reply_control:{e.detail['reason']}"
        return previous() if previous is not None else None
    token = PRE_DISPATCH.set(last_check)
    try:
        yield
    except OFDispatchRefused as e:
        if stopped:
            raise stopped[-1] from e
        raise
    finally:
        PRE_DISPATCH.reset(token)


async def automated(account: Any, kind: str, target: Any, anchor: Any,
                    send_fn: Callable[[], Awaitable[T]], *, part: int = 0, body: Any = None,
                    revive: Callable[[Any], T] | None = None, inbound_at: Any = None,
                    force_reply_control: bool = False) -> T:
    if force_reply_control or reply_controlled(kind):
        await asyncio.to_thread(check_reply_control, account, kind, target, inbound_at,
                                force_reply_control=force_reply_control)
    with reply_guard(account, kind, target, inbound_at, force_reply_control=force_reply_control):
        if not cells():
            if CAPABILITY.get(kind) != "send_message" or not await asyncio.to_thread(_dm_ledger, account, kind):
                return await send_fn()
        platform, op, target, dig = _automated_op(str(account), kind, target, anchor, part, body)
        import restore_reconcile
        await asyncio.to_thread(restore_reconcile.before_send, platform, str(account), kind, target)
        sent = await adispatch(platform, str(account), op, kind, target, dig, send_fn, ledger=not cells())
    return revive(sent.result) if sent.replay and revive else sent.result


def automated_begin(account: Any, kind: str, target: Any, anchor: Any, *, part: int = 0, body: Any = None,
                    ledger: bool = False) -> Claim | Sent:
    check_reply_control(account, kind, target)
    platform, op, target, dig = _automated_op(str(account), kind, target, anchor, part, body)
    import restore_reconcile
    restore_reconcile.before_send(platform, str(account), kind, target)
    return begin(platform, str(account), op, kind, target, dig, ledger=ledger)


def automated_sync(account: Any, kind: str, target: Any, anchor: Any,
                   send_fn: Callable[[], T], *, part: int = 0, body: Any = None,
                   revive: Callable[[Any], T] | None = None, ledger: bool = False, inbound_at: Any = None,
                   force_reply_control: bool = False, meta: Any = None) -> T:
    check_reply_control(account, kind, target, inbound_at, force_reply_control=force_reply_control)
    with reply_guard(account, kind, target, inbound_at, force_reply_control=force_reply_control):
        if not cells() and not ledger:
            ledger = _dm_ledger(account, kind)
            if not ledger:
                return send_fn()
        platform, op, target, dig = _automated_op(str(account), kind, target, anchor, part, body)
        import restore_reconcile
        restore_reconcile.before_send(platform, str(account), kind, target)
        sent = dispatch(platform, str(account), op, kind, target, dig, send_fn, ledger=ledger, meta=meta)
    return revive(sent.result) if sent.replay and revive else sent.result
