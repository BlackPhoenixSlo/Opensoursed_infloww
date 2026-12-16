import _harness

import itertools
import os
from datetime import datetime, timedelta

from hypothesis import given, settings, strategies as st
from sqlalchemy import Column, MetaData, String, Table, create_engine, select

import vault_ai_vision_decide as vavd
import vault_dupes
import vault_jev_rules as vjr
from automations import _reserved_scripts

settings.register_profile("ci", max_examples=50, derandomize=True, database=None, deadline=None)
settings.register_profile("deep", max_examples=1000, derandomize=True, database=None, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))


def case_proved_vault_jev_worst_lattice_and_rank():
    vals = ("y", "n", "unsure")
    checked = 0
    assert vjr.worst([]) == "unsure"
    for v in vals:
        assert vjr.worst([v]) == v
        assert vjr.worst([v, v]) == v
        checked += 1
    for a, b in itertools.product(vals, vals):
        assert vjr.worst([a, b]) == vjr.worst([b, a])
        if "y" in (a, b):
            assert vjr.worst([a, b]) == "y"
        elif a == b == "n":
            assert vjr.worst([a, b]) == "n"
        else:
            assert vjr.worst([a, b]) == "unsure"
        checked += 1
    for a, b, c in itertools.product(vals, vals, vals):
        assert vjr.worst([vjr.worst([a, b]), c]) == vjr.worst([a, vjr.worst([b, c])])
        checked += 1
    assert checked == 3 + 9 + 27
    ranks = [vjr.RANK[k] for k in ("free", "$10", "$50", "$100")]
    assert ranks == sorted(ranks) and len(set(ranks)) == 4


def case_prop_vault_jev_pack_unpack_roundtrip():
    prob_st = st.integers(min_value=0, max_value=10000).map(lambda n: round(n / 10000.0, 4))

    def _order_answers(order):
        entries = {}
        for q, opts in order:
            if opts is None:
                entries[q] = prob_st.map(lambda p: {"type": "noul", "noul": p})
            else:
                entries[q] = st.tuples(
                    st.sampled_from(opts),
                    st.fixed_dictionaries({o: prob_st for o in opts}),
                ).map(lambda pair: {"type": "choice", "choice": pair[0], "probabilities": pair[1]})
        return st.fixed_dictionaries(entries)

    @given(
        pair=st.sampled_from(list(vjr.ORDER.values())).flatmap(
            lambda order: _order_answers(order).map(lambda ans: (order, ans))
        )
    )
    def _check(pair):
        order, answers = pair
        packed = vjr.pack(answers, order)
        assert vjr.unpack(packed, order) == answers

    _check()


def case_prop_vault_reserved_name_matches_sql_glob():
    eng = create_engine("sqlite:///:memory:")
    meta = MetaData()
    tbl = Table("folders", meta, Column("name", String))
    meta.create_all(eng)
    try:
        with eng.connect() as conn:
            @given(
                name=st.one_of(
                    st.text(alphabet="FMfm0123456789 _-aZ\u0660\u00b2", max_size=12),
                    st.from_regex(r"FM[0-9]{0,6}", fullmatch=True),
                    st.text(alphabet="0123456789\u0660\u00b2", min_size=1, max_size=4).map(lambda d: "FM" + d),
                )
            )
            def _check(name):
                py_res = _reserved_scripts.is_reserved_name(name)
                conn.execute(tbl.delete())
                conn.execute(tbl.insert().values(name=name))
                sql_res = conn.execute(
                    select(tbl.c.name).where(_reserved_scripts.is_reserved(tbl.c.name))
                ).first() is not None
                assert py_res is sql_res, (name, py_res, sql_res)

            _check()
    finally:
        eng.dispose()


def case_prop_vault_ai_vision_cap_arithmetic():
    @given(
        rows=st.lists(
            st.tuples(
                st.sampled_from([None, "pending", "described", "refused", "blocked_drm", "gone", "failed"]),
                st.sampled_from([None, {}, {"_jev": {"gave_up": True}}, {"_jev": {"image_rejected": True}}]),
            ),
            max_size=40,
        ),
        target=st.integers(min_value=0, max_value=1500),
    )
    def _check(rows, target):
        cov = vavd.coverage(rows, target)
        assert cov["describable"] == len(rows)
        assert cov["described"] + cov["terminal"] <= cov["describable"]
        assert cov["remaining"] >= 0
        want_rem = max(0, min(cov["describable"], target) - cov["described"] - cov["terminal"])
        assert cov["remaining"] == want_rem

    _check()


def _naive_cluster_oracle(items: list[dict], threshold: int) -> list[tuple[int, list[int]]]:
    ordered = sorted(items, key=lambda r: (r["created_at"], r["media_id"]))
    claimed: set[int] = set()
    out: list[tuple[int, list[int]]] = []
    for i, seed in enumerate(ordered):
        if seed["media_id"] in claimed:
            continue
        dupes = []
        for cand in ordered[i + 1:]:
            if cand["media_id"] in claimed:
                continue
            if vault_dupes._pair(seed, cand, threshold) is not None:
                dupes.append(cand["media_id"])
        if dupes:
            claimed.add(seed["media_id"])
            claimed.update(dupes)
            out.append((seed["media_id"], dupes))
    return out


def case_prop_vault_dupes_lsh_matches_naive_oracle():
    base = datetime(2026, 6, 1, 12, 0, 0)

    @given(
        threshold=st.integers(min_value=0, max_value=vault_dupes.MAX_THRESHOLD),
        base_hash=st.integers(min_value=0, max_value=(1 << 64) - 1),
        muts=st.lists(
            st.tuples(
                st.sampled_from(["photo", "video"]),
                st.lists(st.sampled_from([0, 9, 17, 26, 35, 43, 52, 60]), max_size=4, unique=True),
                st.lists(st.sampled_from([0, 9, 17, 26, 35, 43, 52, 60]), max_size=4, unique=True),
                st.sampled_from([None, 10, 11, 20]),
                st.booleans(),
            ),
            max_size=14,
        ),
    )
    def _check(threshold, base_hash, muts):
        items = []
        for i, (kind, dbits, abits, dur, same_md5) in enumerate(muts):
            dh = base_hash
            ah = base_hash
            for b in dbits:
                dh ^= 1 << b
            for b in abits:
                ah ^= 1 << b
            items.append({
                "media_id": i + 1,
                "kind": kind,
                "created_at": base + timedelta(seconds=i),
                "duration": dur if kind == "video" else None,
                "md5": "same" if same_md5 else f"m{i}",
                "dhash": dh,
                "ahash": ah,
                "send_count": 0,
            })
        got = vault_dupes.cluster(items, threshold)
        oracle = _naive_cluster_oracle(items, threshold)
        got_pairs = sorted((c["original"]["media_id"], [d["media_id"] for d in c["dupes"]]) for c in got)
        assert got_pairs == sorted(oracle), (threshold, got_pairs, oracle)
        seen: set[int] = set()
        for c in got:
            members = [c["original"]["media_id"], *(d["media_id"] for d in c["dupes"])]
            assert not (seen & set(members))
            seen.update(members)
            for d in c["dupes"]:
                assert d["exact"] or (d["dhash_dist"] <= threshold and d["ahash_dist"] <= threshold)

    _check()


_harness.run()
