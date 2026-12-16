#!/usr/bin/env python3
from __future__ import annotations

import _harness  # MUST be first (binds a temp DB; this file never touches it)

from login_sessions import device_label  # noqa: E402

MAC_CHROME = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
IPHONE_SAFARI = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
                 "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1")
IPAD_SAFARI = ("Mozilla/5.0 (iPad; CPU OS 16_6 like Mac OS X) AppleWebKit/605.1.15 "
               "(KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1")
ANDROID_CHROME = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36")
ANDROID_TABLET = ("Mozilla/5.0 (Linux; Android 13; SM-X710) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
WIN_FIREFOX = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0"
WIN_EDGE = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0")
LINUX_CHROME = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36")
IPHONE_CHROME = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
                 "(KHTML, like Gecko) CriOS/131.0.6778.73 Mobile/15E148 Safari/604.1")
ANDROID_SHELL = ("Mozilla/5.0 (Linux; Android 14; Pixel 8 Build/AP2A; wv) AppleWebKit/537.36 "
                 "(KHTML, like Gecko) Version/4.0 Chrome/131.0.0.0 Mobile Safari/537.36 "
                 "InflowwwwApp/com.inflowwww.app")
IOS_SHELL = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Mobile/15E148 InflowwwwApp/com.inflowwww.app")
ELECTRON_WIN = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                "inflowwww/1.4.0 Chrome/130.0.0.0 Electron/33.0.0 Safari/537.36")
ELECTRON_MAC = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                "(KHTML, like Gecko) inflowwww/1.4.0 Chrome/130.0.0.0 Electron/33.0.0 Safari/537.36")

UNKNOWN = {"kind": "desktop", "os": "Unknown", "browser": "Browser"}
APP = "Inflowwww app"

TABLE = [
    ("Chrome on Mac", MAC_CHROME, {"kind": "desktop", "os": "Mac", "browser": "Chrome"}),
    ("Safari on iPhone", IPHONE_SAFARI, {"kind": "phone", "os": "iPhone", "browser": "Safari"}),
    ("Safari on iPad", IPAD_SAFARI, {"kind": "tablet", "os": "iPad", "browser": "Safari"}),
    ("Chrome on Android phone", ANDROID_CHROME, {"kind": "phone", "os": "Android", "browser": "Chrome"}),
    ("Chrome on Android tablet", ANDROID_TABLET, {"kind": "tablet", "os": "Android", "browser": "Chrome"}),
    ("Firefox on Windows", WIN_FIREFOX, {"kind": "desktop", "os": "Windows", "browser": "Firefox"}),
    ("Edge on Windows", WIN_EDGE, {"kind": "desktop", "os": "Windows", "browser": "Edge"}),
    ("Chrome on Linux", LINUX_CHROME, {"kind": "desktop", "os": "Linux", "browser": "Chrome"}),
    ("Chrome on iPhone", IPHONE_CHROME, {"kind": "phone", "os": "iPhone", "browser": "Chrome"}),
    ("Android shell", ANDROID_SHELL, {"kind": "app", "os": "Android", "browser": APP}),
    ("iOS shell", IOS_SHELL, {"kind": "app", "os": "iPhone", "browser": APP}),
    ("Electron on Windows", ELECTRON_WIN, {"kind": "app", "os": "Windows", "browser": APP}),
    ("Electron on Mac", ELECTRON_MAC, {"kind": "app", "os": "Mac", "browser": APP}),
    ("empty", "", UNKNOWN),
    ("None", None, UNKNOWN),
    ("garbage", "curl/8.4.0 ;; \x00 ☃ zzz", UNKNOWN),
    ("long garbage", "x" * 5000, UNKNOWN),
]


def case_table():
    bad = []
    for label, ua, want in TABLE:
        got = device_label(ua)
        if got != want:
            bad.append(f"{label}: {got!r} != {want!r}")
    assert not bad, "\n".join(bad)


if __name__ == "__main__":
    _harness.run()
