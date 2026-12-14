from __future__ import annotations

import logging
import random
from typing import AbstractSet, Callable

import proxies
from proxy_group import failover_group

log = logging.getLogger(__name__)


def failover_pool(label: str, *, bad: set[str], geo: proxies.Geo, verify: proxies.Verify,
                  deactivated: frozenset[str], hold: Callable[[], bool] = lambda: False,
                  braked: frozenset[str] = frozenset(), avoid: AbstractSet[str] = frozenset(),
                  keep: Callable[[str, str], bool] = lambda _aid, _to: True,
                  speed: proxies.Speed = lambda _p: None, rng: random.Random | None = None,
                  sent: dict | None = None) -> dict[str, str] | None:
    rng = rng or random
    data = proxies.load()
    source = proxies.by_label(data, label)
    if sent is not None and not proxies.same_endpoint(source, sent):
        return None
    movers = [aid for aid in proxies.ids_on(source) if aid not in braked] if source else []
    if not movers:
        return None
    skip = set(bad) | {label}
    healthy = [p for p in failover_group(data, source) if p.get("label") not in skip]
    checked: dict[str, bool] = {}
    plan: dict[str, str] = {}
    probed: dict[str, dict] = {}
    for aid in movers:
        candidates = proxies.available_targets(data, healthy, aid)
        target = proxies.pick_answering(candidates, data, aid, rng, avoid=avoid, like=source, geo=geo, verify=verify,
                                        checked=checked, deactivated=deactivated, first_tier=proxies.tier(source),
                                        speed=speed)
        if target is None:
            log.warning("proxy_failover_no_target label=%s account=%s", label, aid)
            continue
        plan[aid] = target["label"]
        probed[target["label"]] = target
        target["assigned_account_ids"] = proxies.ids_on(target) + [aid]
    if not plan:
        return {}
    return proxies.commit_failover(source, plan, probed, hold=hold, keep=keep)
