#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_receipts_")
os.environ["IMG_CACHE_DIR"] = str(Path(_TMP.name) / "img-cache")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"q" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import dataclasses  # noqa: E402
import itertools  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
import fanvue_revenue  # noqa: E402
import fanvue_revenue_decide  # noqa: E402
import ownership  # noqa: E402
import secrets_store  # noqa: E402
import smart_list_rules  # noqa: E402
import transaction_ingest  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Transaction, VaultSend  # noqa: E402
from platforms import FANVUE, Lack, lack_reason  # noqa: E402

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid, iso  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

RECEIPTS = _ROOT / "fanvue" / "fixtures" / "receipts"
RECIPE = _ROOT / "docs" / "platform-recipe.md"
BANKABLE = frozenset({"subscription", "rebill", "ppv_message", "ppv_post", "tip", "tip_post"})
LACK_RECORDS: dict[Lack, tuple[str, ...]] = {
    Lack.PURCHASE_LINKAGE: ("ppv_message.json",),
    Lack.TIP_LEDGER: ("tip.json",),
    Lack.RENEWAL_STATE: ("subscriber_read_autorenew_on.json", "subscriber_read_autorenew_off.json"),
    Lack.LAPSE_DETECTION: ("lapse_roster.json",),
    Lack.RETURN_DETECTION: ("resubscribe_roster.json",),
    Lack.REFERRALS: ("referrals_w_read.json",),
}
_RECEIPT_KINDS = {"ppv_message.json": "ppv_message", "tip.json": "tip"}
_LEAKY_KEY = re.compile(r"token|cookie|card|cvc|cvv|password|secret|authori[sz]ation|email", re.I)
_LEAKY_VALUE = re.compile(r"[^@\s]+@[^@\s]+\.[a-z]{2,}|bearer\s|eyJ|https?://|(?<![0-9a-z])\d{13,19}(?![0-9a-z])", re.I)
_REDACTED = ("handle", "displayName")
_EARNING_KEYS = frozenset(fanvue_revenue._LOG_KEYS) | {"user"}
_DOCUMENTED_KEYS = _EARNING_KEYS | {"experienceAppUuid"}
_USER_KEYS = frozenset({"uuid", "isTopSpender"})
_SHAPE = ("source", "tipContext", "experienceUuid")
_CAP_CENTS = 3000
ALL = frozenset(Lack)
_HEAD = "| Lack | Proof (fixture or W-read record) | Date | Relay sha |\n|---|---|---|---|\n"

FAKE = FakeFanvue()
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
fanvue_backend.transport = FAKE.transport()
secrets_store.set_many({"FANVUE_CLIENT_ID": FAKE.client_id, "FANVUE_CLIENT_SECRET": FAKE.client_secret})
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
_SERIAL = itertools.count(1)
BUYER = _uuid(0xF, 0x86)


async def _creator() -> str:
    n = next(_SERIAL)
    creator, handle = _uuid(0xA, 0x8600 + n), f"receipt_{n}"
    FAKE.add_creator(creator, handle, handle, f"{handle}@example.invalid")
    account_registry.save_meta(creator, {"id": creator, "platform": "fanvue", "nickname": creator})
    verifier = f"verifier-{creator}-{'x' * 20}"
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    tokens = FAKE.transport().request(
        "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
        data={"grant_type": "authorization_code", "code": FAKE.consent(creator, challenge, _REDIRECT),
              "code_verifier": verifier, "redirect_uri": _REDIRECT}).json()
    GrantStore(fanvue_backend.session_path(creator)).write_new(tokens, FAKE.client_id, 1)
    async with get_session() as s:
        s.add(Account(id=creator, nickname=creator))
    return creator


@contextlib.contextmanager
def _banking(kinds: frozenset[str]):
    real = fanvue_revenue.BANKING_SOURCES
    fanvue_revenue.BANKING_SOURCES = kinds
    try:
        yield
    finally:
        fanvue_revenue.BANKING_SOURCES = real


def _load(path: Path) -> dict | str:
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        return f"{path.name}: unreadable ({type(exc).__name__})"
    return doc if isinstance(doc, dict) else f"{path.name}: not a JSON object"


def _leaks(node, where: str) -> list[str]:
    if isinstance(node, list):
        return [x for i, v in enumerate(node) for x in _leaks(v, f"{where}[{i}]")]
    if isinstance(node, (str, int)) and not isinstance(node, bool):
        return [f"{where}: email, bearer token, URL or card-length number"] if _LEAKY_VALUE.search(str(node)) else []
    if not isinstance(node, dict):
        return []
    out = [f"{where}.{k}: token, cookie, card or email data" for k in node if _LEAKY_KEY.search(k)]
    out += [f"{where}.{k}: not redacted" for k in _REDACTED if node.get(k) is not None]
    return out + [x for k, v in node.items() for x in _leaks(v, f"{where}.{k}")]


def _stamp_failures(name: str, doc: dict, *, money: bool) -> list[str]:
    proof = doc.get("proof") if isinstance(doc.get("proof"), dict) else {}
    keys = ("date", "relay_sha") + (("budget_running_total_cents",) if money else ())
    out = [f"{name}: proof.{k} missing" for k in keys if proof.get(k) in (None, "")]
    if money and proof.get("budget_running_total_cents") is not None and not (
            isinstance(proof["budget_running_total_cents"], int) and 0 < proof["budget_running_total_cents"] <= _CAP_CENTS):
        out.append(f"{name}: proof.budget_running_total_cents outside the $30 cap")
    return out + _leaks(doc, name)


@contextlib.contextmanager
def _joined(field: str | None):
    real = fanvue_revenue.RENEWAL_JOIN
    fanvue_revenue.RENEWAL_JOIN = field
    try:
        yield
    finally:
        fanvue_revenue.RENEWAL_JOIN = real


def _receipt_failures(name: str, doc: dict, kind: str, renewal_join: str | None = None) -> list[str]:
    row, receipt = doc.get("earning"), doc.get("receipt")
    if not isinstance(row, dict) or not isinstance(receipt, dict):
        return [f"{name}: needs earning and receipt objects"]
    out = _stamp_failures(name, doc, money=True)
    out += [f"{name}: receipt.{k} missing" for k in ("fan_charged_cents", "creator_gross_cents", "creator_net_cents")
            if not isinstance(receipt.get(k), int)]
    budget = doc["proof"].get("budget_running_total_cents") if isinstance(doc.get("proof"), dict) else None
    if isinstance(receipt.get("fan_charged_cents"), int) and isinstance(budget, int) and receipt["fan_charged_cents"] > budget:
        out.append(f"{name}: receipt.fan_charged_cents over proof.budget_running_total_cents")
    join = doc.get("join_field")
    allowed = _EARNING_KEYS | ({join.split(".")[0]} if isinstance(join, str) else set())
    out += [f"{name}.earning.{k}: not a logged earnings key" for k in row if k not in allowed]
    user = row.get("user")
    out += [f"{name}.earning.user.{k}: not uuid or isTopSpender" for k in (user if isinstance(user, dict) else {})
            if k not in _USER_KEYS]
    if doc.get("shape") != {k: row.get(k) for k in _SHAPE}:
        out.append(f"{name}: shape must pin the row's source, tipContext and experienceUuid")
    if kind == "rebill":
        value = fanvue_revenue.join_value(row, join if isinstance(join, str) else None)
        if isinstance(join, str) and join.split(".")[0] in _DOCUMENTED_KEYS:
            out.append(f"{name}: join_field {join!r} is a key every earnings row carries")
        if value is None:
            out.append(f"{name}: rebill joins only on a join field its raw row carries")
        elif value not in _leaves((doc.get("context") or {}).get("subscription")) or value == (user.get("uuid") if isinstance(user, dict) else None):
            out.append(f"{name}: its join value is not an id of the Fan's subscription in context.subscription")
        if row.get("source") != "renewal" or row.get("experienceUuid"):
            out.append(f"{name}: a rebill row is a renewal without an experienceUuid")
        if join != renewal_join:
            out.append(f"{name}: join_field {join!r} is not fanvue_revenue.RENEWAL_JOIN {renewal_join!r}")
        if out:
            return out
    with _joined(renewal_join):
        got = fanvue_revenue.parse_earning(row)
    mapped = got if isinstance(got, str) else got.kind
    if mapped != kind:
        out.append(f"{name}: its earnings row maps to {mapped}, not {kind}")
    if kind == "ppv_post" and not (isinstance(post := row.get("postUuid"), str) and account_registry.UUID_SHAPE.fullmatch(post)):
        out.append(f"{name}: a post unlock row needs the post's postUuid")
    if kind == "ppv_post" and _post_media(doc) is None:
        out.append(f"{name}: joins only with ownership rows stamped (0 < context.ownership_rows_stamped <= post_media_count)")
    return out


def _leaves(node: object) -> set[str]:
    if isinstance(node, dict):
        node = list(node.values())
    if isinstance(node, list):
        return {x for v in node for x in _leaves(v)}
    return {node} if isinstance(node, str) and node else set()


def _post_media(doc: dict) -> int | None:
    ctx = doc.get("context") if isinstance(doc.get("context"), dict) else {}
    media, stamped = ctx.get("post_media_count"), ctx.get("ownership_rows_stamped")
    ok = all(type(v) is int for v in (media, stamped)) and 0 < stamped <= media
    return media if ok else None


def _proof_rows(recipe: str) -> dict[str, list[str]]:
    _, found, rest = recipe.partition("\n## Fanvue\n")
    section = rest.split("\n## ", 1)[0] if found else ""
    rows = {}
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) >= 4 and cells[0] in Lack.__members__:
            rows[cells[0]] = cells
    return rows


def _spend_failures(receipts: Path) -> list[str]:
    docs = [d for p in _fixtures(receipts) if isinstance(d := _load(p), dict) and isinstance(d.get("receipt"), dict)]
    total = sum(c for d in docs if isinstance(c := d["receipt"].get("fan_charged_cents"), int))
    return [f"receipts: fan charges sum to {total} cents, over the $30 cap"] if total > _CAP_CENTS else []


_ROSTER_READ = {"method": "GET", "host": "api.fanvue.com", "path": "/v1/subscribers", "status": 200}


def _part(doc: dict, *keys: str) -> dict:
    for k in keys:
        doc = doc.get(k) if isinstance(doc, dict) else None
    return doc if isinstance(doc, dict) else {}


def _roster_failures(name: str, doc: dict, receipts: Path) -> list[str]:
    if name not in ("lapse_roster.json", "resubscribe_roster.json"):
        return []
    read, crawl, snap = _part(doc, "read"), _part(doc, "relay", "crawl"), _part(doc, "relay", "snapshot")
    calls = read.get("upstream")
    out = [] if isinstance(calls, list) and calls and all(c == _ROSTER_READ for c in calls) else [
        f"{name}: read.upstream must be GET api.fanvue.com/v1/subscribers answering 200, each one"]
    if crawl.get("roster") != "crawled":
        out.append(f"{name}: the Relay's roster crawl did not land ({crawl.get('roster')!r})")
    if name == "lapse_roster.json":
        if read.get("relay") != {"list": [], "hasMore": False}:
            out.append(f"{name}: not a clean empty page (want 200, no rows, no next page)")
        if crawl.get("listed") != 0 or not snap.get("expired_at") or not (
                str(snap.get("seen_at") or "") < str(snap.get("crawled_at") or "") != ""):
            out.append(f"{name}: the roster consumer did not record the Fan expired")
        return out
    lapse = _load(receipts / "lapse_roster.json") if (receipts / "lapse_roster.json").is_file() else {}
    lapsed_at = str(_part(lapse, "relay", "snapshot").get("crawled_at") or "") if isinstance(lapse, dict) else ""
    rows = _part(read, "relay").get("list")
    if not (isinstance(rows, list) and len(rows) == 1):
        out.append(f"{name}: the read must list the sandbox Fan alone")
    back = str(snap.get("resubscribed_at") or "")
    if not (isinstance(crawl.get("returned"), int) and crawl["returned"] >= 1 and back
            and back == str(snap.get("subscribe_at") or "") and lapsed_at and back > lapsed_at):
        out.append(f"{name}: the roster consumer did not set resubscribed_at after the recorded lapse")
    return out


def roster_flag_failures(lacks: frozenset[Lack], confirms_empty: bool) -> list[str]:
    lapse_lifted = Lack.LAPSE_DETECTION not in lacks
    out = [] if confirms_empty == lapse_lifted else [
        f"confirms_empty_active_roster is {confirms_empty} but LAPSE_DETECTION is {'lifted' if lapse_lifted else 'held'}"]
    if Lack.RETURN_DETECTION not in lacks and not lapse_lifted:
        out.append("RETURN_DETECTION lifted while LAPSE_DETECTION is held")
    return out


def gate_failures(banking: frozenset[str], lacks: frozenset[Lack], receipts: Path, recipe: str,
                  renewal_join: str | None = None) -> list[str]:
    out = [f"{k}: not a bankable Relay kind" for k in sorted(banking - BANKABLE)] + _spend_failures(receipts)
    for kind in sorted(banking & BANKABLE):
        path = receipts / f"{kind}.json"
        doc = _load(path) if path.is_file() else f"{kind}: banks with no receipt fixture {path.name}"
        out += [doc] if isinstance(doc, str) else _receipt_failures(path.name, doc, kind, renewal_join)
    table = _proof_rows(recipe)
    for lack, names in LACK_RECORDS.items():
        if lack in lacks:
            continue
        for name in names:
            path = receipts / name
            doc = _load(path) if path.is_file() else f"{lack.value}: lifted without {name}"
            if isinstance(doc, str):
                out.append(doc)
            elif name in _RECEIPT_KINDS:
                out += _receipt_failures(name, doc, _RECEIPT_KINDS[name])
            else:
                out += _stamp_failures(name, doc, money=False) + _roster_failures(name, doc, receipts)
            cells = table.get(lack.value)
            if not cells or f"`{name}`" not in cells[1]:
                out.append(f"{lack.value}: no Fanvue Proofs-table row naming {name}")
            elif not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cells[2]) or not re.fullmatch(r"[0-9a-f]{7,40}", cells[3]):
                out.append(f"{lack.value}: Proofs-table row needs a date and a relay sha")
    return out


async def receipt_failures(path: Path) -> list[str]:
    doc = _load(path)
    if isinstance(doc, str) or not isinstance(doc.get("receipt"), dict) or not isinstance(doc.get("earning"), dict):
        return [] if not isinstance(doc, str) else [doc]
    kind, receipt = path.stem, doc["receipt"]
    row = {**doc["earning"], "date": iso(datetime.now(timezone.utc) - timedelta(minutes=10))}
    creator = await _creator()
    media, post_media = _post_media(doc) if kind == "ppv_post" else None, None
    if media and isinstance(row.get("postUuid"), str):
        FAKE.add_post(creator, row["postUuid"], datetime.now(timezone.utc), text="paid post", price_cents=row.get("gross"),
                      media=media)
        post_media = FAKE.creators[creator].posts[-1]["mediaUuids"]
    now = datetime.now(timezone.utc)
    w = fanvue_revenue._windows[creator] = fanvue_revenue_decide.Windows.first(now)
    w.backfill_end, w.walked_at = w.floor, now
    FAKE.fail(200, {"data": [row], "nextCursor": None}, path="/v1/insights/earnings")
    with _banking(fanvue_revenue.BANKING_SOURCES | {kind}), \
            _joined(doc.get("join_field") if kind == "rebill" else fanvue_revenue.RENEWAL_JOIN):
        await transaction_ingest.run_one_tick(creator, mode="recent")
    async with get_session() as s:
        rows = list((await s.execute(select(Transaction).where(Transaction.account_id == creator))).scalars())
    if len(rows) != 1:
        return [f"{path.name}: banked {len(rows)} rows, want 1 (seen {fanvue_revenue.seen(creator)})"]
    t, raw = rows[0], json.loads(rows[0].raw_json)["earning"]
    buyer = row["user"].get("uuid") if isinstance(row.get("user"), dict) else None
    want = {"kind": kind, "amount_cents": receipt.get("creator_gross_cents"),
            "net_cents": receipt.get("creator_net_cents"), "total": receipt.get("fan_charged_cents"),
            "currency": "USD", "fan_id": fanvue_ids.lookup(creator, "fan", buyer) if buyer else None}
    got = {"kind": t.kind, "amount_cents": t.amount_cents, "net_cents": t.net_cents, "total": raw.get("total"),
           "currency": t.currency, "fan_id": t.fan_id}
    out = [f"{path.name}: {k} {got[k]!r} != receipt {want[k]!r}" for k in want if got[k] != want[k]]
    if want["fan_id"] is None:
        out.append(f"{path.name}: no buyer alias")
    if kind == "ppv_message" and len({got["amount_cents"], got["net_cents"], got["total"]}) != 3:
        out.append(f"{path.name}: chat PPV gross, net and total must all differ")
    if kind == "ppv_post":
        async with get_session() as s:
            owned = set((await s.execute(select(VaultSend.media_id).where(
                VaultSend.account_id == creator, VaultSend.fan_id == t.fan_id,
                VaultSend.was_purchased.is_(True)))).scalars())
        want_media = {fanvue_ids.lookup(creator, "media", u) for u in post_media or ()}
        if not want_media or owned != want_media:
            out.append(f"{path.name}: buyer owns {len(owned)} media, {len(owned & want_media)} of its post's "
                       f"{len(want_media)}")
    return out


def _fixtures(receipts: Path) -> list[Path]:
    return sorted(receipts.glob("*.json"))


def _sample(earning: dict | None = None, **over) -> dict:
    row = {"date": "2026-01-15T10:30:00.000Z", "gross": 999, "net": 799, "total": 1099, "currency": "USD",
           "source": "message", "tipContext": None, "transactionOrderId": f"fv-{uuid.uuid4()}",
           "transactionOrderStatus": "availableForPayout", "messageUuid": _uuid(0x3, 0x86),
           "user": {"uuid": BUYER, "isTopSpender": False}} | (earning or {})
    return {"earning": row, "shape": {k: row.get(k) for k in _SHAPE},
            "receipt": {"fan_charged_cents": 1099, "creator_gross_cents": 999, "creator_net_cents": 799},
            "proof": {"date": "2026-01-15", "relay_sha": "0000000000", "budget_running_total_cents": 1099}} | over


_TIP = {"source": "tip", "messageUuid": None}
_RENEWAL = {"source": "renewal", "messageUuid": None}
_READ = {"read": {"data": [], "nextCursor": None}, "proof": {"date": "2026-01-15", "relay_sha": "0000000000"}}
_LAPSED = {"read": {"relay": {"list": [], "hasMore": False}, "upstream": [_ROSTER_READ]},
           "relay": {"crawl": {"roster": "crawled", "listed": 0, "returned": 0},
                     "snapshot": {"expired_at": "2026-01-15 09:00:00", "seen_at": "2026-01-15 08:00:00",
                                  "crawled_at": "2026-01-15 09:00:00"}},
           "proof": _READ["proof"]}
_BACK = {"read": {"relay": {"list": [{"id": 1}], "hasMore": False}, "upstream": [_ROSTER_READ]},
         "relay": {"crawl": {"roster": "crawled", "listed": 1, "returned": 1},
                   "snapshot": {"subscribe_at": "2026-01-15 10:00:00", "resubscribed_at": "2026-01-15 10:00:00"}},
         "proof": _READ["proof"]}
_ROSTER_DOCS = {"lapse_roster.json": _LAPSED, "resubscribe_roster.json": _BACK}


def _seed(dirpath: Path, name: str, doc: dict) -> Path:
    dirpath.mkdir(parents=True, exist_ok=True)
    (dirpath / name).write_text(json.dumps(doc))
    return dirpath / name


def _row(lack: str, *names: str, date: str = "2026-01-15", sha: str = "0000000000") -> str:
    return f"| {lack} | {', '.join(f'`{n}`' for n in names)} | {date} | {sha} |"


def _recipe(*rows: str) -> str:
    return "# Platform recipe\n\n## Fanvue\n\n" + _HEAD + "".join(r + "\n" for r in rows) + "\n## Parked\n"


def _tmp(label: str) -> Path:
    return Path(_TMP.name) / f"{label}-{uuid.uuid4().hex[:8]}"


def _all_records(d: Path) -> list[str]:
    _seed(d, "ppv_message.json", _sample())
    _seed(d, "tip.json", _sample(_TIP))
    for names in list(LACK_RECORDS.values())[2:]:
        for name in names:
            _seed(d, name, _ROSTER_DOCS.get(name, _READ))
    return [_row(lack.value, *names) for lack, names in LACK_RECORDS.items()]


def case_the_shipped_banking_set_and_lacks_pass_the_gate():
    recipe = RECIPE.read_text()
    assert recipe.count(_HEAD) == 1, "the Fanvue Proofs table header moved"
    assert gate_failures(fanvue_revenue.BANKING_SOURCES, FANVUE.lacks, RECEIPTS, recipe,
                         fanvue_revenue.RENEWAL_JOIN) == []
    assert roster_flag_failures(FANVUE.lacks, FANVUE.confirms_empty_active_roster) == []


def case_the_committed_referrals_w_read_is_one_referral_read_per_relay_answer_all_200_and_empty():
    doc = json.loads((RECEIPTS / "referrals_w_read.json").read_text())
    assert (doc["read"]["status"], doc["read"]["referral_rows"]) == (200, 0), doc["read"]
    reads = [c for c in doc["read"]["calls"] if c["method"] == "GET"]
    assert len(reads) == len(doc["read"]["relay"]) and {c["for"] for c in reads} == set(doc["read"]["relay"]), reads
    assert all((c["host"], c["path"], c["status"]) == ("api.fanvue.com", "/v1/insights/earnings", 200)
               and "source=referral" in c["query"].split("&") for c in reads), reads


async def case_every_committed_receipt_fixture_matches_its_receipt_through_dispatch():
    for path in _fixtures(RECEIPTS):
        assert (got := await receipt_failures(path)) == [], (path.name, got)


def case_a_banking_kind_without_its_fixture_fails_the_gate():
    for kind in sorted(BANKABLE):
        got = gate_failures(frozenset({kind}), ALL, _tmp("empty"), _recipe())
        assert got == [f"{kind}: banks with no receipt fixture {kind}.json"], (kind, got)
    assert gate_failures(frozenset({"renewal"}), ALL, _tmp("empty"), _recipe()) == [
        "renewal: not a bankable Relay kind"]


def case_a_banking_kind_whose_fixture_row_maps_elsewhere_fails_the_gate():
    d = _tmp("wrong-kind")
    _seed(d, "tip.json", _sample())
    assert gate_failures(frozenset({"tip"}), ALL, d, _recipe()) == [
        "tip.json: its earnings row maps to ppv_message, not tip"]
    _seed(d, "ppv_message.json", _sample())
    assert gate_failures(frozenset({"ppv_message"}), ALL, d, _recipe()) == []


_SUB_ID = _uuid(0x5, 0x86)
_SUBSCRIPTION = {"context": {"subscription": {"source": "subscription", "subscriptionUuid": _SUB_ID}}}


def case_rebill_joins_only_when_its_fixture_records_the_join_field():
    d = _tmp("rebill")
    _seed(d, "rebill.json", _sample(_RENEWAL))
    assert gate_failures(frozenset({"rebill"}), ALL, d, _recipe()) == [
        "rebill.json: rebill joins only on a join field its raw row carries"]
    _seed(d, "rebill.json", _sample(_RENEWAL, join_field="subscriptionUuid", **_SUBSCRIPTION))
    assert gate_failures(frozenset({"rebill"}), ALL, d, _recipe(), "subscriptionUuid") == [
        "rebill.json: rebill joins only on a join field its raw row carries"]
    for falsy in (False, 0, {}, [], ""):
        _seed(d, "rebill.json", _sample(_RENEWAL | {"subscriptionUuid": falsy}, join_field="subscriptionUuid",
                                        **_SUBSCRIPTION))
        assert gate_failures(frozenset({"rebill"}), ALL, d, _recipe(), "subscriptionUuid") == [
            "rebill.json: rebill joins only on a join field its raw row carries"], falsy
    _seed(d, "rebill.json", _sample(_RENEWAL | {"subscriptionUuid": _SUB_ID}, join_field="subscriptionUuid",
                                    **_SUBSCRIPTION))
    assert gate_failures(frozenset({"rebill"}), ALL, d, _recipe(), "subscriptionUuid") == []
    assert gate_failures(frozenset({"rebill"}), ALL, d, _recipe()) == [
        "rebill.json: join_field 'subscriptionUuid' is not fanvue_revenue.RENEWAL_JOIN None"]
    assert gate_failures(frozenset({"rebill"}), ALL, d, _recipe(), "planUuid") == [
        "rebill.json: join_field 'subscriptionUuid' is not fanvue_revenue.RENEWAL_JOIN 'planUuid'"]
    _seed(d, "rebill.json", _sample(_RENEWAL | {"subscriptionUuid": _SUB_ID, "experienceUuid": _uuid(0x6, 0x86)},
                                    join_field="subscriptionUuid", **_SUBSCRIPTION))
    assert gate_failures(frozenset({"rebill"}), ALL, d, _recipe(), "subscriptionUuid") == [
        "rebill.json: a rebill row is a renewal without an experienceUuid"]
    _seed(d, "rebill.json", _sample(_RENEWAL | {"subscription": {"uuid": _SUB_ID}}, join_field="subscription.uuid",
                                    **_SUBSCRIPTION))
    assert gate_failures(frozenset({"rebill"}), ALL, d, _recipe(), "subscription.uuid") == []


def case_a_rebill_join_value_must_be_an_id_of_the_fans_subscription():
    d = _tmp("rebill-context")
    joined = _RENEWAL | {"subscriptionUuid": _SUB_ID}
    wrong = "rebill.json: its join value is not an id of the Fan's subscription in context.subscription"
    for context in ({}, {"context": {}}, {"context": {"subscription": {"subscriptionUuid": _uuid(0x5, 0x87)}}},
                    {"context": {"subscription": {"user": {"uuid": BUYER}}}}):
        _seed(d, "rebill.json", _sample(joined, join_field="subscriptionUuid", **context))
        assert gate_failures(frozenset({"rebill"}), ALL, d, _recipe(), "subscriptionUuid") == [wrong], context
    _seed(d, "rebill.json", _sample(_RENEWAL | {"payerUuid": BUYER}, join_field="payerUuid",
                                    context={"subscription": {"user": {"uuid": BUYER}}}))
    assert gate_failures(frozenset({"rebill"}), ALL, d, _recipe(), "payerUuid") == [wrong]


def case_a_join_field_every_documented_earnings_row_carries_never_backs_rebill():
    documented = {"currency", "date", "experienceAppUuid", "experienceUuid", "gross", "messageType", "messageUuid",
                  "net", "postUuid", "reversedTransactionOrderId", "source", "tipContext", "total",
                  "transactionOrderId", "transactionOrderStatus", "user"}
    assert documented == _DOCUMENTED_KEYS, documented ^ _DOCUMENTED_KEYS
    d = _tmp("rebill-documented")
    for join in ("transactionOrderId", "user.uuid", "experienceAppUuid", "messageUuid", "date"):
        row = _RENEWAL | {"transactionOrderId": _SUB_ID, "experienceAppUuid": _SUB_ID, "messageUuid": _SUB_ID,
                          "date": _SUB_ID, "user": {"uuid": _SUB_ID, "isTopSpender": False}}
        _seed(d, "rebill.json", _sample(row, join_field=join, **_SUBSCRIPTION))
        assert f"rebill.json: join_field {join!r} is a key every earnings row carries" in gate_failures(
            frozenset({"rebill"}), ALL, d, _recipe(), join), join


async def case_a_rebill_fixture_banks_one_rebill_row_through_dispatch_on_its_join():
    d = _tmp("rebill-dispatch")
    path = _seed(d, "rebill.json", _sample(_RENEWAL | {"subscriptionUuid": _uuid(0x5, 0x89)},
                                           join_field="subscriptionUuid"))
    assert await receipt_failures(path) == []
    doc = json.loads(path.read_text())
    doc["earning"].pop("subscriptionUuid")
    path.write_text(json.dumps(doc))
    [got] = await receipt_failures(path)
    assert got.startswith("rebill.json: banked 0 rows, want 1") and "renewal:untied" in got, got


def case_each_money_lack_lifted_without_its_record_fails_the_gate():
    for lack, names in LACK_RECORDS.items():
        got = gate_failures(frozenset(), ALL - {lack}, _tmp("none"), _recipe())
        assert got == [x for n in names for x in (f"{lack.value}: lifted without {n}",
                                                  f"{lack.value}: no Fanvue Proofs-table row naming {n}")], (lack, got)


def case_each_money_lack_lifts_once_its_records_and_proofs_row_are_on_file():
    d = _tmp("all")
    rows = _all_records(d)
    lifted = ALL - set(LACK_RECORDS)
    assert gate_failures(frozenset(), lifted, d, _recipe(*rows)) == []
    for i, (lack, names) in enumerate(LACK_RECORDS.items()):
        got = gate_failures(frozenset(), lifted, d, _recipe(*rows[:i], *rows[i + 1:]))
        assert got == [f"{lack.value}: no Fanvue Proofs-table row naming {n}" for n in names], (lack, got)
    assert gate_failures(frozenset(), lifted, d, _recipe(*rows).replace("## Fanvue\n", "## Fansly\n")) != []


def case_a_proofs_row_without_its_date_or_relay_sha_backs_no_lift():
    d = _tmp("cells")
    rows = _all_records(d)
    lifted = ALL - set(LACK_RECORDS)
    for i, (lack, names) in enumerate(LACK_RECORDS.items()):
        for blank in ({"date": ""}, {"sha": ""}, {"date": "soon"}, {"sha": "tbd"}):
            got = gate_failures(frozenset(), lifted, d, _recipe(*rows[:i], _row(lack.value, *names, **blank),
                                                               *rows[i + 1:]))
            assert got == [f"{lack.value}: Proofs-table row needs a date and a relay sha"] * len(names), (lack, blank, got)


def case_the_wrong_record_never_backs_a_lift():
    d = _tmp("swap")
    _seed(d, "ppv_message.json", _sample(_TIP))
    got = gate_failures(frozenset(), ALL - {Lack.PURCHASE_LINKAGE}, d,
                        _recipe(_row("PURCHASE_LINKAGE", "ppv_message.json")))
    assert got == ["ppv_message.json: its earnings row maps to tip, not ppv_message"], got
    _seed(d, "lapse_roster.json", {k: v for k, v in _LAPSED.items() if k != "proof"})
    got = gate_failures(frozenset(), ALL - {Lack.LAPSE_DETECTION}, d,
                        _recipe(_row("LAPSE_DETECTION", "ppv_message.json")))
    assert got == ["lapse_roster.json: proof.date missing", "lapse_roster.json: proof.relay_sha missing",
                   "LAPSE_DETECTION: no Fanvue Proofs-table row naming lapse_roster.json"], got


def _bent(doc: dict, path: str, value) -> dict:
    doc = json.loads(json.dumps(doc))
    *head, last = path.split(".")
    node = doc
    for k in head:
        node = node[k]
    node[last] = value
    return doc


_LAPSE_BENDS = {
    "read.relay": ({"list": [], "hasMore": True}, "not a clean empty page (want 200, no rows, no next page)"),
    "read.upstream": ([{**_ROSTER_READ, "status": 500}], "read.upstream must be GET api.fanvue.com/v1/subscribers "
                                                         "answering 200, each one"),
    "relay.crawl.roster": ("empty", "the Relay's roster crawl did not land ('empty')"),
    "relay.crawl.listed": (1, "the roster consumer did not record the Fan expired"),
    "relay.snapshot.expired_at": (None, "the roster consumer did not record the Fan expired"),
    "relay.snapshot.seen_at": ("2026-01-15 09:00:00", "the roster consumer did not record the Fan expired"),
}
_BACK_BENDS = {
    "read.relay": ({"list": [], "hasMore": False}, "the read must list the sandbox Fan alone"),
    "relay.crawl.returned": (0, "the roster consumer did not set resubscribed_at after the recorded lapse"),
    "relay.snapshot.resubscribed_at": (None, "the roster consumer did not set resubscribed_at after the recorded lapse"),
    "relay.snapshot.subscribe_at": ("2026-01-14 10:00:00",
                                    "the roster consumer did not set resubscribed_at after the recorded lapse"),
}


def case_only_a_clean_empty_read_the_consumer_recorded_backs_the_lapse_lift():
    lifted = ALL - {Lack.LAPSE_DETECTION}
    recipe = _recipe(_row("LAPSE_DETECTION", "lapse_roster.json"))
    d = _tmp("lapse")
    _seed(d, "lapse_roster.json", _LAPSED)
    assert gate_failures(frozenset(), lifted, d, recipe) == []
    for path, (value, why) in _LAPSE_BENDS.items():
        _seed(d, "lapse_roster.json", _bent(_LAPSED, path, value))
        assert gate_failures(frozenset(), lifted, d, recipe) == [f"lapse_roster.json: {why}"], path


def case_only_a_return_the_consumer_recorded_after_the_lapse_backs_the_return_lift():
    lifted = ALL - {Lack.LAPSE_DETECTION, Lack.RETURN_DETECTION}
    recipe = _recipe(_row("LAPSE_DETECTION", "lapse_roster.json"), _row("RETURN_DETECTION", "resubscribe_roster.json"))
    d = _tmp("back")
    _seed(d, "lapse_roster.json", _LAPSED)
    _seed(d, "resubscribe_roster.json", _BACK)
    assert gate_failures(frozenset(), lifted, d, recipe) == []
    for path, (value, why) in _BACK_BENDS.items():
        _seed(d, "resubscribe_roster.json", _bent(_BACK, path, value))
        assert gate_failures(frozenset(), lifted, d, recipe) == [f"resubscribe_roster.json: {why}"], path
    _seed(d, "resubscribe_roster.json", _BACK)
    _seed(d, "lapse_roster.json", _bent(_LAPSED, "relay.snapshot.crawled_at", "2026-01-15 11:00:00"))
    assert gate_failures(frozenset(), lifted, d, recipe) == [
        "resubscribe_roster.json: the roster consumer did not set resubscribed_at after the recorded lapse"]


def case_the_empty_roster_flag_flips_only_with_the_lapse_lift_and_return_lifts_only_after_it():
    held = ALL
    assert roster_flag_failures(held, False) == []
    assert roster_flag_failures(held, True) == ["confirms_empty_active_roster is True but LAPSE_DETECTION is held"]
    assert roster_flag_failures(held - {Lack.LAPSE_DETECTION}, False) == [
        "confirms_empty_active_roster is False but LAPSE_DETECTION is lifted"]
    assert roster_flag_failures(held - {Lack.LAPSE_DETECTION}, True) == []
    assert roster_flag_failures(held - {Lack.LAPSE_DETECTION, Lack.RETURN_DETECTION}, True) == []
    assert roster_flag_failures(held - {Lack.RETURN_DETECTION}, False) == [
        "RETURN_DETECTION lifted while LAPSE_DETECTION is held"]


def case_a_fixture_with_identity_or_card_data_fails_the_gate():
    d = _tmp("leak")
    s = _sample({"user": {"uuid": BUYER, "handle": "buyer_fan", "displayName": "Buyer Fan"}, "buyerNote": "ok"})
    _seed(d, "ppv_message.json", s | {"receipt": s["receipt"] | {"cardLast4": "4242"}})
    _seed(d, "referrals_w_read.json", _READ | {"read": {"headers": {"Authorization": "Bearer x"},
                                                        "rows": ["fan@example.com", "see https://x.invalid/a",
                                                                 "eyJhbGciOiJIUzI1NiJ9", "4242424242424242",
                                                                 4242424242424242, "ok 2026-01-15T10:30:00Z"]}})
    got = gate_failures(frozenset({"ppv_message"}), ALL - {Lack.REFERRALS}, d,
                        _recipe(_row("REFERRALS", "referrals_w_read.json")))
    assert sorted(got) == sorted([
        "ppv_message.json.earning.user.handle: not redacted",
        "ppv_message.json.earning.user.displayName: not redacted",
        "ppv_message.json.earning.user.handle: not uuid or isTopSpender",
        "ppv_message.json.earning.user.displayName: not uuid or isTopSpender",
        "ppv_message.json.earning.buyerNote: not a logged earnings key",
        "ppv_message.json.receipt.cardLast4: token, cookie, card or email data",
        "referrals_w_read.json.read.headers.Authorization: token, cookie, card or email data",
        "referrals_w_read.json.read.headers.Authorization: email, bearer token, URL or card-length number",
        *[f"referrals_w_read.json.read.rows[{i}]: email, bearer token, URL or card-length number" for i in range(5)],
    ]), got


def case_a_receipt_fixture_needs_its_stamp_and_a_budget_under_the_cap():
    d = _tmp("stamp")
    _seed(d, "ppv_message.json", _sample(proof={"date": "2026-01-15", "relay_sha": "",
                                                "budget_running_total_cents": 3001}))
    assert gate_failures(frozenset({"ppv_message"}), ALL, d, _recipe()) == [
        "ppv_message.json: proof.relay_sha missing",
        "ppv_message.json: proof.budget_running_total_cents outside the $30 cap"]
    _seed(d, "ppv_message.json", _sample(proof={"date": "2026-01-15", "relay_sha": "0000000000",
                                                "budget_running_total_cents": 1098}))
    assert gate_failures(frozenset({"ppv_message"}), ALL, d, _recipe()) == [
        "ppv_message.json: receipt.fan_charged_cents over proof.budget_running_total_cents"]


def case_receipt_fixtures_together_stay_under_the_cap():
    d = _tmp("sum")
    _seed(d, "ppv_message.json", _sample())
    _seed(d, "tip.json", _sample(_TIP))
    assert gate_failures(frozenset(), ALL, d, _recipe()) == []
    _seed(d, "ppv_post.json", _sample({"source": "post", "messageUuid": None, "postUuid": _uuid(0x4, 0x86)}))
    assert gate_failures(frozenset(), ALL, d, _recipe()) == ["receipts: fan charges sum to 3297 cents, over the $30 cap"]
    assert gate_failures(frozenset({"ppv_post"}), ALL, d, _recipe())[0].startswith("receipts: fan charges sum")


def case_a_receipt_fixture_pins_its_row_shape():
    d = _tmp("shape")
    other = _sample(_TIP | {"tipContext": "message"})
    _seed(d, "tip.json", other | {"shape": {"source": "tip", "tipContext": None, "experienceUuid": None}})
    assert gate_failures(frozenset({"tip"}), ALL, d, _recipe()) == [
        "tip.json: shape must pin the row's source, tipContext and experienceUuid"]
    _seed(d, "tip.json", {k: v for k, v in other.items() if k != "shape"})
    assert gate_failures(frozenset({"tip"}), ALL, d, _recipe()) == [
        "tip.json: shape must pin the row's source, tipContext and experienceUuid"]
    _seed(d, "tip.json", other)
    assert gate_failures(frozenset({"tip"}), ALL, d, _recipe()) == []


_POST = {"source": "post", "messageUuid": None, "postUuid": _uuid(0x4, 0x86)}
_POST_TIP = _TIP | {"tipContext": "post", "postUuid": _uuid(0x4, 0x86)}
_OWNERSHIP = "ppv_post.json: joins only with ownership rows stamped (0 < context.ownership_rows_stamped <= post_media_count)"


def case_ppv_post_joins_only_with_ownership_rows_stamped_for_its_post():
    d = _tmp("post")
    for context in (None, {}, {"post_media_count": 2, "ownership_rows_stamped": 0},
                    {"post_media_count": 2, "ownership_rows_stamped": 3}, {"post_media_count": 0, "ownership_rows_stamped": 0},
                    {"post_media_count": 2, "ownership_rows_stamped": True}, {"post_media_count": "2", "ownership_rows_stamped": 1}):
        _seed(d, "ppv_post.json", _sample(_POST) | ({} if context is None else {"context": context}))
        assert gate_failures(frozenset({"ppv_post"}), ALL, d, _recipe()) == [_OWNERSHIP], context
    _seed(d, "ppv_post.json", _sample(_POST, context={"post_media_count": 2, "ownership_rows_stamped": 1}))
    assert gate_failures(frozenset({"ppv_post"}), ALL, d, _recipe()) == []


def case_ppv_post_joins_only_on_a_row_naming_its_post():
    d = _tmp("post-uuid")
    ctx = {"post_media_count": 2, "ownership_rows_stamped": 2}
    for post in (None, "", "post-1", 42, _uuid(0x4, 0x86) + "x"):
        _seed(d, "ppv_post.json", _sample(_POST | {"postUuid": post}, context=ctx))
        assert (got := gate_failures(frozenset({"ppv_post"}), ALL, d, _recipe())) == [
            "ppv_post.json: a post unlock row needs the post's postUuid"], (post, got)


def case_tip_post_joins_only_on_a_tip_whose_context_reads_post():
    d = _tmp("post-tip")
    for ctx in (None, "message", "profile"):
        _seed(d, "tip_post.json", _sample(_POST_TIP | {"tipContext": ctx}))
        assert gate_failures(frozenset({"tip_post"}), ALL, d, _recipe()) == [
            "tip_post.json: its earnings row maps to tip, not tip_post"], ctx
    _seed(d, "tip_post.json", _sample(_POST_TIP))
    assert gate_failures(frozenset({"tip_post"}), ALL, d, _recipe()) == []


async def case_post_kinds_join_the_shipped_set_once_their_fixtures_pass():
    d = _tmp("post-set")
    for path in _fixtures(RECEIPTS):
        _seed(d, path.name, json.loads(path.read_text()))
    small = {"fan_charged_cents": 600, "creator_gross_cents": 500, "creator_net_cents": 400}
    for name, earning, extra in (("ppv_post.json", _POST, {"context": {"post_media_count": 2, "ownership_rows_stamped": 2}}),
                                 ("tip_post.json", _POST_TIP, {})):
        _seed(d, name, _sample(earning | {"gross": 500, "net": 400, "total": 600}, receipt=small,
                               proof={"date": "2026-01-15", "relay_sha": "0000000000",
                                      "budget_running_total_cents": 1200}, **extra))
    widened = fanvue_revenue.BANKING_SOURCES | {"ppv_post", "tip_post"}
    assert gate_failures(widened, FANVUE.lacks, d, RECIPE.read_text()) == []
    for path in _fixtures(d):
        assert (got := await receipt_failures(path)) == [], (path.name, got)


def case_open_kinds_refuse_each_money_fact_while_its_lack_is_set():
    gated = {f: lack for f, lack in smart_list_rules._RULE_LACKS.items() if lack in LACK_RECORDS}
    assert gated
    for field, lack in gated.items():
        rules = {"rules": [{"field": field, "op": ">", "value": 1}]}
        assert smart_list_rules.rules_refusal(dataclasses.replace(FANVUE, lacks=ALL), rules) == lack_reason(lack), field
        assert smart_list_rules.rules_refusal(dataclasses.replace(FANVUE, lacks=ALL - {lack}), rules) is None, field


async def case_the_docs_sample_receipt_banks_through_dispatch():
    path = _seed(_tmp("docs"), "ppv_message.json", _sample())
    assert await receipt_failures(path) == []


async def case_a_fixture_whose_gross_differs_from_its_receipt_fails_the_receipt_test():
    path = _seed(_tmp("gross"), "ppv_message.json", _sample({"gross": 1000}))
    assert await receipt_failures(path) == ["ppv_message.json: amount_cents 1000 != receipt 999"]
    path = _seed(_tmp("net"), "ppv_message.json", _sample({"net": 800}))
    assert await receipt_failures(path) == ["ppv_message.json: net_cents 800 != receipt 799"]
    path = _seed(_tmp("total"), "ppv_message.json", _sample({"total": 1100}))
    assert await receipt_failures(path) == ["ppv_message.json: total 1100 != receipt 1099"]
    path = _seed(_tmp("usd"), "ppv_message.json", _sample({"currency": "EUR"}))
    assert await receipt_failures(path) == [], "the row's currency is informational; amounts are USD cents"


async def case_a_chat_ppv_receipt_whose_amounts_collapse_fails_the_receipt_test():
    flat = {"fan_charged_cents": 999, "creator_gross_cents": 999, "creator_net_cents": 799}
    path = _seed(_tmp("flat"), "ppv_message.json", _sample({"total": 999}, receipt=flat))
    assert await receipt_failures(path) == ["ppv_message.json: chat PPV gross, net and total must all differ"]
    path = _seed(_tmp("tip"), "tip.json", _sample(_TIP | {"total": 999}, receipt=flat))
    assert await receipt_failures(path) == []


async def case_a_sale_banked_to_another_fan_fails_the_receipt_test():
    path = _seed(_tmp("buyer"), "ppv_message.json", _sample())
    real = fanvue_revenue.fanvue_ids.to_alias
    fanvue_revenue.fanvue_ids.to_alias = lambda account, kind, value: real(account, kind, _uuid(0x7, 0x86))
    try:
        got = await receipt_failures(path)
    finally:
        fanvue_revenue.fanvue_ids.to_alias = real
    assert len(got) == 2 and got[0].startswith("ppv_message.json: fan_id ") and got[1] == (
        "ppv_message.json: no buyer alias"), got


async def case_an_unbanked_fixture_row_fails_the_receipt_test():
    path = _seed(_tmp("unbanked"), "ppv_message.json", _sample({"user": None}))
    got = await receipt_failures(path)
    assert len(got) == 1 and got[0].startswith("ppv_message.json: banked 0 rows, want 1"), got


async def _shifted(real, *a, **k) -> list[int]:
    return [m + 1000 for m in await real(*a, **k)]


async def case_a_post_unlock_receipt_banks_and_stamps_every_media_of_its_post():
    ctx = {"post_media_count": 2, "ownership_rows_stamped": 2}
    path = _seed(_tmp("post-ok"), "ppv_post.json", _sample(_POST, context=ctx))
    assert (got := await receipt_failures(path)) == [], got
    path = _seed(_tmp("post-none"), "ppv_post.json", _sample(_POST | {"postUuid": None}, context=ctx))
    assert (got := await receipt_failures(path)) == ["ppv_post.json: buyer owns 0 media, 0 of its post's 0"], got
    path = _seed(_tmp("post-wrong"), "ppv_post.json", _sample(_POST, context=ctx))
    real = ownership.media_for_post
    ownership.media_for_post = lambda *a, **k: _shifted(real, *a, **k)
    try:
        got = await receipt_failures(path)
    finally:
        ownership.media_for_post = real
    assert got == ["ppv_post.json: buyer owns 2 media, 0 of its post's 2"], got
    path = _seed(_tmp("post-tip"), "tip_post.json", _sample(_POST_TIP))
    assert (got := await receipt_failures(path)) == [], got


_harness.run()
