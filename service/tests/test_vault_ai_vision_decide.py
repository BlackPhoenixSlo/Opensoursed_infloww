#!/usr/bin/env python3
from __future__ import annotations

import _harness  # MUST be first: binds temp DB

import json  # noqa: E402
from datetime import datetime  # noqa: E402

from sqlalchemy import create_engine, insert, select  # noqa: E402

import vault_ai_vision_decide as d  # noqa: E402
import vault_describe_jev  # noqa: E402
from db.models import VaultItem  # noqa: E402

N = datetime(2026, 10, 30, 12, 0, 0)
FIXABLE = ("clothing_state", "vulva_vis", "acts")


def _table(rows, fn) -> None:
    bad = [f"{rid}: {got!r} != {want!r}" for rid, args, want in rows if (got := fn(*args)) != want]
    assert not bad, "\n  " + "\n  ".join(bad)


def case_frames_for_duration_table():
    _table([
        ("None", (None,), 6), ("0s", (0,), 6), ("29s", (29,), 6), ("30s", (30,), 9),
        ("179s", (179,), 9), ("180s", (180,), d._FRAME_LADDER_MAX), ("17min", (1020,), 12),
    ], d._frames_for_duration)


def case_parse_describe_table():
    _table([
        ("None", (None,), {}), ("no braces", ("I can't help",), {}),
        ("fenced json", ('```json\n{"description": "x", "tags": ["a"]}\n```',),
         {"description": "x", "tags": ["a"]}),
        ("broken json", ('{"description": ',), {}),
    ], d._parse_describe)


def case_next_attempt_table():
    _table([
        ("30b answered: done", ("qwen3-vl-30b", False), None),
        ("30b refused: escalate to 235b", ("qwen3-vl-30b", True), "qwen3-vl-235b"),
        ("235b refused: stop (once)", ("qwen3-vl-235b", True), None),
        ("235b answered: done", ("qwen3-vl-235b", False), None),
        ("GLM answered: done", ("glm-5.3-flashx-openrouter", False), None),
        ("GLM blocked: Nemotron", ("glm-5.3-flashx-openrouter", True), "nemotron-3.5-super-vl-openrouter"),
        ("Nemotron blocked: 235b", ("nemotron-3.5-super-vl-openrouter", True), "qwen3-vl-235b"),
    ], d.next_attempt)
    assert d.DESCRIBE_CHAIN == ("glm-5.3-flashx-openrouter", "nemotron-3.5-super-vl-openrouter", "qwen3-vl-235b")
    assert d.chain_from(d.REFRESH_MODEL) == ("grok-4.7-vision-openrouter", "glm-5.3-flashx-openrouter")
    assert d.chain_from("qwen3-vl-30b") == ("qwen3-vl-30b", "qwen3-vl-235b")


def case_keyless_keeps_30b_first_table():
    G, N, Q, K, R = (*d.DESCRIBE_CHAIN, d.KEYLESS_FIRST, d.REFRESH_MODEL)
    _table([
        ("no OpenRouter key: 30b then 235b, OpenRouter never asked", (G, True), (K, Q)),
        ("no OpenRouter key from Nemotron: same", (N, True), (K, Q)),
        ("key on file (even a rejected one): GLM chain, no 30b", (G, False), (G, N, Q)),
        ("235b pick stays alone", (Q, True), (Q,)),
        ("30b pick: one escalation", (K, False), (K, Q)),
        ("refresh is OpenRouter only", (R, True), (R, G)),
    ], d.chain_from)
    _table([
        ("30b is old where OpenRouter has a key", ("qwen3-vl-30b", False), False),
        ("30b is current without an OpenRouter key", ("qwen3-vl-30b", True), True),
        ("chain model", ("glm-5.3-flashx-openrouter", False), True),
        ("other old model", ("qwen2.5-vl-72b", True), False),
    ], d.chain_described)


def case_describe_selection_table():
    eng = create_engine("sqlite://")
    VaultItem.__table__.create(eng)
    v2 = json.dumps({"_prompt_version": "v2"})
    v1 = json.dumps({"_prompt_version": "v1"})

    def fed(path):
        meta = vault_describe_jev.meta(path, {"v": 8, "at": "2026-11-01"}, "qwen3-vl-235b")
        return json.dumps({"_prompt_version": "v2", "_jev": {"v": 8}, "_describe": meta}, ensure_ascii=False)
    rows = [
        (1, None, None, "a", "photo", False), (2, "described", v2, "a", "photo", False),
        (3, "described", v1, "a", "video", False), (4, "described", None, "a", "photo", False),
        (5, "blocked_drm", v2, "a", "video", False), (6, "refused", None, "a", "photo", False),
        (7, "described", json.dumps({"x": 1}), "a", "photo", False),
        (8, None, None, "b", "photo", False),
        (9, None, None, "a", "audio", False),
        (10, None, None, "a", "photo", True),
        (11, "described", fed("prose"), "a", "photo", False),
        (12, "described", fed("vid"), "a", "video", False),
        (13, "described", fed("v6"), "a", "photo", False),
        (14, "described", fed("v2"), "a", "photo", False),      # v2 path: stale whatever its version
        # W30 F18: key order / spacing do not matter (json_extract, not LIKE); an invalid blob is stale
        (15, "described", json.dumps({"_describe": {"v": 1, "path": "prose"}, "_prompt_version": "v2"},
                                     separators=(",", ":")), "a", "photo", False),
        (16, "described", "{not json", "a", "photo", False),
        (17, "described", fed("prose"), "a", "photo", False),
        (18, "described", fed("prose"), "a", "photo", False),
        (19, "described", fed("prose"), "a", "photo", False),
    ]
    model = {17: "qwen3-vl-30b", 18: "qwen3-vl-235b", 19: None}
    with eng.begin() as c:
        c.execute(insert(VaultItem), [
            {"account_id": acc, "media_id": m, "kind": kind, "describe_status": st,
             "ai_fields_json": fj, "created_at": N, "removed_at": N if gone else None,
             "describe_model": model.get(m, d.DEFAULT_DESCRIBE_MODEL)}
            for m, st, fj, acc, kind, gone in rows])

    def picked(where) -> list[int]:
        q = select(VaultItem.media_id).where(where).order_by(VaultItem.media_id)
        with eng.connect() as c:
            return [r[0] for r in c.execute(q)]

    _table([
        ("live describable base", (d.live_describable("a"),), [1, 2, 3, 4, 5, 6, 7, 11, 12, 13, 14, 15, 16, 17, 18, 19]),
        ("force: every live describable row", (d.describe_selection("a", "force", "v2"),),
         [1, 2, 3, 4, 5, 6, 7, 11, 12, 13, 14, 15, 16, 17, 18, 19]),
        ("undescribed: NULL + every non-described status (blocked_drm too)",
         (d.describe_selection("a", "undescribed", "v2"),), [1, 5, 6]),
        ("restage v2: undescribed + other/no stamp + photo/clip not Jev-fed (2, 14: v2-stamped)"
         " + a model outside the chain or none (17, 19)",
         (d.describe_selection("a", "restage", "v2"),), [1, 2, 3, 4, 5, 6, 7, 14, 16, 17, 19]),
        ("restage v1: 3 too (a clip, not Jev-fed)", (d.describe_selection("a", "restage", "v1"),),
         [1, 2, 3, 4, 5, 6, 7, 11, 12, 13, 14, 15, 16, 17, 18, 19]),
        ("other account", (d.describe_selection("b", "force", "v2"),), [8]),
    ], picked)
    try:
        d.describe_selection("a", "bogus", "v2")  # type: ignore[arg-type]
    except ValueError:
        pass
    else:
        raise AssertionError("unknown mode accepted")


def case_describe_answer_table():
    _table([
        ("empty", ({},), {"description": "", "tags": [], "explicitness_tier": None,
                         "nsfw": None, "sellable": None}),
        ("normalised", ({"description": "x", "tags": [" Nude ", "", "POV"] + ["t"] * 20,
                         "explicitness": "explicit", "nsfw": 1, "sellable": 0},),
         {"description": "x", "tags": ["nude", "pov"] + ["t"] * 10,
          "explicitness_tier": "explicit", "nsfw": True, "sellable": False}),
    ], d.describe_answer)


def case_build_describe_update_table():
    data = {"description": "she poses", "tags": ["Tease"], "explicitness": "suggestive",
            "sellable": True, "acts": ["posing"], "clothing_state": "dressed",
            "vulva_vis": "bare"}
    prev = {"vulva_vis": "covered", "over_vulva": "thong", "_flags_v": 3, "stale": 1}

    def build(is_video, locked=(), overrides=None, pv="v2"):
        vals = d.build_describe_update(
            is_video, data, prev_ai=prev, locked=set(locked), overrides=overrides or {},
            used_model="qwen3-vl-235b", n_frames=9, pv=pv, fixable=FIXABLE,
            call_id=42, now=N)
        return {**vals, "ai_fields_json": json.loads(vals["ai_fields_json"])}

    ai = {**data, "_prompt_version": "v2", "_frames": 9,
          "vulva_vis": "covered", "over_vulva": "thong", "_flags_v": 3}
    stamps = {"describe_status": "described", "describe_model": "qwen3-vl-235b",
              "describe_call_id": 42, "describe_generated_at": N}
    model_cols = {"tip_vault_flag": True, "tags": '["tease"]',
                  "explicitness_tier": "suggestive",
                  "search_text": "she poses tease posing dressed"}
    photo = {**stamps, **model_cols, "frames_sampled": None,
             "description": "she poses", "ai_fields_json": ai}
    _table([
        ("photo: description column, no frame count", (False,), photo),
        ("video v1: video_description, frames, v1 stamp", (True, (), None, "v1"),
         {**stamps, **model_cols, "frames_sampled": 9, "video_description": "she poses",
          "ai_fields_json": {**ai, "_prompt_version": "v1"}}),
        ("every locked column left alone",
         (False, ["description", "tags", "explicitness_tier", "tip_vault_flag",
                  "search_text"]),
         {**stamps, "frames_sampled": None, "ai_fields_json": ai}),
        ("operator fix: only locked AND fixable; None deletes",
         (False, ["vulva_vis", "acts", "sellable"],
          {"vulva_vis": "bare", "acts": None, "clothing_state": "nude", "sellable": False}),
         {**photo, "ai_fields_json": {**{k: v for k, v in ai.items() if k != "acts"},
                                      "vulva_vis": "bare"}}),
    ], build)


def case_tags_only_answer_never_blanks_a_caption():
    prev = {"description": "white top and denim shorts", "tags": ["denim"]}
    for is_video, col in ((True, "video_description"), (False, "description")):
        vals = d.build_describe_update(
            is_video, {"description": "", "tags": ["bed"]}, prev_ai=prev, locked=set(), overrides={},
            used_model="glm-5.3-flashx-openrouter", n_frames=3, pv="v2", fixable=FIXABLE, call_id=1, now=N)
        assert col not in vals and vals["tags"] == '["bed"]', vals
        assert json.loads(vals["ai_fields_json"])["description"] == prev["description"], vals


def case_blank_frame_table():
    _table([
        ("GLM black-frame refusal prose", ("I can't provide this. The image you've attached is entirely black — there "
                                           "is no visible person, clothing, pose", False), True),
        ("tiny/gradient refusal prose", ("I can't produce this entry. The image supplied isn't a photo — no discernible "
                                         "person, clothing; any description would be fabricated", False), True),
        ("black-frame JSON answer", ('{"description": "The frame is entirely solid black with no visible content."}',
                                     True), True),
        ("blank image", ('{"description": "The image is blank."}', True), True),
        ("policy refusal falls through", ("I can't help with that.", False), False),
        ("long policy refusal falls through", ("I'm not able to describe sexually explicit content of this kind, "
                                               "sorry.", False), False),
        ("all-black lingerie", ('{"description": "She wears all-black lingerie on a dark bed."}', True), False),
        ("solid black dress", ('{"description": "A woman in a solid black dress; the photo is well lit."}', True), False),
        ("text image", ('{"description": "The image contains only text on a plain white background. No person, '
                        'clothing, pose, or setting is visible in the frame."}', True), False),
        ("colour bars", ('{"description": "A colour bar test pattern on a black background. No person appears."}',
                         True), False),
        ("dark mood photo", ('{"description": "The image is dark and moody; she lies on a bed."}', True), False),
    ], d.blank_frame)
    R, G = d.REFRESH_MODEL, d.DESCRIBE_CHAIN[0]
    _table([
        ("Grok refused, GLM errored: paid miss", (R, [{"model": R, "outcome": "refused"}, {"model": G, "outcome": "error"}]), True),
        ("Grok blank-frame verdict: paid miss", (R, [{"model": R, "outcome": "blank_frame"}]), True),
        ("Grok errored, GLM refused: retry later", (R, [{"model": R, "outcome": "error"}, {"model": G, "outcome": "refused"}]), False),
        ("not a refresh", (G, [{"model": G, "outcome": "refused"}]), False),
    ], d.refresh_paid_miss)


def case_describe_tier_follows_locked_explicitness():
    import vault_jev_flags as jf
    import vault_jev_rules as rules
    assert "explicitness" in __import__("vault_ai_fix").FIXABLE
    jev = {"v": rules.VERSION, "status": "ok", "lane5": "$10", "lane": "$10", "settled": False,
           "breasts_bare": "y", "crotch_bare": "n", "penetration": "n", "tags": {"outfit": "nude"}, "state": {}}
    data = {"description": "d", "explicitness": "explicit"}

    def tier(prev, locked=(), overrides=None):
        vals = d.build_describe_update(
            False, data, prev_ai=prev, locked=set(locked), overrides=overrides or {},
            used_model="m", n_frames=1, pv="v2", fixable=("explicitness",), call_id=None, now=N)
        out = json.loads(vals["ai_fields_json"])
        if jf.TIER_COLUMN in vals and jf.reading(out.get(d.JEV_KEY)) is not None:
            assert vals[jf.TIER_COLUMN] == jf.column_tier(out, None, set(locked)), "describe and Jev disagree"
        return vals.get(jf.TIER_COLUMN, "<untouched>")

    _table([
        ("no reading: the model's tier", ({},), "explicit"),
        ("reading: the blob's explicitness", ({"_jev": jev},), "explicit"),
        ("reading + locked fix: the operator's", ({"_jev": jev}, ["explicitness"], {"explicitness": "suggestive"}),
         "suggestive"),
        ("column locked: untouched", ({"_jev": jev}, [jf.TIER_COLUMN]), "<untouched>"),
    ], tier)


def _held(terminal):
    import vault_jev_pass
    return vault_jev_pass.held_blob({"status": "ok", "lane5": "$10"}, 3, "no frames", "2026-11-21", terminal=terminal)


def case_is_terminal_table():
    ok_jev = {"status": "ok", "lane5": "$10", "review": "ok"}
    _table([
        ("refused", ("refused", {}), True),
        ("blocked_drm", ("blocked_drm", {}), True),
        ("gone", ("gone", None), True),
        ("failed: retryable", ("failed", {}), False),
        ("fetch_failed: retryable", ("fetch_failed", {}), False),
        ("never tried", (None, None), False),
        ("never tried, terminal held clip", (None, {"_jev": _held(True)}), True),
        ("failed status, terminal held clip", ("failed", {"_jev": _held(True)}), True),
        ("held, not terminal yet: retried", (None, {"_jev": _held(False)}), False),
        ("a good Jev reading", (None, {"_jev": ok_jev}), False),
        ("described is never terminal", ("described", {"_jev": _held(True)}), False),
        ("junk _jev", (None, {"_jev": "x"}), False),
        ("TypeSafe rejected the image", (None, {"_jev": {"status": "jev_rejected"}}), True),
        ("pre-REJECTED 400 stamp", (None, {"_jev": {"status": "error", "error":
            "TypeSafeBadRequestError: POST https://api.typesafe.ai/v1/systemone: 400 Invalid image dimensions."}}), True),
        ("other Jev error: retried", (None, {"_jev": {"status": "error", "error": "TimeoutError: x"}}), False),
    ], d.is_terminal)


def case_coverage_table():
    vault = ([("described", {})] * 4 + [("refused", {}), ("blocked_drm", None), (None, {"_jev": _held(True)})]
             + [("failed", {}), (None, None), ("fetch_failed", {})])

    def cov(rows, target):
        return d.coverage(rows, target)
    _table([
        ("target above vault: goal = describable − terminal", (vault, 1000),
         {"target": 1000, "describable": 10, "described": 4, "terminal": 3, "goal": 7, "remaining": 3}),
        ("target below it: terminal fills slots", (vault, 8),
         {"target": 8, "describable": 10, "described": 4, "terminal": 3, "goal": 5, "remaining": 1}),
        ("met target", (vault, 7),
         {"target": 7, "describable": 10, "described": 4, "terminal": 3, "goal": 4, "remaining": 0}),
        ("described past the target", (vault, 5),
         {"target": 5, "describable": 10, "described": 4, "terminal": 3, "goal": 2, "remaining": 0}),
        ("terminal above the target", (vault, 2),
         {"target": 2, "describable": 10, "described": 4, "terminal": 3, "goal": 0, "remaining": 0}),
        ("999 described + 1 Jev reject meets 1000", ([("described", {})] * 999
                                                     + [(None, {"_jev": {"status": "jev_rejected"}})]
                                                     + [(None, None)] * 50, 1000),
         {"target": 1000, "describable": 1050, "described": 999, "terminal": 1, "goal": 999, "remaining": 0}),
        ("empty vault", ([], 1000),
         {"target": 1000, "describable": 0, "described": 0, "terminal": 0, "goal": 0, "remaining": 0}),
        ("all terminal", ([("refused", {})] * 3, 1000),
         {"target": 1000, "describable": 3, "described": 0, "terminal": 3, "goal": 0, "remaining": 0}),
    ], cov)
    assert d.DESCRIBE_TARGET == 1000


_harness.run()
