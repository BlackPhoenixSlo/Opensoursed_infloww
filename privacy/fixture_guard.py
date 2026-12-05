#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote, quote_plus, unquote_plus

SEP = r"[\s.\-()/+]*"


def _bearer_token(m: re.Match) -> bool:
    tok = m.group(1)
    if re.search(r"authorization[\"']?\s*[:=]\s*[\"']?$", m.string[max(0, m.start() - 40):m.start()], re.I):
        return True
    return bool(re.search(r"\d", tok) or len(tok) >= 20
                or (re.search(r"[a-z]", tok) and re.search(r"[A-Z]", tok[1:])))


def _cookie_pair(m: re.Match) -> bool:
    return any(len(v) >= 16 for v in re.findall(r"=([^;\s\"']+)", m.group(1)))


def _random_run(m: re.Match) -> bool:
    run = m.group().rstrip("=").replace("/", "")
    if not (re.search(r"[A-Z]", run) and re.search(r"[a-z]", run)):
        return False
    words = re.findall(r"[A-Z]?[a-z]+|[A-Z]+|\d+", run)
    return len(re.sub(r"[+_-]", "", run)) <= 3.5 * len(words)


SHAPES = [
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*"), None),
    ("bearer", re.compile(r"(?:bearer|basic)\s+([A-Za-z0-9._~+/=-]{6,})", re.I), _bearer_token),
    ("keyed", re.compile(r"(?<![\w-])[\"']?(?:(?:access|refresh|id|auth)_?token|session_?(?:id|token)?|client_?secret"
                         r"|token|secret|auth|password|passwd|set-cookie|cookie)[\"']?\s*[:=]\s*[\"']?"
                         r"[^\s\"',;&]{16,}", re.I), None),
    ("cookie", re.compile(r"(?:set-)?cookie[\"']?\s*[:=]\s*[\"']?([^\n\"']+)", re.I), _cookie_pair),
    ("signed", re.compile(r"[?&](?:x-amz-signature|x-goog-signature|signature|sig|policy|key-pair-id|hmac|token)"
                          r"=[^&\s\"'#]{16,}", re.I), None),
    ("hex", re.compile(r"(?<![0-9A-Za-z])[0-9A-Fa-f]{32,}(?![0-9A-Za-z])"), None),
    ("base64", re.compile(r"(?<![A-Za-z0-9+/_-])[A-Za-z0-9+/_-]{40,}={0,2}"), _random_run),
]


class IdentityError(Exception):
    pass


def load_identity(path: Path) -> list[str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise IdentityError(f"cannot read identity file ({type(e).__name__})") from None
    if not isinstance(data, dict) or not all(k in data for k in ("creator", "fan", "other")):
        raise IdentityError("identity file needs keys creator, fan, other")
    other = data["other"]
    if not isinstance(other, list):
        raise IdentityError("identity 'other' must be a list")
    values = [data["creator"], data["fan"], *other]
    if not all(isinstance(v, str) and v.strip() for v in values):
        raise IdentityError("identity values must be non-empty strings")
    return values


def identity_pattern(values: list[str]) -> re.Pattern:
    alts: set[str] = set()
    for v in values:
        for form in (v, json.dumps(v)[1:-1], quote(v, safe=""), quote_plus(v, safe="")):
            alts.add(re.escape(form))
        digits = re.sub(r"\D", "", v)
        if len(digits) >= 8 and not re.search(r"[^\d\s.\-()/+]", v):
            alts.add(SEP.join(digits))
    return re.compile("|".join(sorted(alts, key=len, reverse=True)), re.I)


def scan(text: str, ident: re.Pattern, repl: str = " ") -> tuple[str, dict[str, int]]:
    text, n = ident.subn(repl, text)
    counts = {"identity": n}
    for name, pat, keep in SHAPES:
        n = 0

        def mask(m: re.Match) -> str:
            nonlocal n
            if keep and not keep(m):
                return m.group()
            n += 1
            return repl

        text = pat.sub(mask, text)
        counts[name] = n
    return text, counts


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--identity", type=Path, required=True)
    ap.add_argument("files", nargs="+", type=Path)
    a = ap.parse_args(argv)
    try:
        ident = identity_pattern(load_identity(a.identity))
    except IdentityError as e:
        print(f"fixture_guard: {e}", file=sys.stderr)
        return 2
    hits = errors = 0
    for f in a.files:
        parent, named = ident.subn("[redacted]", str(f.parent))
        base, found = scan(f.name, ident, "[redacted]")
        shown, named = Path(parent) / base, named + sum(found.values())
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            print(f"{shown}: unreadable ({type(e).__name__})")
            errors += 1
            continue
        raw, decoded = scan(text, ident)[1], scan(unquote_plus(text), ident)[1]
        counts = {"name": named, **{k: max(raw[k], decoded[k]) for k in raw}}
        hits += sum(counts.values())
        print(f"{shown}: " + " ".join(f"{k}={v}" for k, v in counts.items()))
    if errors:
        return 2
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
