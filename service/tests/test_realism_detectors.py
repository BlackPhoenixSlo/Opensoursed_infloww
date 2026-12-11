from __future__ import annotations

import _harness
import os

from db.engine import get_session
from db.models import Account, AccountAiConfig
from automations._common import (
    load_style_flags, load_typo_flags, load_nonnative_flags, load_spacing_flags,
    STYLE_AUTOMATIONS, _STYLE_FORCE_OFF_ENV,
)

_harness.bootstrap()


async def _seed(aid: str, raw):
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))
        s.add(AccountAiConfig(account_id=aid, style_config_json=raw))


async def case_tristate_absent_key_defaults():
    await _seed("tri_empty", "{}")
    await _seed("tri_null", None)
    await _seed("tri_garbage", "{not json")
    for aid in ("tri_missing_row", "tri_empty", "tri_null", "tri_garbage"):
        for loader in (load_style_flags, load_typo_flags, load_nonnative_flags,
                       load_spacing_flags):
            flags = await loader(aid)
            for k in STYLE_AUTOMATIONS:
                assert flags[k] is (k == "autoreply"), (loader.__name__, aid, k, flags)


async def case_tristate_explicit_false_stays_off():
    await _seed("tri_off", '{"autoreply": false}')
    await _seed("tri_typo_off", '{"typos_autoreply": false}')
    await _seed("tri_nn_off", '{"nonnative_autoreply": false}')
    await _seed("tri_ofchat_on", '{"welcome_chatter_for_info": true}')

    assert (await load_style_flags("tri_off"))["autoreply"] is False
    assert (await load_typo_flags("tri_typo_off"))["autoreply"] is False
    assert (await load_nonnative_flags("tri_nn_off"))["autoreply"] is False
    on = await load_style_flags("tri_ofchat_on")
    assert on["welcome_chatter_for_info"] is True and on["autoreply"] is True, on


async def case_style_force_off_kills_everything():
    await _seed("tri_all_on", '{"autoreply": true, "typos_autoreply": true, '
                              '"nonnative_autoreply": true, "welcome_chatter_for_info": true}')
    os.environ[_STYLE_FORCE_OFF_ENV] = "1"
    try:
        for loader in (load_style_flags, load_typo_flags, load_nonnative_flags):
            flags = await loader("tri_all_on")
            assert flags == {k: False for k in STYLE_AUTOMATIONS}, (loader.__name__, flags)
            assert (await loader("tri_missing_row2")) == {k: False for k in STYLE_AUTOMATIONS}
    finally:
        os.environ.pop(_STYLE_FORCE_OFF_ENV, None)
    assert (await load_style_flags("tri_all_on"))["autoreply"] is True


if __name__ == "__main__":
    _harness.run(
        case_tristate_absent_key_defaults,
        case_tristate_explicit_false_stays_off,
        case_style_force_off_kills_everything,
    )
