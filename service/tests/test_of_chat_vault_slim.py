from __future__ import annotations

import copy
import json
from pathlib import Path
import re
import sys

SERVICE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVICE_DIR.parent
FIXTURES = REPO_ROOT / "app" / "lib" / "__fixtures__" / "of"
if str(SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICE_DIR))

import of_chat_vault_slim


def _load(name: str):
    return json.loads((FIXTURES / name).read_text())


def case_slim_media_variants_and_fallbacks():
    full_media = {
        "id": 101,
        "type": "video",
        "canView": True,
        "isReady": True,
        "duration": 18,
        "width": 1080,
        "height": 1920,
        "counters": {"likesCount": 5},
        "convertedToVideo": False,
        "hasCustomPreview": True,
        "listStates": [
            {"id": 1, "type": "custom", "name": "VIP", "hasMedia": True, "canAddMedia": True},
            {"id": 2, "type": "custom", "name": "Empty", "hasMedia": False, "canAddMedia": True},
        ],
        "files": {
            "thumb": {"url": "https://cdn/thumb.jpg", "width": 300, "height": 300, "size": 12000},
            "squarePreview": {"url": "https://cdn/sq.jpg", "width": 300, "height": 300},
            "preview": {
                "url": "https://cdn/prev.jpg",
                "width": 720,
                "options": [{"url": "https://cdn/frame1.jpg", "width": 720}],
            },
            "full": {
                "url": "https://cdn/full.mp4",
                "duration": 18,
                "width": 1080,
                "size": 999999,
                "sources": ["https://cdn/s1.mp4"],
            },
            "drm": {"manifest": {"hls": "https://cdn/m.m3u8", "dash": None}},
        },
        "videoSources": {"240": None, "720": "https://cdn/720.mp4"},
    }
    snap = copy.deepcopy(full_media)
    slim = of_chat_vault_slim.slim_media(full_media)
    assert full_media == snap
    assert slim["files"]["squarePreview"] == {"url": "https://cdn/sq.jpg", "width": 300, "height": 300}
    assert "counters" not in slim
    assert slim["width"] == 1080 and slim["height"] == 1920
    assert slim["files"]["thumb"] == {"url": "https://cdn/thumb.jpg", "width": 300, "height": 300}
    assert slim["files"]["preview"] == {
        "url": "https://cdn/prev.jpg",
        "width": 720,
        "options": [{"url": "https://cdn/frame1.jpg"}],
    }
    assert slim["files"]["full"] == {"url": "https://cdn/full.mp4", "width": 1080, "duration": 18}
    assert slim["files"]["drm"] == {"manifest": {"hls": "https://cdn/m.m3u8"}}
    assert slim["videoSources"] == {"720": "https://cdn/720.mp4"}
    assert slim["listStates"] == [{"id": 1, "type": "custom", "name": "VIP", "hasMedia": True}]

    sq_only = {
        "id": 102,
        "type": "photo",
        "files": {"squarePreview": {"url": "https://cdn/sq-only.jpg", "size": 50}},
        "videoSources": {"240": None, "720": None},
    }
    slim_sq = of_chat_vault_slim.slim_media(sq_only)
    assert slim_sq["files"]["squarePreview"] == {"url": "https://cdn/sq-only.jpg"}
    assert "videoSources" not in slim_sq
    assert "listStates" not in slim_sq

    unfiled = {
        "id": 103,
        "type": "photo",
        "listStates": [{"id": 2, "type": "custom", "name": "Empty", "hasMedia": False}],
    }
    assert of_chat_vault_slim.slim_media(unfiled)["listStates"] == []
    assert of_chat_vault_slim.slim_media({"id": 104, "type": "photo", "listStates": []})["listStates"] == []

    stable = of_chat_vault_slim.slim_media(full_media, has_stable_thumb=True)
    assert "thumb" not in stable["files"]
    assert "squarePreview" not in stable["files"]
    assert stable["files"]["preview"]["url"] == "https://cdn/prev.jpg"
    assert stable["files"]["full"]["url"] == "https://cdn/full.mp4"


def case_slim_messages_page_on_fixture():
    raw = _load("messages-chat-media-locked.json")
    raw["list"][0]["releaseForms"] = [{"id": 9, "name": "Creator"}]
    raw["list"][0]["previews"] = [123]
    raw["list"][0]["isAddedToBookmarks"] = True
    raw["list"][0]["canReport"] = True
    raw["list"][0]["isMediaReady"] = True
    snap = copy.deepcopy(raw)
    slim = of_chat_vault_slim.slim_messages_page(raw)
    assert raw == snap
    assert len(slim["list"]) == len(raw["list"])
    first = slim["list"][0]
    assert first["id"] == raw["list"][0]["id"]
    assert first["releaseForms"] == [{"id": 9, "name": "Creator"}]
    assert first["previews"] == [123]
    assert first["isAddedToBookmarks"] is True
    assert first["canReport"] is True
    assert first["isMediaReady"] is True
    assert "isMarkdownDisabled" not in first
    assert "squarePreview" in first["media"][0]["files"]
    before = len(json.dumps(raw))
    after = len(json.dumps(slim))
    assert after < before * 0.82, f"expected >=18% shrink, got {before} -> {after}"


def case_slim_chat_detail_on_fixture():
    raw = _load("messages-chat.json")
    snap = copy.deepcopy(raw)
    slim = of_chat_vault_slim.slim_chat_row(raw)
    assert raw == snap
    assert slim["hasPurchasedFeed"] == raw["hasPurchasedFeed"]
    assert slim["canGoToProfile"] == raw["canGoToProfile"]
    assert slim["withUser"]["id"] == raw["withUser"]["id"]
    assert slim["withUser"]["isBlocked"] == raw["withUser"]["isBlocked"]
    assert "header" not in slim["withUser"]
    assert "listsStates" not in slim["withUser"]
    assert "isCallReady" not in slim
    before = len(json.dumps(raw))
    after = len(json.dumps(slim))
    assert after < before * 0.5, f"expected >50% shrink, got {before} -> {after}"


def case_slim_vault_media_and_lists_on_fixtures():
    vm = _load("vault-media-all.json")
    slim_vm = of_chat_vault_slim.slim_vault_media(vm)
    assert len(slim_vm["list"]) == len(vm["list"])
    for item in slim_vm["list"]:
        for ls in item.get("listStates") or []:
            assert ls.get("hasMedia")
        assert "counters" not in item
    vm_before = len(json.dumps(vm))
    vm_after = len(json.dumps(slim_vm))
    assert vm_after < vm_before * 0.70, f"expected >=30% shrink, got {vm_before} -> {vm_after}"

    vl = _load("vault-lists.json")
    slim_vl = of_chat_vault_slim.slim_vault_lists(vl)
    assert len(slim_vl["list"]) == len(vl["list"])
    assert slim_vl["list"][0]["medias"][0]["url"] == vl["list"][0]["medias"][0]["url"]
    assert slim_vl["all"]["photosCount"] == vl["all"]["photosCount"]


def case_wire_bytes_stay_at_the_measured_floor():
    ceilings = {
        ("slim_messages_page", "messages-thread.json"): 35_708,
        ("slim_messages_page", "messages-chat-media-locked.json"): 10_509,
        ("slim_chats_page", "messages-chats.json"): 9_443,
        ("slim_chat_row", "messages-chat.json"): 1_216,
        ("slim_vault_media", "vault-media-all.json"): 23_873,
        ("slim_vault_lists", "vault-lists.json"): 6_475,
    }
    for (fn, fixture), most in ceilings.items():
        out = getattr(of_chat_vault_slim, fn)(_load(fixture))
        size = len(json.dumps(out, separators=(",", ":"), ensure_ascii=False).encode())
        assert size <= most, (fn, fixture, size, most)


def case_other_shapes_pass_through():
    for fn in ("slim_messages_page", "slim_chats_page", "slim_chat_row", "slim_vault_media", "slim_vault_lists"):
        for odd in (None, [], "x", {"error": {"code": 1}}, {"list": None}):
            if fn in ("slim_chat_row", "slim_vault_media") and isinstance(odd, dict):
                continue
            assert getattr(of_chat_vault_slim, fn)(odd) is odd, (fn, odd)
    assert of_chat_vault_slim.slim_chats_page({"chats": [{"id": 1, "x": 2}, None]}) == {"chats": [{"id": 1}, None]}
    page = of_chat_vault_slim.slim_messages_page({"list": [{"id": 1, "media": [None, {"id": 2, "x": 1}]}]})
    assert page == {"list": [{"id": 1, "media": [None, {"id": 2}]}]}


def case_a_link_of_the_wrong_kind_is_dropped_and_a_blank_size_stays():
    ok = {"url": "u", "width": 0, "height": "", "duration": ""}
    for odd in (0, False, [], {}, ""):
        bad = {"url": odd}
        media = {"files": {"thumb": bad, "squarePreview": bad, "source": ok, "full": ok,
                           "preview": {**bad, "options": [bad, {"url": "o"}, None]},
                           "drm": {"manifest": {"hls": odd, "dash": "d"}}},
                 "videoSources": {"720": odd, "240": "v"}}
        files = {"preview": {"options": [{"url": "o"}]}, "full": ok, "source": {k: ok[k] for k in ("url", "width", "height")},
                 "drm": {"manifest": {"dash": "d"}}}
        assert of_chat_vault_slim.slim_media(media) == {"files": files, "videoSources": {"240": "v"}}, odd
        assert of_chat_vault_slim.slim_media(media, has_stable_thumb=True)["files"] == files, odd
    for odd in (0, False, [], {}, "", 7, ["x"]):
        row = {"withUser": {"id": 1, "avatarThumbs": {"c50": odd, "c144": "a"}}}
        assert of_chat_vault_slim.slim_chat_row(row) == {"withUser": {"id": 1, "avatarThumbs": {"c144": "a"}}}, odd


def _ts_block_keys(rel_path: str, decl: str) -> set[str]:
    src = (REPO_ROOT / rel_path).read_text()
    m = re.search(rf"export {decl}\b[^{{]*\{{(.*?)\n\}};?", src, re.S)
    assert m, f"{decl} not found in {rel_path}"
    keys: set[str] = set()
    depth = 0
    for ln in m.group(1).splitlines():
        s = ln.strip()
        if depth == 0:
            km = re.match(r"^([A-Za-z_]\w*)\??\s*:", s)
            if km:
                keys.add(km.group(1))
        depth += s.count("{") - s.count("}")
    return keys


def case_kept_keys_cover_app_readers():
    of_msg = {k for k in _ts_block_keys("app/lib/relayTypes.ts", "interface OFMessage") if not k.startswith("_")}
    thread_msg = _ts_block_keys("app/lib/ofMirrorThread.ts", "type ThreadMessage")
    menu_msg = _ts_block_keys("app/lib/ofMirrorMessageMenu.ts", "type MenuMessage")
    nested_msg = {"fromUser", "toUser", "media", "replyToMessage"}
    assert (of_msg | thread_msg | menu_msg) - nested_msg <= set(of_chat_vault_slim._MSG_SCALAR_KEYS)

    of_media = _ts_block_keys("app/lib/relayTypes.ts", "interface OFMedia")
    vault_media = {k for k in _ts_block_keys("app/lib/relayTypes.ts", "interface VaultMedia") if not k.startswith("_")}
    assert (of_media | vault_media) - {"files", "videoSources"} <= set(of_chat_vault_slim._MEDIA_SCALAR_KEYS)

    of_chat = {k for k in _ts_block_keys("app/lib/relayTypes.ts", "interface OFChatItem") if not k.startswith("_")}
    assert (of_chat - {"withUser", "lastMessage"}) | {"hasPurchasedFeed"} <= set(of_chat_vault_slim._CHAT_ROW_KEYS)

    of_user_mini = _ts_block_keys("app/lib/relayTypes.ts", "interface OFUserMini")
    avatar_user = _ts_block_keys("app/lib/ofMirrorAvatar.ts", "interface AvatarUser") - {"avatarThumbs"}
    mirror_chat_src = (REPO_ROOT / "app/lib/ofMirrorChat.ts").read_text()
    assert "tipsEnabled" in mirror_chat_src
    assert (of_user_mini | avatar_user | {"tipsEnabled"}) <= set(of_chat_vault_slim._CHAT_USER_KEYS)
    assert of_chat_vault_slim.slim_chat_row({"withUser": {"id": 1, "tipsEnabled": True}})["withUser"]["tipsEnabled"] is True

    vault_list = _ts_block_keys("app/lib/relayTypes.ts", "interface VaultList")
    assert vault_list - {"medias"} <= set(of_chat_vault_slim._VAULT_LIST_KEYS)

    editor_src = (REPO_ROOT / "app/components/vault/VaultItemEditor.tsx").read_text()
    assert "Array.isArray(ls)" in editor_src
    assert of_chat_vault_slim.slim_media({"id": 1, "type": "photo", "listStates": [{"id": 9, "hasMedia": False}]})["listStates"] == []


def main():
    case_slim_media_variants_and_fallbacks()
    case_slim_messages_page_on_fixture()
    case_slim_chat_detail_on_fixture()
    case_slim_vault_media_and_lists_on_fixtures()
    case_wire_bytes_stay_at_the_measured_floor()
    case_other_shapes_pass_through()
    case_a_link_of_the_wrong_kind_is_dropped_and_a_blank_size_stays()
    case_kept_keys_cover_app_readers()
    print("ALL PASS")


if __name__ == "__main__":
    main()
