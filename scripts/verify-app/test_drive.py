import importlib.util
import json
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("verify_app_drive", Path(__file__).with_name("drive.py"))
drive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(drive)


def run_main(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["drive.py", *argv])
    with pytest.raises(SystemExit) as exit_:
        drive.main()
    return exit_.value.code, json.loads(capsys.readouterr().out)


def test_up_privacy_refuses_without_the_generated_tree(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(drive, "PRIVACY_TREE", tmp_path / "missing/pages")
    monkeypatch.setattr(drive, "RUNS", tmp_path / "runs")
    code, res = run_main(monkeypatch, capsys, "up", "--privacy")
    assert code != 0
    assert res["ok"] is False
    assert "app/public/privacy-mirror/pages" in res["error"]
    assert not (tmp_path / "runs").exists()


def test_up_privacy_refuses_an_empty_tree(tmp_path, monkeypatch, capsys):
    (tmp_path / "pages/home").mkdir(parents=True)
    monkeypatch.setattr(drive, "PRIVACY_TREE", tmp_path / "pages")
    monkeypatch.setattr(drive, "RUNS", tmp_path / "runs")
    code, res = run_main(monkeypatch, capsys, "up", "--privacy")
    assert code != 0
    assert res["ok"] is False


def test_privacy_urls_are_the_bare_route_and_each_section():
    urls = drive.privacy_urls("http://127.0.0.1:3000")
    assert urls[0] == "http://127.0.0.1:3000/privacy-manager"
    assert "http://127.0.0.1:3000/privacy-manager/myprivacy" in urls
    assert "http://127.0.0.1:3000/privacy-manager/banco" in urls
    assert "http://127.0.0.1:3000/privacy-manager/settings" in urls
    assert len(urls) == 1 + 11


def test_up_refuses_privacy_with_fansly(tmp_path, monkeypatch, capsys):
    (tmp_path / "pages/home").mkdir(parents=True)
    (tmp_path / "pages/home/index.html").write_text("<p>x</p>")
    monkeypatch.setattr(drive, "PRIVACY_TREE", tmp_path / "pages")
    monkeypatch.setattr(drive, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(sys, "argv", ["drive.py", "up", "--privacy", "--fansly"])
    with pytest.raises(SystemExit) as exit_:
        drive.main()
    assert exit_.value.code == 2 and "not allowed with" in capsys.readouterr().err
    assert not (tmp_path / "runs").exists()


def test_up_loyalfans_refuses_without_the_generated_tree(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(drive, "LOYALFANS_TREE", tmp_path / "missing/pages")
    monkeypatch.setattr(drive, "RUNS", tmp_path / "runs")
    code, res = run_main(monkeypatch, capsys, "up", "--loyalfans")
    assert code != 0
    assert res["ok"] is False
    assert "app/public/loyalfans-mirror/pages" in res["error"]
    assert "scripts/loyalfans-mirror.mjs" in res["error"]
    assert not (tmp_path / "runs").exists()


def loyalfans_tree(tmp_path, monkeypatch, files, rows):
    (tmp_path / "pages/home").mkdir(parents=True)
    for f in files:
        (tmp_path / "pages" / f"{f}.html").write_text("<p>x</p>")
    table = "".join(f'  "{k}": "x",\n' for k in rows)
    (tmp_path / "pages.ts").write_text("export const LOYALFANS_MIRROR_PAGES: Record<string, string> = {\n" + table + "};\n")
    monkeypatch.setattr(drive, "LOYALFANS_TREE", tmp_path / "pages")
    monkeypatch.setattr(drive, "LOYALFANS_PAGES", tmp_path / "pages.ts")
    monkeypatch.setattr(drive, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(drive.subprocess, "Popen", lambda *_, **__: pytest.fail("a stack was started"))


@pytest.mark.parametrize("files, rows", [([], []), (["home"], []), ([], ["home"]), (["home"], ["home", "home/state-photos"]),
                                         (["home", "home/state-photos"], ["home"])],
                         ids=["nothing", "stray page, empty table", "table without pages", "page missing", "page not in the table"])
def test_up_loyalfans_refuses_a_tree_that_is_not_its_pages_table(files, rows, tmp_path, monkeypatch, capsys):
    loyalfans_tree(tmp_path, monkeypatch, files, rows)
    code, res = run_main(monkeypatch, capsys, "up", "--loyalfans")
    assert code != 0
    assert "scripts/loyalfans-mirror.mjs" in res["error"]
    assert not (tmp_path / "runs").exists()


@pytest.mark.parametrize("other", ["--fansly", "--fanvue-fixtures", "--privacy"])
def test_up_refuses_loyalfans_with_another_platform(other, tmp_path, monkeypatch, capsys):
    loyalfans_tree(tmp_path, monkeypatch, ["home"], ["home"])
    monkeypatch.setattr(sys, "argv", ["drive.py", "up", "--loyalfans", other])
    with pytest.raises(SystemExit) as exit_:
        drive.main()
    assert exit_.value.code == 2 and "not allowed with" in capsys.readouterr().err
    assert not (tmp_path / "runs").exists()


def test_up_refuses_loyalfans_with_the_fanvue_fake(tmp_path, monkeypatch, capsys):
    loyalfans_tree(tmp_path, monkeypatch, ["home"], ["home"])
    code, res = run_main(monkeypatch, capsys, "up", "--loyalfans", "--fanvue")
    assert code != 0 and "one per run" in res["error"]
    assert not (tmp_path / "runs").exists()


def test_loyalfans_urls_are_the_bare_route_and_each_page_without_states(tmp_path, monkeypatch):
    table = tmp_path / "pages.ts"
    table.write_text("""export const LOYALFANS_MIRROR_PAGES: Record<string, string> = {
  "home": "Home",
  "home/state-main-menu": "Home · Main menu",
  "messages/thread": "Messages · Thread",
};
""")
    monkeypatch.setattr(drive, "LOYALFANS_PAGES", table)
    assert drive.loyalfans_urls("http://127.0.0.1:3000") == [
        "http://127.0.0.1:3000/loyalfans-manager",
        "http://127.0.0.1:3000/loyalfans-manager/home",
        "http://127.0.0.1:3000/loyalfans-manager/messages/thread"]


SEND = "api/of/v2/chats/7/messages"


@pytest.mark.parametrize("method,path,header,query,expected", [
    ("POST", SEND, "relay-only", None, False),
    ("DELETE", SEND, "relay-only", None, False),
    ("POST", SEND, "sender", None, True),
    ("GET", SEND, "relay-only", None, True),
    ("GET", SEND, "sender", None, True),
    ("GET", SEND, "other", None, False),
    ("POST", SEND, "other", None, False),
    ("POST", SEND, None, None, False),
    ("GET", "admin/messages", None, "relay-only", True),
    ("GET", "admin/messages", None, "other", False),
    ("POST", "admin/messages", "sender", "sender", False),
])
def test_only_send_accounts_write_to_the_relay(method, path, header, query, expected):
    relay, send = frozenset({"relay-only", "sender"}), frozenset({"sender"})
    assert drive.relay_answers(method, path, header, query, relay, send) is expected


def test_privacy_creator_is_answered_by_the_real_shim_and_refuses_the_unrecorded(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_SHOTS_TMP", str(tmp_path))
    monkeypatch.syspath_prepend(str(drive.SHOTS))
    import privacy_creator as pc
    from privacy_client import PrivacyAPIError
    from privacy_shim import PrivacyShimClient

    client = pc.shim("test")
    assert type(client) is PrivacyShimClient
    assert client.me()["id"] == pc.ACCOUNT
    assert [r["id"] for r in client.list_chats()["list"]] == [pc.FAN]
    assert {m["fromUser"]["id"] for m in client.get_messages(pc.FAN)["list"]} == {pc.FAN}
    assert pc.THREAD["route"] == f"/messages-pro/{pc.ACCOUNT}/{pc.FAN}"
    with pytest.raises(PrivacyAPIError):
        client.sales_currency("2026-12-01", "2026-12-02")
    refused = [json.loads(line) for line in (tmp_path / "server-offhost.jsonl").read_text().splitlines()]
    assert [r["via"] for r in refused] == ["privacy_stub"]
    assert refused[0]["target"].startswith("GET /financial/api/creatorstats/statsSummaryMp")


def test_loyalfans_creator_has_a_readable_session_and_the_real_shims_profile(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(drive.SHOTS))
    import dataset
    import loyalfans_creator as lc
    from loyalfans_session import LoyalFansSession
    from seed import session_files

    d = dataset.build()
    lc.add(d)
    (name, text), = session_files(d.creators[-1], d.now).items()
    (tmp_path / name).write_text(text)
    assert name == "loyalfans_session.json"
    assert LoyalFansSession(tmp_path / name).read()["uid"] == lc.ACCOUNT == d.creators[-1]["id"]
    me = lc.LoyalfansFixtures(d).answer("GET", "/api/of/v2/users/me", {}, lc.ACCOUNT)
    assert (me["name"], me["username"], me["avatar"], "header" in me) == (lc.NAME, lc.HANDLE, lc.AVATAR, False)
