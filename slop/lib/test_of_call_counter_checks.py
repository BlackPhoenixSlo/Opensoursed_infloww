from collections import Counter

import pytest

from slop.lib.cli import SCEN, load
from slop.lib.client import Recorder

scenario = load(next(SCEN.glob("*-of-call-counter.py")))


@pytest.mark.parametrize("statuses, timeouts, ok", [
    ([200, 503], 1, True),
    ([200, 429], 0, False),
    ([200, 302], 0, False),
    ([200, 503], 0, False),
    ([503], 1, False),
    ([200, 599], 0, False),
])
def test_gated_reads_paced(statuses, timeouts, ok):
    rec = Recorder()
    for status in statuses:
        rec.add("GET /api/of/v2/payouts/transactions", status, 1)
    assert scenario.gated_reads_paced(rec, Counter({(503, "timeout"): timeouts})) is ok
