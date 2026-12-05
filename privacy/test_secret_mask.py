from __future__ import annotations

import base64
import json
import sys

from secret_mask import mask, mask_data, mask_text


def _b64(obj: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")


JWT = f"{_b64({'alg': 'HS256'})}.{_b64({'uid': 12345678})}.fixture-signature-xyz"
JWE = f"{_b64({'alg': 'dir', 'enc': 'A256GCM'})}..iv-part.cipher-part.tag-part"

CASES = [
    ("plain", "privacy.com.br signed in as account 28063551", "privacy.com.br signed in as account 28063551"),
    ("bare jwt", f"got {JWT} back", "got eyJh*** back"),
    ("bare jwe", f"cookie value {JWE}", "cookie value eyJh***"),
    ("bearer", f"Authorization: Bearer {JWT}", "Authorization: Bearer eyJh***"),
    ("bearer opaque", "Authorization: bearer abcdef123456", "Authorization: bearer abcd***"),
    ("cookie header", f"Cookie: privacy_jwt={JWE}; cf_clearance=zzzzzz", "Cookie: privacy_jwt=eyJh***; cf_clearance=zzzz***"),
    ("set-cookie", "Set-Cookie: sid=opaque-session; Path=/", "Set-Cookie: sid=opaq***; Path=/***"),
    ("json cookie", '{"Cookie": "sid=opaque-session"}', '{"Cookie": "sid=opaq***"}'),
    ("quoted cookie value", 'Cookie: sid="opaque-session"; b=x', 'Cookie: sid=opaq***; b=x***'),
    ("json quoted cookie", '{"Cookie": "sid=\\"opaque-session\\"; b=2"}', '{"Cookie": "sid=opaq***; b=2***"}'),
    ("single-quoted token", "{'token': 'opaque-token-123'}", "{'token': 'opaq***'}"),
    ("id_token query", "https://x.test/cb?id_token=opaque123&state=1", "https://x.test/cb?id_token=opaq***&state=1"),
    ("url path is not a field", "GET /auth/identity/refresh-token: HTTP 401", "GET /auth/identity/refresh-token: HTTP 401"),
    ("jwt cookie pair", f"privacy_jwt={JWE}&x=1", "privacy_jwt=eyJh***&x=1"),
    ("json token", json.dumps({"platform": "privacy", "token": "opaque-token-123"}),
     '{"platform": "privacy", "token": "opaq***"}'),
    ("refresh_token", "refresh_token=r1r2r3r4r5", "refresh_token=r1r2***"),
    ("idempotent", "Bearer eyJh*** and token=abcd***", "Bearer eyJh*** and token=abcd***"),
    ("none", None, ""),
]


def linear_on_dotless_eyj(fails: list[str]) -> None:
    import time
    t = time.perf_counter()
    mask_text("eyJ" * 20000)
    mask_text("Cookie: " + "a" * 40000)
    if time.perf_counter() - t > 1.0:
        fails.append("long eyJ or cookie input is not linear")


def data_masks_before_serializing(fails: list[str]) -> None:
    obj = {"url": "https://x.test/?token=abc\\def", "argv": ["fill", f"Bearer {JWT}"], "n": 3}
    got = mask_data(obj)
    want = {"url": "https://x.test/?token=abc\\***", "argv": ["fill", "Bearer eyJh***"], "n": 3}
    if got != want:
        fails.append(f"mask_data: got {got!r}")
    json.loads(json.dumps(got))
    keyed = mask_data({"token": "opaque-token", "Cookie": "sid=opaque-session", "headers": {"Authorization": "x" * 9}})
    if keyed != {"token": "opaq***", "Cookie": "sid=opaq***", "headers": {"Authorization": "xxxx***"}}:
        fails.append(f"mask_data by key: got {keyed!r}")


def main() -> int:
    fails: list[str] = []
    for name, given, want in CASES:
        got = mask_text(given)
        if got != want:
            fails.append(f"{name}: got {got!r}, want {want!r}")
        if mask_text(got) != got:
            fails.append(f"{name}: not idempotent")
        if given and (JWT in got or JWE in got):
            fails.append(f"{name}: raw token survived")
    for given, want in ((JWT, "eyJh***"), ("ab", "ab***"), ("", ""), (None, "")):
        if mask(given) != want:
            fails.append(f"mask({given!r}) = {mask(given)!r}, want {want!r}")
    linear_on_dotless_eyj(fails)
    data_masks_before_serializing(fails)
    for f in fails:
        print(f"  FAIL {f}", file=sys.stderr)
    if fails:
        print(f"{len(fails)} check(s) failed", file=sys.stderr)
        return 1
    print("all secret mask checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
