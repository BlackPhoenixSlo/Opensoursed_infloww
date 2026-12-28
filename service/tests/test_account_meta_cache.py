#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import json  # noqa: E402
import os  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

import accounts  # noqa: E402
import platforms  # noqa: E402

AID = "700100"
PATH = accounts.account_dir(AID) / "meta.json"
reads = 0
_read_text = Path.read_text


def _counting(self, *a, **k):
    global reads
    reads += self.name == "meta.json"
    return _read_text(self, *a, **k)


def _age(seconds: float = 60) -> None:
    then = time.time_ns() - int(seconds * 1e9)
    os.utime(PATH, ns=(then, then))


def _reads(fn) -> int:
    global reads
    reads = 0
    fn()
    return reads


def _fresh(seconds: float = 60) -> None:
    accounts._meta_cache.clear()
    accounts.upsert_account(AID, nickname="Ava", platform="onlyfans")
    _age(seconds)


def case_one_file_read_for_many_platform_lookups():
    _fresh()
    assert _reads(lambda: [platforms.for_account(AID) for _ in range(200)]) == 1


def case_write_is_seen_at_once():
    _fresh()
    assert platforms.for_account(AID) is platforms.ONLYFANS
    accounts.upsert_account(AID, platform="fansly")
    assert platforms.for_account(AID).key == "fansly"


def case_file_written_a_moment_ago_is_read_again():
    _fresh(seconds=0)
    assert _reads(lambda: [accounts.load_meta(AID) for _ in range(3)]) == 3


def case_caller_edits_do_not_leak():
    _fresh()
    for _ in range(2):
        accounts.load_meta(AID)["platform"] = "fansly"
    assert accounts.get_platform(AID) == "onlyfans"


def case_deleted_and_broken_files_are_not_served_from_memory():
    _fresh()
    good = _read_text(PATH)
    assert accounts.load_meta(AID)
    PATH.write_text("{")
    assert accounts.load_meta(AID) is None
    try:
        accounts.load_meta(AID, strict=True)
    except json.JSONDecodeError:
        pass
    else:
        raise AssertionError("strict read of a broken file must raise")
    PATH.write_text(good)
    _age()
    assert accounts.load_meta(AID)
    PATH.unlink()
    assert accounts.load_meta(AID) is None


def case_the_all_read_mark_outlives_an_account_save_and_a_failed_relink():
    _fresh()
    (accounts.account_dir(AID) / accounts.READ_BEFORE_FILE).unlink(missing_ok=True)
    accounts.keep_read_before(AID, 5000)
    accounts.upsert_account(AID, nickname="Bea")
    try:
        with accounts.session_metadata(AID, platform="onlyfans", name=None, nickname="Cy"):
            accounts.keep_read_before(AID, 6000)
            raise RuntimeError("disk full")
    except RuntimeError:
        pass
    accounts.keep_read_before(AID, 4000)
    assert accounts.load_meta(AID)["nickname"] == "Bea"
    assert accounts.read_before(AID) == accounts.datetime(1970, 1, 1, 0, 0, 6)


def case_no_mark_for_an_account_that_is_not_there():
    accounts.keep_read_before("700199", 5000)
    assert not accounts.account_dir("700199").exists()
    assert accounts.read_before("700199") is None


Path.read_text = _counting

if __name__ == "__main__":
    _harness.run()
