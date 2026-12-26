#!/usr/bin/env python3
import base64
import json
import re
import shutil
import subprocess
from pathlib import Path

import _harness

EXT = Path(__file__).resolve().parents[2] / "loginExtensionMulti"
MANIFEST = json.loads((EXT / "manifest.json").read_text())
NODE = shutil.which("node")
assert NODE, "node is needed to run the extension's own code"

RUN = r"""
const src = require("node:fs").readFileSync(process.argv[1], "utf8");
const { EXTRA_PLATFORMS, buildSession } = require("node:vm").runInThisContext(
  `(() => { ${src}; return { EXTRA_PLATFORMS, buildSession }; })()`);
const jobs = JSON.parse(process.argv[2]);
const out = jobs.map(({ key, cookies, page }) => {
  const p = EXTRA_PLATFORMS.find((x) => x.key === key);
  try {
    return { probe: p.probe?.(cookies) || null, blob: buildSession(p, cookies, { local: {}, session: {}, languages: ["fr-FR", "en"], userAgent: "UA", ...page }) };
  } catch (e) { return { error: e.message }; }
});
console.log(JSON.stringify({ table: EXTRA_PLATFORMS.map((p) => [p.key, p.origins, p.cookieDomain || null]), out }));
"""


def _jwt(claims: dict) -> str:
    return "h." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".s"


def _cookie(name: str, value: str) -> dict:
    return {"name": name, "value": value, "domain": ".x", "path": "/"}


def _run(*jobs: tuple) -> dict:
    payload = [{"key": k, "cookies": c, "page": p} for k, c, p in jobs]
    r = subprocess.run([NODE, "-e", RUN, str(EXT / "platforms.js"), json.dumps(payload)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


AMP = "CognitoIdentityServiceProvider.client1"
MYM = [_cookie(f"{AMP}.LastAuthUser", "a%40b.c"), _cookie(f"{AMP}.a%40b.c.accessToken", "acc"),
       _cookie(f"{AMP}.a%40b.c.idToken", "idt"), _cookie(f"{AMP}.a%40b.c.refreshToken", "ref"),
       _cookie(f"{AMP}.other.accessToken", "wrong"), _cookie("PHPSESSID", "php")]


def case_every_content_script_host_has_a_host_permission():
    hosts = set(MANIFEST["host_permissions"])
    matches = {m for cs in MANIFEST["content_scripts"] for m in cs["matches"]}
    assert matches - hosts == set(), f"content-script hosts without host_permissions: {sorted(matches - hosts)}"


def case_required_hosts_are_pinned_and_already_approved_by_the_store_users():
    live_2_1_3 = {f"https://{sub}{site}.com/*" for sub in ("", "*.") for site in ("onlyfans", "fansly")}
    want = {"https://onlyfans.com/*", "https://*.onlyfans.com/*", "https://fansly.com/*"}
    assert want <= live_2_1_3, "a new required host turns the extension off for every user"
    assert sorted(MANIFEST["host_permissions"]) == sorted(want)


def case_permissions_are_exactly_the_ones_the_code_uses():
    assert MANIFEST["permissions"] == ["storage", "cookies", "scripting", "clipboardWrite"]


def _shipped_list(file: str, const: str) -> list:
    return json.loads(re.search(rf"const {const} = (\[[^\]]*\]);", (EXT / file).read_text()).group(1))


def case_optional_hosts_are_exactly_what_the_popup_asks_for():
    asked = {o for _, origins, _ in _run()["table"] for o in origins}
    privacy = _shipped_list("background.js", "PRIVACY_HOSTS")
    assert _shipped_list("popup.js", "origins") == privacy
    assert set(MANIFEST["optional_host_permissions"]) == asked | set(privacy)


def case_every_cookie_domain_is_inside_an_origin_of_its_row():
    def covers(origin: str, domain: str) -> bool:
        host = origin.split("://", 1)[1].split("/", 1)[0]
        return host == domain or (host.startswith("*.") and ("." + domain).endswith("." + host[2:]))
    rows = [(k, d, o) for k, o, d in _run()["table"] if d]
    assert rows, "no row reads cookies"
    bad = [(k, d) for k, d, origins in rows if not any(covers(o, d) for o in origins)]
    assert bad == [], f"cookieDomain outside the row's origins: {bad}"


def case_each_platform_copies_its_own_session():
    big = "12345678901234567890"
    php = _cookie("PHPSESSID", "php")
    out = _run(
        ("mym", MYM, {"probe": '{"id": %s, "username": "x"}' % big}),
        ("justforfans", [php, _cookie("jffUserID", "77")], {}),
        ("loyalfans", [_cookie("NEXOSESSION", "nexo")], {}),
        ("manyvids", [php], {"probe": '{"isLoggedIn": true, "user": {"userId": 9}}'}),
        ("passes", [], {"local": {"access-token": json.dumps(_jwt({"sub": "u-1"})), "refresh-token": '"r"',
                                  "deviceToken": "d", "theme": "dark"}}),
        ("subs", [php], {"probe": '{"user": {"id": "s-1"}}'}),
        ("fanfix", [php], {"local": {"a": "1"}, "session": {"b": "2"}}),
        ("fancentro", [php], {}),
    )["out"]
    blobs = [o["blob"] for o in out]
    assert [b["accountId"] for b in blobs] == [big, "77", None, "9", "u-1", "s-1", None, None], blobs
    assert all(b["user_agent"] == "UA" and b["accept_language"] == "fr-FR,en;q=0.9" for b in blobs)
    mym, _, loyal, _, passes, _, fanfix, _ = blobs
    assert mym["cognito"] == {"client_id": "client1", "username": "a@b.c", "access_token": "acc",
                              "id_token": "idt", "refresh_token": "ref"}, mym
    assert [c["name"] for c in mym["cookies"]] == ["PHPSESSID"], mym
    assert out[0]["probe"] == {"url": "https://api.mym.fans/creators/me", "bearer": "acc"}, out[0]
    assert loyal["token"] == "nexo"
    assert passes["refresh_token"] == "r" and passes["device"] == {"deviceToken": "d"}, passes
    assert fanfix["local_storage"] == {"a": "1"} and fanfix["session_storage"] == {"b": "2"}, fanfix


def case_signed_out_tab_copies_nothing():
    out = _run(
        ("mym", [_cookie("PHPSESSID", "x")], {}), ("mym", MYM, {"probe": None}),
        ("justforfans", [_cookie("jffUserID", "0")], {}), ("loyalfans", [], {}),
        ("manyvids", [], {"probe": '{"isLoggedIn": false}'}), ("passes", [], {}), ("subs", [], {"probe": "{}"}),
    )["out"]
    assert all("blob" not in o and o["error"] for o in out), out


_harness.run()
