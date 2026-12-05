from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote, quote_plus

HERE = Path(__file__).resolve().parent
GUARD = HERE / "fixture_guard.py"
TMP_DIR = tempfile.TemporaryDirectory()
TMP = Path(TMP_DIR.name)

CREATOR = "synthcreator_qz"
FAN = "fan.synthetic@example.test"
CPF = "123.456.789-09"
PHONE = "+55 11 98765-4321"
NAME = "Joãozinho Sintético"
IDENTITY = {"creator": CREATOR, "fan": FAN, "other": [CPF, PHONE, NAME]}


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def slashed(raw: str, every: int) -> str:
    return "/".join(raw[i:i + every] for i in range(0, len(raw), every))


JWT = ".".join([b64url(b'{"alg":"HS256","typ":"JWT"}'),
                b64url(b'{"sub":"synthetic-subject","iat":1}'),
                b64url(b"synthetic-signature-bytes-000")])
JWT_SHORT = b64url(b'{"alg":"none"}') + "." + b64url(b"{}") + "."
HEX = "".join("0123456789abcdef"[i % 16] for i in range(7, 47))
HEX_LETTERS = "abcdef" * 6
B64 = base64.b64encode(bytes(range(40, 100))).decode()
B64_SLASHED = slashed(base64.b64encode(hashlib.sha256(b"synthetic").digest()).decode().rstrip("="), 11)
BEARER = "Bearer " + "SyntheticOpaque0token7"
BEARER_SHORT = "Bearer " + "x7Kp2Qa"
ACCESS = base64.b64encode(hashlib.sha256(b"synthetic-access").digest()[:24]).decode()

SECRETS = [CREATOR, FAN, CPF, PHONE, NAME, JWT, JWT_SHORT, HEX, HEX_LETTERS, B64, B64_SLASHED,
           BEARER, BEARER_SHORT, "12345678909", "5511987654321", "SyntheticOpaque0token7",
           "x7Kp2Qa", quote_plus(NAME), ACCESS, "abcdef", "c3ludGg6c2VjcmV0", "Zm9vYmFyYmF6cXV4MTIzNDU2",
           "123e4567-e89b-12d3-a456-426614174000"]
KINDS = ("name", "identity", "jwt", "bearer", "keyed", "cookie", "signed", "hex", "base64")


def check(cond, label, fails):
    if not cond:
        fails.append(label)


def write(name: str, text: str) -> Path:
    p = TMP / name
    p.write_text(text, encoding="utf-8")
    return p


IDENT = write("identity.json", json.dumps(IDENTITY))


def guard(*files: Path, identity: Path = IDENT):
    p = subprocess.run([sys.executable, str(GUARD), "--identity", str(identity), *map(str, files)],
                       capture_output=True, text=True, timeout=60)
    return p.returncode, p.stdout + p.stderr


def leaks(out: str) -> list[str]:
    return [s for s in SECRETS if s.lower() in out.lower()]


def counts(out: str, f: Path) -> dict[str, int]:
    line = next((ln for ln in out.splitlines() if ln.startswith(f"{f}: ")), "")
    found = dict(re.findall(r"(\w+)=(\d+)", line))
    return {k: int(found[k]) for k in KINDS if k in found}


def zero(**hit) -> dict[str, int]:
    return {k: hit.get(k, 0) for k in KINDS}


def each_value_caught(fails):
    cases = [
        ("creator", f'{{"username": "{CREATOR}"}}', zero(identity=1)),
        ("creator upper", f"handle {CREATOR.upper()} here", zero(identity=1)),
        ("fan", f"email: {FAN}", zero(identity=1)),
        ("fan url-encoded", "q=fan.synthetic%40example.test", zero(identity=1)),
        ("cpf", f"cpf {CPF}", zero(identity=1)),
        ("cpf digits", "doc 12345678909 end", zero(identity=1)),
        ("phone", f"tel {PHONE}", zero(identity=1)),
        ("phone digits", "tel 5511987654321", zero(identity=1)),
        ("name", f"hi {NAME}", zero(identity=1)),
        ("name json-escaped", json.dumps({"n": NAME}), zero(identity=1)),
        ("name form-encoded", f"n={quote_plus(NAME)}&x=1", zero(identity=1)),
        ("jwt", f'{{"token": "{JWT}"}}', zero(jwt=1)),
        ("jwt short claims", f"t={JWT_SHORT}", zero(jwt=1)),
        ("bearer", f"Authorization: {BEARER}", zero(bearer=1)),
        ("bearer short", f"Authorization: {BEARER_SHORT}", zero(bearer=1)),
        ("bearer lowercase in header", "Authorization: Bearer abcdef", zero(bearer=1)),
        ("bearer lowercase in json header", '{"authorization": "Bearer abcdef"}', zero(bearer=1)),
        ("access_token 32 chars", f'{{"access_token": "{ACCESS}"}}', zero(keyed=1)),
        ("cookie header", "Cookie: sess=Q2xlYW5TeW50aGV0aWM", zero(keyed=1)),
        ("basic auth", "Authorization: Basic c3ludGg6c2VjcmV0", zero(bearer=1)),
        ("session cookie after short cookie", "Cookie: locale=pt-BR; sid=123e4567-e89b-12d3-a456-426614174000",
         zero(cookie=1)),
        ("signed media url", "https://cdn.example.test/m.jpg?Expires=1700000000&KeyName=k1&Signature=Zm9vYmFyYmF6cXV4MTIzNDU2",
         zero(signed=1)),
        ("percent-encoded base64", '"blob": "' + quote(B64, safe="") + '"', zero(base64=1)),
        ("hex", f"sig={HEX}", zero(hex=1)),
        ("hex letters only", f"sig={HEX_LETTERS}", zero(hex=1)),
        ("base64", f'"blob": "{B64}"', zero(base64=1)),
        ("base64 with slashes", f'"blob": "{B64_SLASHED}"', zero(base64=1)),
    ]
    for i, (label, text, want) in enumerate(cases):
        f = write(f"hit{i}.txt", text)
        rc, out = guard(f)
        check(rc == 1, f"{label}: exit 1, got {rc}", fails)
        check(counts(out, f) == want, f"{label}: counts {counts(out, f)} != {want}", fails)
        check(not leaks(out), f"{label}: output leaks {leaks(out)}", fails)


def counts_per_file(fails):
    a = write("a.json", json.dumps({"u": CREATOR, "f": FAN, "again": CREATOR}))
    b = write("b.json", json.dumps({"id": "u1", "name": "Synthetic Person"}))
    rc, out = guard(a, b)
    check(rc == 1, f"mixed: exit 1, got {rc}", fails)
    check(counts(out, a) == zero(identity=3), f"mixed: a counts {counts(out, a)}", fails)
    check(counts(out, b) == zero(), f"mixed: b counts {counts(out, b)}", fails)
    check(not leaks(out), f"mixed: output leaks {leaks(out)}", fails)


def credential_in_file_name(fails):
    f = write(f"cap-{JWT}.json", json.dumps({"id": "u1"}))
    rc, out = guard(f)
    check(rc == 1, f"jwt name: exit 1, got {rc}", fails)
    check(JWT not in out, "jwt name: credential in a path is not printed", fails)
    check(any("name=1" in ln for ln in out.splitlines()), f"jwt name: counted {out!r}", fails)
    rc, out = guard(TMP / f"gone-{JWT}.json")
    check(rc == 2 and JWT not in out, f"jwt name unreadable: exit 2, not printed {out!r}", fails)


def identity_in_file_name(fails):
    f = write(f"{CREATOR}-chat.json", json.dumps({"id": "u1"}))
    rc, out = guard(f)
    check(rc == 1, f"name: exit 1, got {rc}", fails)
    check(CREATOR not in out, "name: identity value in a path is not printed", fails)
    check(any("name=1" in ln for ln in out.splitlines()), f"name: counted {out!r}", fails)


def clean_exits_zero(fails):
    cases = [
        ("api path key", json.dumps({
            "responses": {"GET /api/v2/AccountMedia/1000001/thumbnails/Preview2024/list?limit=20&offset=0":
                          [{"id": "1000001", "username": "synthetic_user",
                            "createdAt": 1700000000, "hash": "abc123"}]}})),
        ("bearer prose", "| me | Bearer required | header | evidence | proven |\nBearer optional here"),
        ("bearer placeholder", "Authorization: Bearer <token>; Token location: header (Bearer)"),
        ("long camel identifier", "field someVeryLongCamelCaseFieldNameForSynthetic2024Tests"),
        ("numeric ids and uuid", "id 123456789012345678 uuid 123e4567-e89b-12d3-a456-426614174000"),
        ("timestamps", "2024-01-01T00:00:00.000Z 1700000000123"),
        ("bearer prose lowercase", "the client sends Bearer abcdef style tokens"),
        ("basic prose", "Basic setup, Basic authentication is not used"),
        ("short cookies and url params", "Cookie: locale=pt-BR; theme=light\n/api/feed?sig=1&token=abc&page=2"),
        ("short or id-like keyed values", '{"token": "short", "authorId": "123456789012345678", "session": "s1"}'),
    ]
    for i, (label, text) in enumerate(cases):
        f = write(f"clean{i}.txt", text)
        rc, out = guard(f)
        check(rc == 0, f"clean {label}: exit 0, got {rc}: {out!r}", fails)
        check(counts(out, f) == zero(), f"clean {label}: counts {counts(out, f)}", fails)


def bad_identity_fails_closed(fails):
    clean = write("clean2.txt", "nothing here")
    missing = TMP / "no-such-identity.json"
    rc, _ = guard(clean, identity=missing)
    check(rc not in (0, 1), f"missing identity: error exit, got {rc}", fails)
    bad = write("bad-identity.json", json.dumps({"creator": CREATOR}))
    rc, out = guard(clean, identity=bad)
    check(rc not in (0, 1), f"incomplete identity: error exit, got {rc}", fails)
    check(not leaks(out), f"incomplete identity: output leaks {leaks(out)}", fails)
    rc, _ = guard(TMP / "no-such-file.json")
    check(rc not in (0, 1), f"missing scanned file: error exit, got {rc}", fails)


def main() -> int:
    fails: list[str] = []
    each_value_caught(fails)
    counts_per_file(fails)
    identity_in_file_name(fails)
    credential_in_file_name(fails)
    clean_exits_zero(fails)
    bad_identity_fails_closed(fails)
    for f in fails:
        print(f"  FAIL {f}", file=sys.stderr)
    if fails:
        print(f"{len(fails)} check(s) failed", file=sys.stderr)
        return 1
    print("all fixture guard checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
