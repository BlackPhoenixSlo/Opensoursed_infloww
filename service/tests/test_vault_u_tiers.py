import _harness
_harness.bootstrap()

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

import vault_cache
import vault_u_tiers as u
from jsonsafe import load_json
from db.engine import get_session
from db.models import Account, VaultFolder, VaultFolderItem, VaultItem
from vault_ai_effective import normalize_tags
from vault_u_tiers import TIERS, tier


def flags(vulva="covered", breasts="covered", anus="not_in_frame", underwear=False, **rest):
    return {"vulva_vis": vulva, "breasts_vis": breasts, "anus_vis": anus,
            "underwear_visible": underwear, **rest}


def case_tiers_exposed():
    assert TIERS == ("U1", "U2", "U3", "U4", "U5")


def case_table():
    table = [
        ("all covered", flags(over_breasts="white t-shirt", over_vulva="blue jeans"), "photo", "U1"),
        ("bare breasts, panties on", flags(breasts="bare", underwear=True, over_vulva="black panties"), "photo", "U2"),
        ("no garment, bare breasts only", flags(breasts="bare", vulva="not_in_frame"), "photo", "U2"),
        ("no garment, bare vulva", flags(vulva="bare", breasts="bare"), "photo", "U3"),
        ("no garment, bare anus", flags(anus="bare", vulva="not_in_frame", breasts="not_in_frame"), "video", "U3"),
        ("fingering while clothed", flags(acts=["fingering"], over_vulva="grey leggings"), "video", "U4"),
        ("fingering, empty toys", flags(vulva="bare", acts=["fingering"], toys=[]), "video", "U4"),
        ("penetration fingers", flags(vulva="bare", penetration="fingers"), "video", "U4"),
        ("toy + fingering", flags(vulva="bare", acts=["fingering", "toy_insertion"]), "video", "U5"),
        ("orgasm + named toy", flags(vulva="bare", acts=["masturbation_orgasm"], toys=["pink vibrator"]), "video", "U5"),
        ("penetration toy", flags(vulva="bare", penetration="toy"), "video", "U5"),
        ("hands over, implied nude", flags(over_breasts="hands", over_vulva="hand", clothing_state="fully_nude"), "photo", "U2"),
        ("hands over, no nude claim", flags(over_breasts="hands", over_vulva="hand"), "photo", "U1"),
        ("nude from behind", flags(anus="covered", vulva="not_in_frame", breasts="not_in_frame", clothing_state="fully_nude"), "photo", "U2"),
        ("face selfie, no garment named", flags(vulva="not_in_frame", breasts="not_in_frame"), "photo", "U1"),
        ("jumper, underwear false, no over_*", flags(clothing_state="dressed", clothing_items=["black jumper"]), "photo", "U1"),
        ("all covered, no garment named", flags(anus="covered"), "photo", "U1"),
        ("nude claim but garment named", flags(clothing_state="fully_nude", over_breasts="white t-shirt"), "photo", "U1"),
        ("lingerie on, nothing bare", flags(underwear=True, clothing_state="lingerie_on"), "photo", "U1"),
        ("bikini named, nothing bare", flags(over_breasts="bikini top", over_vulva="bikini bottoms"), "photo", "U1"),
        ("toy offscreen, nothing shown", flags(vulva="not_in_frame", acts=["toy_insertion"], penetration="toy"), "video", "U1"),
        ("toy offscreen, topless", flags(vulva="not_in_frame", breasts="bare", acts=["toy_insertion"], penetration="toy"), "video", "U2"),
        ("fingers offscreen, nude claim", flags(vulva="not_in_frame", acts=["fingering"], penetration="fingers", clothing_state="fully_nude"), "video", "U2"),
        ("blowjob", flags(vulva="bare", acts=["blowjob"]), "video", None),
        ("penetration penis", flags(vulva="bare", penetration="penis"), "video", None),
        ("penis offscreen + orgasm", flags(vulva="not_in_frame", acts=["masturbation_orgasm"], penetration="penis"), "video", None),
        ("sex_doggy offscreen", flags(vulva="not_in_frame", breasts="bare", acts=["sex_doggy"]), "video", None),
        ("operator-set penis on clothed clip", flags(over_vulva="jeans", penetration="Penis"), "video", None),
        ("orgasm, toys [false]", flags(vulva="bare", acts=["masturbation_orgasm"], toys=[False]), "video", "U4"),
        ("orgasm, toys [{}]", flags(vulva="bare", acts=["masturbation_orgasm"], toys=[{}]), "video", "U4"),
        ("orgasm, toys ['none', '']", flags(vulva="bare", acts=["masturbation_orgasm"], toys=["none", " "]), "video", "U4"),
        ("orgasm, toys as string", flags(vulva="bare", acts=["masturbation_orgasm"], toys="wand"), "video", "U5"),
        ("malformed vulva_vis list", flags(vulva=[], underwear=True), "photo", None),
        ("malformed region dict", flags(breasts={"x": 1}), "photo", None),
        ("flags unknown, no act", {"clothing_state": "fully_nude", "acts": ["posing"]}, "photo", None),
        ("audio", flags(vulva="bare"), "audio", None),
        ("empty fields", {}, "photo", None),
        ("not a dict", None, "photo", None),
    ]
    for name, fields, kind, want in table:
        got = tier(fields, kind)
        assert got == want, f"{name}: {got!r} != {want!r}"


def case_flags_unknown_still_tiers_acts():
    assert tier({"acts": ["Fingering"]}, "video") == "U4"
    assert tier({"acts": ["riding_toy"]}, "video") == "U5"


def case_disputed_is_tiered_not_dropped():
    fields = flags(breasts="bare", vulva="not_in_frame", clothing_state="dressed",
                   explicitness="sfw")
    assert tier(fields, "photo") == "U2"
    nude = flags(vulva="bare", breasts="bare", clothing_state="dressed")
    assert tier(nude, "photo") == "U3"


def case_import_is_db_free():
    probe = ("import sys; import vault_u_tiers; "
             "print(sorted(m for m in ('vault_scripts', 'db.engine') if m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", probe], cwd=Path(__file__).resolve().parents[1],
                         capture_output=True, text=True, check=True).stdout.strip()
    assert out == "[]", out


U3 = flags(vulva="bare", breasts="bare")
U1 = flags(over_breasts="white t-shirt", over_vulva="blue jeans")


def vi(account, mid, fields, kind="photo", status="described", tags=None, ov=None, removed=False):
    return VaultItem(account_id=account, media_id=mid, kind=kind, created_at=datetime.utcnow(),
                     describe_status=status, ai_fields_json=json.dumps(fields),
                     tags=json.dumps(tags or []), operator_overrides_json=json.dumps(ov) if ov else None,
                     removed_at=datetime.utcnow() if removed else None)


async def u_state(account):
    async with get_session() as s:
        folders = {f.id: f for f in (await s.scalars(select(VaultFolder).where(
            VaultFolder.account_id == account, VaultFolder.deleted_at.is_(None)))).all()}
        members = (await s.execute(select(VaultFolderItem.media_id, VaultFolderItem.folder_id).where(
            VaultFolderItem.account_id == account))).all()
        items = {i.media_id: i for i in (await s.scalars(select(VaultItem).where(
            VaultItem.account_id == account))).all()}
    u_folders = {f.id: f.name for f in folders.values() if (f.created_by or "").startswith("vault_u_tier:")}
    member = {}
    for mid, fid in members:
        if fid in u_folders:
            member.setdefault(mid, []).append(u_folders[fid])
    tags = {mid: load_json(i.tags, i.tags) for mid, i in items.items()}
    ovs = {mid: json.loads(i.operator_overrides_json) if i.operator_overrides_json else None
           for mid, i in items.items()}
    return u_folders, member, tags, ovs, folders


async def case_off_writes_nothing():
    os.environ.pop("VAULT_U_TIERS", None)
    async with get_session() as s:
        s.add(Account(id="u-off"))
        s.add(vi("u-off", 1, U3))
    assert await u.sync("u-off") == 0
    u_folders, member, tags, _, _ = await u_state("u-off")
    assert u_folders == {} and member == {} and tags[1] == []


async def case_on_tags_and_folders():
    os.environ["VAULT_U_TIERS"] = "1"
    try:
        async with get_session() as s:
            s.add_all([Account(id="u-a"), Account(id="u-b")])
            s.add_all([
                vi("u-a", 1, U3, tags=["beach", "U1"]),
                vi("u-a", 2, U1, kind="video", tags=["selfie"], ov={"tags": ["mine", "u5"], "setting": "x"}),
                vi("u-a", 3, U3, status=None, tags=["u3"]),
                vi("u-a", 4, U3, removed=True, tags=["u3"]),
                vi("u-a", 5, flags(vulva="bare", acts=["blowjob"]), kind="video", tags=["u4"]),
                vi("u-a", 6, U3, kind="audio"),
                vi("u-a", 7, U3, tags=[f"t{i}" for i in range(12)], ov={"tags": [f"o{i}" for i in range(12)]}),
                vi("u-b", 1, U3),
            ])
            other = VaultFolder(account_id="u-a", name="U3", created_by="operator")
            s.add(other)
        await u.sync("u-a")
        await u.sync("u-a")
        u_folders, member, tags, ovs, folders = await u_state("u-a")
        assert sorted(u_folders.values()) == ["U1", "U2", "U3", "U4", "U5"]
        assert sorted(f.created_by for f in folders.values() if f.id in u_folders) == [
            f"vault_u_tier:U{i}" for i in range(1, 6)]
        assert member == {1: ["U3"], 2: ["U1"], 7: ["U3"]}, member
        assert tags[1] == ["u3", "beach"], tags[1]
        assert tags[2] == ["u1", "selfie"], tags[2]
        assert ovs[2] == {"tags": ["u1", "mine"], "setting": "x"}, ovs[2]
        assert tags[3] == [] and tags[4] == [] and tags[5] == [] and tags[6] == []
        assert tags[7] == ["u3", *(f"t{i}" for i in range(12))], tags[7]
        assert ovs[7] == {"tags": ["u3", *(f"o{i}" for i in range(12))]}, ovs[7]
        _, member_b, tags_b, _, _ = await u_state("u-b")
        assert member_b == {} and tags_b[1] == []
        operator_u3 = next(f for f in folders.values() if f.created_by == "operator")
        async with get_session() as s:
            assert (await s.execute(select(VaultFolderItem).where(
                VaultFolderItem.folder_id == operator_u3.id))).first() is None
    finally:
        os.environ.pop("VAULT_U_TIERS", None)


async def case_rerun_moves_and_strips():
    os.environ["VAULT_U_TIERS"] = "on"
    try:
        u_folders, _, _, _, _ = await u_state("u-a")
        by_name = {v: k for k, v in u_folders.items()}
        async with get_session() as s:
            (await s.get(VaultItem, ("u-a", 1))).ai_fields_json = json.dumps(
                flags(vulva="bare", acts=["toy_insertion"]))
            (await s.get(VaultItem, ("u-a", 2))).ai_fields_json = json.dumps(
                flags(vulva="bare", acts=["blowjob"]))
            s.add(VaultFolderItem(account_id="u-a", folder_id=by_name["U2"], media_id=7))
            (await s.get(VaultFolder, by_name["U4"])).name = "renamed by operator"
        await u.sync("u-a")
        u_folders2, member, tags, ovs, _ = await u_state("u-a")
        assert u_folders2 == u_folders
        assert member == {1: ["U5"], 7: ["U3"]}, member
        assert tags[1] == ["u5", "beach"] and tags[2] == ["selfie"]
        assert ovs[2] == {"tags": ["mine"], "setting": "x"}
    finally:
        os.environ.pop("VAULT_U_TIERS", None)


async def case_lost_reading_strips_tag_and_membership():
    os.environ["VAULT_U_TIERS"] = "yes"
    try:
        async with get_session() as s:
            s.add(Account(id="u-c"))
            s.add_all([vi("u-c", 1, U3, tags=["beach"]), vi("u-c", 2, U1), vi("u-c", 3, U3)])
        await u.sync("u-c")
        _, member, tags, _, _ = await u_state("u-c")
        assert member == {1: ["U3"], 2: ["U1"], 3: ["U3"]}, member
        async with get_session() as s:
            (await s.get(VaultItem, ("u-c", 1))).describe_status = "refused"
            (await s.get(VaultItem, ("u-c", 2))).ai_fields_json = None
        await u.sync("u-c")
        _, member, tags, _, _ = await u_state("u-c")
        assert member == {3: ["U3"]}, member
        assert tags[1] == ["beach"] and tags[2] == [] and tags[3] == ["u3"], tags
        try:
            await u.sync("missing-account")
            raise AssertionError("missing account must raise")
        except ValueError as e:
            assert str(e) == "account_not_found"
    finally:
        os.environ.pop("VAULT_U_TIERS", None)


async def case_unchanged_sync_keeps_vault_cache():
    os.environ["VAULT_U_TIERS"] = "1"
    calls = []

    async def _spy(aid):
        calls.append(aid)
        return 0
    real = vault_cache.invalidate
    vault_cache.invalidate = _spy
    try:
        async with get_session() as s:
            s.add(Account(id="u-d"))
            s.add_all([vi("u-d", 1, U3, tags=["beach"]), vi("u-d", 2, U1)])
        await u.sync("u-d")
        assert calls == ["u-d"], calls
        await u.sync("u-d")
        assert calls == ["u-d"], calls
        async with get_session() as s:
            (await s.get(VaultItem, ("u-d", 2))).ai_fields_json = json.dumps(U3)
        await u.sync("u-d")
        assert calls == ["u-d", "u-d"], calls
    finally:
        vault_cache.invalidate = real
        os.environ.pop("VAULT_U_TIERS", None)


async def case_legacy_text_tags_kept():
    os.environ["VAULT_U_TIERS"] = "1"
    try:
        async with get_session() as s:
            s.add(Account(id="u-e"))
            a, b, c, d = vi("u-e", 1, U3), vi("u-e", 2, U3), vi("u-e", 3, U1), vi("u-e", 4, {})
            a.tags = "Beach, sunset"
            b.tags = json.dumps("pool")
            c.tags = "u3,beach"
            c.operator_overrides_json = json.dumps({"tags": "mine, Theirs"})
            d.tags = "legacy text"
            e = vi("u-e", 5, U3)
            e.tags = "null"
            s.add_all([a, b, c, d, e])
        await u.sync("u-e")
        _, member, _, _, _ = await u_state("u-e")
        assert member == {1: ["U3"], 2: ["U3"], 3: ["U1"], 5: ["U3"]}, member
        async with get_session() as s:
            items = {i.media_id: i for i in (await s.scalars(select(VaultItem).where(
                VaultItem.account_id == "u-e"))).all()}
        assert json.loads(items[1].tags) == ["u3", "beach", "sunset"], items[1].tags
        assert json.loads(items[2].tags) == ["u3", "pool"], items[2].tags
        assert json.loads(items[3].tags) == ["u1", "beach"], items[3].tags
        assert json.loads(items[3].operator_overrides_json) == {"tags": ["u1", "mine", "theirs"]}
        assert items[4].tags == "legacy text", items[4].tags
        assert json.loads(items[5].tags) == ["u3"], items[5].tags
    finally:
        os.environ.pop("VAULT_U_TIERS", None)


def case_tag_cap_leaves_room_for_u_tag():
    twelve = [f"t{i}" for i in range(12)]
    assert normalize_tags(["U3", *twelve]) == ["u3", *twelve]
    assert normalize_tags([*twelve, "u3"]) == [*twelve, "u3"]
    assert normalize_tags([*twelve, "t12"]) == twelve


class FakeOF:
    def __init__(self, lists=None, fail=False):
        self.lists = {int(k): set(v) for k, v in (lists or {}).items()}
        self.names = {}
        self.calls = []
        self.next_id = 700
        self.fail = fail

    def create_vault_list(self, name):
        self.calls.append(("create", name))
        if self.fail:
            raise RuntimeError("OF 400")
        self.next_id += 1
        self.lists[self.next_id] = set()
        self.names[self.next_id] = name
        return {"id": self.next_id}

    def add_media_to_vault_list(self, list_id, media_ids):
        self.calls.append(("add", int(list_id), list(media_ids)))
        self.lists[int(list_id)] |= set(media_ids)
        return {}

    def remove_media_from_vault_list(self, list_id, media_ids):
        self.calls.append(("remove", int(list_id), list(media_ids)))
        self.lists[int(list_id)] -= set(media_ids)
        return {}

    def vault_media(self, limit=100, offset=0, type="all", list_id=None, **_kw):  # noqa: A002
        self.calls.append(("page", list_id, offset))
        rows = sorted(self.lists.get(int(list_id), ())) if list_id is not None else []
        return {"list": [{"id": m} for m in rows[offset:offset + limit]]}

    def vault_lists(self, view="main", limit=10, offset=0, query=None):
        rows = [{"id": lid, "name": self.names.get(lid, "U3"), "type": "custom", "hasMedia": bool(m)}
                for lid, m in self.lists.items()]
        return {"list": rows, "hasMore": False}

    def writes(self):
        return [c for c in self.calls if c[0] in ("create", "add", "remove")]


CLIENTS: dict = {}
MADE: list = []


def _factory(aid, *_a, **_k):
    MADE.append(aid)
    c = CLIENTS[aid]
    if isinstance(c, Exception):
        raise c
    return c


def _wire():
    import automation_executor as ax
    import vault_of_folders as vf
    ax._make_client = _factory
    vf._PAGE_SLEEP_S = 0


async def u_lists(account):
    async with get_session() as s:
        rows = (await s.scalars(select(VaultFolder).where(
            VaultFolder.account_id == account, VaultFolder.created_by.startswith("vault_u_tier:")))).all()
    return {f.name: f.of_list_id for f in rows}


async def run_lines(**kw):
    out = []
    await u.run_all(emit=out.append, **kw)
    return out


async def case_mirror_creates_binds_moves_and_reuses():
    _wire()
    os.environ["VAULT_U_TIERS"] = "1"
    try:
        async with get_session() as s:
            s.add(Account(id="m-a"))
            s.add_all([vi("m-a", 1, U3), vi("m-a", 2, U1),
                       vi("m-a", 3, flags(vulva="bare", acts=["toy_insertion"]), kind="video"),
                       vi("m-a", 4, flags(breasts="bare", vulva="not_in_frame"))])
        fake = CLIENTS["m-a"] = FakeOF(lists={500: {9}})
        fake.names[500] = "U1"
        MADE.clear()
        out = await run_lines(account="m-a", do_mirror=True)
        assert out == ["vault_u_tiers account=m-a tagged=4 moved=4 none=0 partner=0 "
                       "of_added=4 of_removed=0 failed=0"], out
        lists = await u_lists("m-a")
        assert sorted(lists) == list(TIERS) and all(lists.values()), lists
        assert sorted(c[1] for c in fake.calls if c[0] == "create") == list(TIERS)
        assert fake.lists[lists["U3"]] == {1} and fake.lists[lists["U1"]] == {2}
        assert fake.lists[lists["U5"]] == {3} and fake.lists[lists["U2"]] == {4}
        assert fake.lists[lists["U4"]] == set()
        async with get_session() as s:
            item = await s.get(VaultItem, ("m-a", 1))
        assert json.loads(item.of_folder_ids) == [lists["U3"]], item.of_folder_ids

        fake.calls.clear()
        out = await run_lines(account="m-a", do_mirror=True)
        assert fake.writes() == [], fake.writes()
        assert out == ["vault_u_tiers account=m-a tagged=4 moved=0 none=0 partner=0 "
                       "of_added=0 of_removed=0 failed=0"], out
        assert await u_lists("m-a") == lists

        async with get_session() as s:
            (await s.get(VaultItem, ("m-a", 4))).ai_fields_json = json.dumps(U3)
        fake.calls.clear()
        out = await run_lines(account="m-a", do_mirror=True)
        assert sorted(fake.writes()) == [("add", lists["U3"], [4]), ("remove", lists["U2"], [4])], fake.writes()
        assert fake.lists[lists["U2"]] == set() and fake.lists[lists["U3"]] == {1, 4}
        assert out[0].endswith("of_added=1 of_removed=1 failed=0"), out
        async with get_session() as s:
            item = await s.get(VaultItem, ("m-a", 4))
        assert json.loads(item.of_folder_ids) == [lists["U3"]], item.of_folder_ids

        assert all(500 not in c for c in fake.calls), fake.calls
        assert fake.lists[500] == {9}
        assert sum(1 for c in fake.calls if c[0] == "create") == 0
        assert set(MADE) == {"m-a"}
    finally:
        os.environ.pop("VAULT_U_TIERS", None)


async def case_deleted_u_folder_revived_not_second_list():
    _wire()
    os.environ["VAULT_U_TIERS"] = "1"
    try:
        async with get_session() as s:
            s.add(Account(id="m-rv"))
            s.add(vi("m-rv", 1, U3))
        fake = CLIENTS["m-rv"] = FakeOF()
        await run_lines(account="m-rv", do_mirror=True)
        lists = await u_lists("m-rv")
        async with get_session() as s:
            f = await s.scalar(select(VaultFolder).where(
                VaultFolder.account_id == "m-rv", VaultFolder.created_by == "vault_u_tier:U3"))
            fid = f.id
            f.deleted_at = datetime.utcnow()
        fake.calls.clear()
        out = await run_lines(account="m-rv", do_mirror=True)
        assert [c for c in fake.calls if c[0] == "create"] == [], fake.calls
        assert fake.writes() == [], fake.writes()
        assert out[0].endswith("of_added=0 of_removed=0 failed=0"), out
        async with get_session() as s:
            rows = (await s.scalars(select(VaultFolder).where(
                VaultFolder.account_id == "m-rv", VaultFolder.created_by == "vault_u_tier:U3"))).all()
        assert [(r.id, r.deleted_at, r.of_list_id) for r in rows] == [(fid, None, lists["U3"])], rows
        assert fake.lists[lists["U3"]] == {1}
    finally:
        os.environ.pop("VAULT_U_TIERS", None)


class GoneOF(FakeOF):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.gone: set = set()

    def _check(self, list_id):
        if int(list_id) in self.gone:
            from types import SimpleNamespace
            from of_client import OFAPIError
            raise OFAPIError("404 list not found", response=SimpleNamespace(status_code=404))

    def vault_media(self, limit=100, offset=0, type="all", list_id=None, **_kw):  # noqa: A002
        self._check(list_id)
        return super().vault_media(limit=limit, offset=offset, type=type, list_id=list_id)

    def add_media_to_vault_list(self, list_id, media_ids):
        self._check(list_id)
        return super().add_media_to_vault_list(list_id, media_ids)


async def case_list_deleted_on_of_rebinds_once():
    _wire()
    os.environ["VAULT_U_TIERS"] = "1"
    try:
        async with get_session() as s:
            s.add(Account(id="m-gone"))
            s.add(vi("m-gone", 1, U3))
        fake = CLIENTS["m-gone"] = GoneOF()
        await run_lines(account="m-gone", do_mirror=True)
        old = (await u_lists("m-gone"))["U3"]
        fake.gone.add(old)
        fake.lists.pop(old)
        fake.calls.clear()
        out = await run_lines(account="m-gone", do_mirror=True)
        assert [c for c in fake.calls if c[0] == "create"] == [("create", "U3")], fake.calls
        new = (await u_lists("m-gone"))["U3"]
        assert new != old and fake.lists[new] == {1}
        assert out[0].endswith("of_added=1 of_removed=0 failed=0"), out
        async with get_session() as s:
            item = await s.get(VaultItem, ("m-gone", 1))
        assert json.loads(item.of_folder_ids) == [new], item.of_folder_ids
        fake.calls.clear()
        out = await run_lines(account="m-gone", do_mirror=True)
        assert fake.writes() == [] and out[0].endswith("failed=0"), (fake.writes(), out)
    finally:
        os.environ.pop("VAULT_U_TIERS", None)


async def case_mirror_chunks_at_100():
    _wire()
    os.environ["VAULT_U_TIERS"] = "1"
    try:
        async with get_session() as s:
            s.add(Account(id="m-k"))
            s.add_all([vi("m-k", i, U3) for i in range(1, 251)])
        fake = CLIENTS["m-k"] = FakeOF()
        await run_lines(account="m-k", do_mirror=True)
        adds = [len(c[2]) for c in fake.calls if c[0] == "add"]
        assert adds == [100, 100, 50], adds
    finally:
        os.environ.pop("VAULT_U_TIERS", None)


async def case_mirror_one_account_failing_leaves_others_done():
    _wire()
    os.environ["VAULT_U_TIERS"] = "1"
    real = u._accounts
    try:
        async with get_session() as s:
            s.add_all([Account(id="m-b"), Account(id="m-c"), Account(id="m-d")])
            s.add_all([vi("m-b", 1, U3), vi("m-c", 1, U3), vi("m-d", 1, U3)])
        CLIENTS["m-b"] = FakeOF(fail=True)
        CLIENTS["m-c"] = FakeOF()
        CLIENTS["m-d"] = RuntimeError("session dead")

        async def _accounts():
            return ["m-b", "m-d", "m-c"]
        u._accounts = _accounts
        out = await run_lines(do_mirror=True)
        assert len(out) == 3, out
        assert out[0].startswith("vault_u_tiers account=m-b ") and out[0].endswith("failed=5"), out
        assert out[1].startswith("vault_u_tiers account=m-d ") and out[1].endswith("failed=1"), out
        assert out[2].endswith("of_added=1 of_removed=0 failed=0"), out
        lists = await u_lists("m-c")
        assert CLIENTS["m-c"].lists[lists["U3"]] == {1}
    finally:
        u._accounts = real
        os.environ.pop("VAULT_U_TIERS", None)


async def case_switch_off_makes_no_client():
    _wire()
    os.environ.pop("VAULT_U_TIERS", None)
    MADE.clear()
    async with get_session() as s:
        s.add(Account(id="m-off"))
        s.add(vi("m-off", 1, U3))
    CLIENTS["m-off"] = FakeOF()
    out = await run_lines(account="m-off", do_mirror=True)
    assert await u.mirror("m-off") == {"of_added": 0, "of_removed": 0, "failed": 0}
    assert MADE == [] and CLIENTS["m-off"].calls == []
    assert not any(line.startswith("vault_u_tiers account=") for line in out), out
    assert await u_lists("m-off") == {}


async def case_dry_run_writes_nothing():
    _wire()
    os.environ["VAULT_U_TIERS"] = "1"
    try:
        async with get_session() as s:
            s.add(Account(id="m-e"))
            s.add_all([
                vi("m-e", 1, U3, tags=["beach"]), vi("m-e", 2, U1),
                vi("m-e", 3, flags(vulva="bare", acts=["blowjob"]), kind="video"),
                vi("m-e", 4, U3, status=None), vi("m-e", 5, U3, kind="audio"),
                vi("m-e", 6, {"acts": ["posing"]}), vi("m-e", 7, U3, removed=True),
            ])
        CLIENTS["m-e"] = FakeOF()
        MADE.clear()
        before = await u_state("m-e")
        out = await run_lines(account="m-e", dry_run=True, do_mirror=True)
        assert out == ["vault_u_tiers dry-run account=m-e U1=1 U2=0 U3=1 U4=0 U5=0 none=4 "
                       "undescribed=1 kind=1 partner=1 unknown=1"], out
        after = await u_state("m-e")
        assert before[:4] == after[:4] and set(before[4]) == set(after[4]) == set()
        assert MADE == [] and CLIENTS["m-e"].calls == []
    finally:
        os.environ.pop("VAULT_U_TIERS", None)


async def case_account_flag_touches_only_that_account():
    _wire()
    os.environ["VAULT_U_TIERS"] = "1"
    try:
        async with get_session() as s:
            s.add_all([Account(id="m-f"), Account(id="m-g")])
            s.add_all([vi("m-f", 1, U3), vi("m-g", 1, U3)])
        CLIENTS["m-f"], CLIENTS["m-g"] = FakeOF(), FakeOF()
        MADE.clear()
        out = await run_lines(account="m-f", do_mirror=True)
        assert len(out) == 1 and "account=m-f " in out[0], out
        assert MADE == ["m-f"] and CLIENTS["m-g"].calls == []
        assert await u_lists("m-g") == {}
    finally:
        os.environ.pop("VAULT_U_TIERS", None)


async def case_of_u_list_never_imported():
    import vault_collect
    _wire()
    os.environ["VAULT_U_TIERS"] = "1"
    try:
        async with get_session() as s:
            s.add(Account(id="m-h"))
            s.add_all([vi("m-h", 1, U3), vi("m-h", 2, U1)])
        fake = FakeOF(lists={600: {1, 2}})
        fake.names[600] = "U3"

        async def call(fn, *a, **kw):
            return fn(*a, **kw)
        await vault_collect.hot_folders("m-h", fake, call)
        await u.sync("m-h")
        await u.sync("m-h")
        _, member, _, _, folders = await u_state("m-h")
        assert sorted(f.name for f in folders.values()) == list(TIERS), folders
        assert member == {1: ["U3"], 2: ["U1"]}, member
        assert fake.writes() == []
    finally:
        os.environ.pop("VAULT_U_TIERS", None)


async def case_walk_end_sync_makes_no_client():
    _wire()
    os.environ["VAULT_U_TIERS"] = "1"
    try:
        async with get_session() as s:
            s.add(Account(id="m-i"))
            s.add(vi("m-i", 1, U3))
        CLIENTS["m-i"] = FakeOF()
        MADE.clear()
        await u.sync("m-i")
        assert MADE == [] and CLIENTS["m-i"].calls == []
        assert set((await u_lists("m-i")).values()) == {None}
    finally:
        os.environ.pop("VAULT_U_TIERS", None)


async def case_after_walk_logs_summary_line_to_relay_log():
    _wire()
    os.environ["VAULT_U_TIERS"] = "1"
    real = u.sync
    try:
        async with get_session() as s:
            s.add(Account(id="m-w"))
            s.add(vi("m-w", 1, U3))
        CLIENTS["m-w"] = FakeOF()
        MADE.clear()
        with _harness.log_lines("of-relay.vault_u_tiers") as got:
            await u.after_walk("m-w")
        assert got == ["vault_u_tiers account=m-w tagged=1 moved=1 none=0 partner=0 "
                       "of_added=0 of_removed=0 failed=0"], got
        assert MADE == []

        async def _boom(*_a):
            raise RuntimeError("sync failed")
        u.sync = _boom
        with _harness.log_lines("of-relay.vault_u_tiers") as got:
            await u.after_walk("m-w")
        assert got[-1] == ("vault_u_tiers account=m-w tagged=0 moved=0 none=0 partner=0 "
                           "of_added=0 of_removed=0 failed=1"), got
    finally:
        u.sync = real
        os.environ.pop("VAULT_U_TIERS", None)


class VanishOF(GoneOF):
    def __init__(self, vanish_after=1, **kw):
        super().__init__(**kw)
        self.vanish_after = vanish_after
        self.adds = 0

    def add_media_to_vault_list(self, list_id, media_ids):
        if self.adds == self.vanish_after and int(list_id) not in self.gone:
            self.gone.add(int(list_id))
            self.lists.pop(int(list_id), None)
        self.adds += 1
        return super().add_media_to_vault_list(list_id, media_ids)


async def case_list_vanishing_mid_add_restarts_from_full_set():
    _wire()
    os.environ["VAULT_U_TIERS"] = "1"
    try:
        async with get_session() as s:
            s.add(Account(id="m-van"))
            s.add_all([vi("m-van", i, U3) for i in range(1, 251)])
        fake = CLIENTS["m-van"] = VanishOF()
        out = await run_lines(account="m-van", do_mirror=True)
        new = (await u_lists("m-van"))["U3"]
        assert [c for c in fake.calls if c[0] == "create"].count(("create", "U3")) == 2, fake.calls
        assert fake.lists[new] == set(range(1, 251)), sorted(set(range(1, 251)) - fake.lists[new])[:5]
        assert out[0].endswith("failed=0"), out
        async with get_session() as s:
            ids = {i.media_id: json.loads(i.of_folder_ids or "[]") for i in (await s.scalars(
                select(VaultItem).where(VaultItem.account_id == "m-van"))).all()}
        assert all(v == [new] for v in ids.values()), {k: v for k, v in ids.items() if v != [new]}
    finally:
        os.environ.pop("VAULT_U_TIERS", None)


class FlakyOF(FakeOF):
    def __init__(self, fail_on_add=2, **kw):
        super().__init__(**kw)
        self.fail_on_add = fail_on_add
        self.adds = 0

    def add_media_to_vault_list(self, list_id, media_ids):
        self.adds += 1
        if self.adds == self.fail_on_add:
            self.calls.append(("add-failed", int(list_id), list(media_ids)))
            raise RuntimeError("OF 500")
        return super().add_media_to_vault_list(list_id, media_ids)


async def case_later_chunk_failing_keeps_earlier_chunks_in_db():
    _wire()
    os.environ["VAULT_U_TIERS"] = "1"
    try:
        async with get_session() as s:
            s.add(Account(id="m-fl"))
            s.add_all([vi("m-fl", i, U3) for i in range(1, 251)])
        fake = CLIENTS["m-fl"] = FlakyOF()
        out = await run_lines(account="m-fl", do_mirror=True)
        lid = (await u_lists("m-fl"))["U3"]
        assert out[0].endswith("of_added=100 of_removed=0 failed=1"), out
        assert fake.lists[lid] == set(range(1, 101))
        async with get_session() as s:
            ids = {i.media_id: json.loads(i.of_folder_ids or "[]") for i in (await s.scalars(
                select(VaultItem).where(VaultItem.account_id == "m-fl"))).all()}
        assert {k for k, v in ids.items() if v == [lid]} == set(range(1, 101)), ids
        assert all(v == [] for k, v in ids.items() if k > 100)
    finally:
        os.environ.pop("VAULT_U_TIERS", None)


async def case_dry_run_histogram_error_leaves_others_printed():
    _wire()
    os.environ["VAULT_U_TIERS"] = "1"
    real_acc, real_hist = u._accounts, u.histogram
    try:
        async with get_session() as s:
            s.add_all([Account(id="m-dx"), Account(id="m-dy")])
            s.add_all([vi("m-dx", 1, U3), vi("m-dy", 1, U3)])

        async def _accounts():
            return ["m-dx", "m-dy"]

        async def histogram(aid):
            if aid == "m-dx":
                raise RuntimeError("db hiccup")
            return await real_hist(aid)
        u._accounts, u.histogram = _accounts, histogram
        out = await run_lines(dry_run=True)
        assert out == ["vault_u_tiers dry-run account=m-dx failed=1",
                       "vault_u_tiers dry-run account=m-dy U1=0 U2=0 U3=1 U4=0 U5=0 none=0 "
                       "undescribed=0 kind=0 partner=0 unknown=0"], out
    finally:
        u._accounts, u.histogram = real_acc, real_hist
        os.environ.pop("VAULT_U_TIERS", None)


async def case_second_mirror_run_refused_while_first_holds_lock():
    import fcntl
    _wire()
    os.environ["VAULT_U_TIERS"] = "1"
    try:
        async with get_session() as s:
            s.add(Account(id="m-lk"))
            s.add(vi("m-lk", 1, U3))
        CLIENTS["m-lk"] = FakeOF()
        MADE.clear()
        before = await u_state("m-lk")
        with u.lock_path().open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            out = []
            rc = await u.run_all("m-lk", do_mirror=True, emit=out.append)
        assert rc == 1 and len(out) == 1 and out[0].startswith("vault_u_tiers busy:"), (rc, out)
        assert MADE == [] and CLIENTS["m-lk"].calls == []
        assert (await u_state("m-lk"))[:4] == before[:4]
        out = []
        assert await u.run_all("m-lk", do_mirror=True, emit=out.append) == 0
        assert out[0].endswith("of_added=1 of_removed=0 failed=0"), out
    finally:
        os.environ.pop("VAULT_U_TIERS", None)


def case_cli_help_exits_0():
    r = subprocess.run([sys.executable, "-m", "vault_u_tiers", "--help"],
                       cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    for flag in ("--account", "--dry-run", "--mirror"):
        assert flag in r.stdout, r.stdout


_harness.run()
