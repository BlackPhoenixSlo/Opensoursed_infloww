from __future__ import annotations

import collections
import json
import sys


def load(path: str) -> tuple[dict, int]:
    rep = json.load(open(path))
    got: dict[tuple, list[float]] = collections.defaultdict(list)
    for t, aid, fan, body, price in rep["sends"]:
        if not body.startswith("probe "):
            got[(aid, fan, body, price)].append(t)
    twice = sum(b - a < 5 for ts in got.values() for a, b in zip(sorted(ts), sorted(ts)[1:]))
    return got, twice


def compare(a: dict, b: dict, window_s: float) -> dict:
    fans_a, fans_b = ({k[:2] for k in x} for x in (a, b))
    shifts = [abs(x - y) for k in a.keys() & b.keys() for x, y in zip(sorted(a[k]), sorted(b[k]))]
    na, nb = (sum(map(len, x.values())) for x in (a, b))
    return {"sends": [na, nb], "fans": [len(fans_a), len(fans_b)], "fans_both": len(fans_a & fans_b),
            "same_message_same_fan": len(shifts), f"within_{window_s:.0f}s": sum(s <= window_s for s in shifts),
            "only_a": na - len(shifts), "only_b": nb - len(shifts)}


if __name__ == "__main__":
    runs = [load(p) for p in sys.argv[1:]]
    for path, (got, twice) in zip(sys.argv[1:], runs):
        print(f"{path}: {sum(map(len, got.values()))} sends, same text to the same fan within 5 s: {twice}")
    for path, (got, _) in list(zip(sys.argv[1:], runs))[1:]:
        print(sys.argv[1], "vs", path, json.dumps(compare(runs[0][0], got, 60)))
