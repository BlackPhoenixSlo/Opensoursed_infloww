from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Iterable, NamedTuple, Sequence

from sqlalchemy import Select, and_, or_, select, text, tuple_, union_all, update

# Must not import messages (messages imports it).
from db.engine import get_session
from db.models import MASS_RUN_FAILED, MASS_RUN_INTERRUPTED, MASS_RUN_REFUSED, MassBroadcastCache, MassRun, Message
from of_shapes import queue_id as _frame_queue_id
import send_ops
from send_ops import MassRecord, sent_mass_record


# An accepted unsend must be mirrored onto `messages`, or the chat pane's cold-start seed repaints it as an EMPTY locked shell.

async def mark_unsent(
    account_id: str,
    message_id: int,
    fan_id: int | None = None,
    reason: str = "manual:chat",
    *,
    keep_earlier: bool = False,
) -> int:
    # PK is (account_id, fan_id, message_id) and nothing indexes message_id: with fan_id this is a seek, without it a scan; the fallback keeps a bodyless unsend from leaving a stale row.
    stmt = (
        update(Message)
        .where(
            Message.account_id == str(account_id),
            Message.message_id == int(message_id),
        )
        .values(is_unsent=True, unsent_reason=reason,
                unsent_at=datetime.utcnow())
    )
    if fan_id is not None:
        stmt = stmt.where(Message.fan_id == int(fan_id))
    if keep_earlier:
        stmt = stmt.where(Message.is_unsent.is_(False))
    async with get_session() as s:
        res = await s.execute(stmt)
    return res.rowcount or 0


async def mark_mass_runs_unsent(
    account_id: str,
    mass_run_ids: Sequence[int] | Select,
    reason: str = "manual:queue",
) -> int:
    async with get_session() as s:
        res = await s.execute(
            update(Message)
            .where(
                Message.account_id == str(account_id),
                Message.mass_run_id.in_(mass_run_ids),
                # Funnel follow-ups stay live on OF when the queue is canceled; purchasers keep their paid copy (OF cancel only pulls it from non-buyers).
                Message.funnel_step.is_(None),
                Message.purchased_at.is_(None),
                Message.is_unsent.is_(False),
            )
            .values(is_unsent=True, unsent_reason=reason,
                    unsent_at=datetime.utcnow())
        )
    return res.rowcount or 0


async def mark_queue_copies_unsent(
    account_id: str,
    queue_id: int,
    *,
    body: str | None,
    sent_at: datetime | None,
    reason: str = "manual:queue",
) -> tuple[int, int]:
    # A LIST-audience blast writes no mass_run_id and the inbox poll/scrape never tag its rows, so untagged copies are recognised by queueId or body.
    # Poll-written rows carry no queueId: match on normalized body within ±_BLAST_COPY_SLACK of sent_at.
    # One session, one commit with the MassRun.unsent_at stamp: a crash between the writes must not leave copies hidden and the run still spliceable.
    from attribution import _BLAST_COPY_SLACK
    from platforms import for_account

    require_unique = for_account(account_id).unsends_mass_by_record
    slack = _BLAST_COPY_SLACK
    now = datetime.utcnow()
    base = [
        Message.account_id == str(account_id),
        Message.direction == "out",
        Message.mass_run_id.is_(None),
        Message.funnel_step.is_(None),
        Message.purchased_at.is_(None),
        Message.is_unsent.is_(False),
    ]
    cols = (
        Message.fan_id, Message.message_id, Message.body, Message.created_at,
        Message.raw_json, Message.sent_by_employee_id, Message.automation_kind,
        Message.media_ids,
    )

    flipped = 0
    async with get_session() as s:
        queue_pred = (
            text("messages.raw_json GLOB '*queueId*'")
            if s.get_bind().dialect.name == "sqlite"
            else Message.raw_json.like("%queueId%")
        )
        if sent_at is not None:
            stmt = union_all(
                select(*cols).where(
                    *base,
                    Message.created_at >= sent_at - slack,
                    Message.created_at <= sent_at + slack,
                ),
                select(*cols).where(
                    *base,
                    Message.created_at > sent_at + slack,
                    queue_pred,
                ),
            )
        else:
            stmt = select(*cols).where(
                *base,
                Message.created_at >= datetime(1970, 1, 1),
                queue_pred,
            )
        rows = (await s.execute(stmt)).all()
        proof = await queue_proof(s, account_id, int(queue_id), sent_at, body) if require_unique else None
        hits = unsent_targets(int(queue_id), rows, body=body, sent_at=sent_at, proof=proof)
        if hits:
            for i in range(0, len(hits), 400):
                res = await s.execute(
                    update(Message)
                    .where(
                        Message.account_id == str(account_id),
                        tuple_(Message.fan_id, Message.message_id).in_(hits[i:i + 400]),
                    )
                    .values(is_unsent=True, unsent_reason=reason, unsent_at=now)
                )
                flipped += res.rowcount or 0
        stamped = (await s.execute(
            update(MassRun)
            .where(
                MassRun.account_id == str(account_id),
                MassRun.queue_id == int(queue_id),
                MassRun.unsent_at.is_(None),
            )
            .values(unsent_at=now)
        )).rowcount or 0
    return flipped, stamped


async def mark_queue_unsent(
    account_id: str,
    queue_id: int,
    reason: str = "manual:queue",
) -> int:
    # The queue -> runs lookup is a subquery so the whole broadcast flips in ONE statement: a per-run loop could stop half-applied.
    run = await mark_mass_runs_unsent(
        account_id,
        select(MassRun.id).where(
            MassRun.account_id == str(account_id),
            MassRun.queue_id == int(queue_id),
        ),
        reason=reason,
    )
    body, sent_at = await _queue_body_and_stamp(account_id, int(queue_id))
    copies, _stamped = await mark_queue_copies_unsent(
        account_id, int(queue_id), body=body, sent_at=sent_at, reason=reason)
    return run + copies


def _frame_of(raw_json: str | None) -> dict | None:
    if not raw_json:
        return None
    try:
        obj = json.loads(raw_json)
    except (ValueError, TypeError):
        return None
    return obj if isinstance(obj, dict) else None


def _queue_id_of(raw_json: str | None) -> int | None:
    # Structural, not substring: a substring test would pair a blast with any row that merely mentions the word.
    return _frame_queue_id(_frame_of(raw_json))


def _media_of(raw: str | None) -> frozenset[int]:
    try:
        ids = json.loads(raw or "[]")
    except (ValueError, TypeError):
        return frozenset()
    return frozenset(m for m in ids if type(m) is int) if isinstance(ids, list) else frozenset()


CopyRow = tuple[int, int, str | None, datetime | None, str | None, int | None, str | None, str | None]


class QueueProof(NamedTuple):
    record: MassRecord | None
    runs: list[tuple[int | None, datetime]]


def unsent_targets(
    queue_id: int | None,
    rows: Iterable[CopyRow],
    *,
    body: str | None,
    sent_at: datetime | None,
    proof: QueueProof | None = None,
) -> list[tuple[int, int]]:
    # Only the top-level queueId names a copy, and the body branch is honest only inside the window. With a proof (Fanvue) a row we attributed or one not marked isFromQueue is never a copy.
    from attribution import _BLAST_COPY_SLACK, _norm_body
    slack = _BLAST_COPY_SLACK.total_seconds()
    key = _norm_body(body) if body else ""
    hits: list[tuple[int, int]] = []
    for fan_id, message_id, row_body, created_at, raw_json, sent_by, kind, media in rows:
        frame = _frame_of(raw_json)
        row_qid = _frame_queue_id(frame)
        if queue_id is not None and row_qid is not None:
            if row_qid == int(queue_id):
                hits.append((int(fan_id), int(message_id)))
            continue
        if sent_at is None or created_at is None or abs((created_at - sent_at).total_seconds()) > slack:
            continue
        if proof is None:
            if key and _norm_body(row_body) == key:
                hits.append((int(fan_id), int(message_id)))
            continue
        if sent_by is not None or kind is not None or proof.record is None or frame is None \
                or frame.get("isFromQueue") is not True or str(fan_id) not in proof.record.recipients \
                or [qid for qid, stamp in proof.runs if abs(created_at - stamp) <= _BLAST_COPY_SLACK] != [queue_id]:
            continue
        if key:
            if _norm_body(row_body) != key:
                continue
        elif _norm_body(row_body) or not proof.record.media or _media_of(media) != proof.record.media:
            continue
        hits.append((int(fan_id), int(message_id)))
    return hits


async def queue_proof(s, account_id: str, queue_id: int, sent_at: datetime | None, body: str | None) -> QueueProof:
    from attribution import _BLAST_COPY_SLACK, _norm_body

    if sent_at is None:
        return QueueProof(sent_mass_record(account_id, queue_id), [])
    key, low, high = _norm_body(body), sent_at - 2 * _BLAST_COPY_SLACK, sent_at + 2 * _BLAST_COPY_SLACK
    live = [MassRun.status != MASS_RUN_INTERRUPTED, MassRun.queue_id.is_not(None), MassRun.sent_at.is_not(None)]
    if send_ops._path is not None:
        live.append(text(
            "EXISTS (SELECT 1 FROM send_ops o WHERE o.account = mass_runs.account_id AND o.mass_run_id = mass_runs.id"
            " AND o.state NOT IN ('refused', 'resolved_not_sent'))"))
    rows = (await s.execute(select(MassRun.queue_id, MassRun.sent_at, MassRun.started_at, MassRun.body).where(
        MassRun.account_id == account_id, MassRun.status.not_in((MASS_RUN_FAILED, MASS_RUN_REFUSED)), or_(*live),
        or_(MassRun.sent_at.between(low, high), and_(MassRun.sent_at.is_(None), MassRun.started_at.between(low, high))),
    ))).all()
    return QueueProof(sent_mass_record(account_id, queue_id),
                      [(qid, sent or minted) for qid, sent, minted, words in rows if words is None or _norm_body(words) == key])


async def _queue_body_and_stamp(
    account_id: str, queue_id: int,
) -> tuple[str | None, datetime | None]:
    async with get_session() as s:
        row = (await s.execute(
            select(MassRun.body, MassRun.sent_at).where(
                MassRun.account_id == str(account_id),
                MassRun.queue_id == int(queue_id),
                MassRun.sent_at.is_not(None),
            ).order_by(MassRun.id.desc())
        )).first()
        if row is not None and (row[0] or row[1]):
            return row[0], row[1]
        cached = (await s.execute(
            select(MassBroadcastCache.body_text, MassBroadcastCache.sent_at).where(
                MassBroadcastCache.account_id == str(account_id),
                MassBroadcastCache.queue_id == int(queue_id),
            )
        )).first()
    return (cached[0], cached[1]) if cached is not None else (None, None)
