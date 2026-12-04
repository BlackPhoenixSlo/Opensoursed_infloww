import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _harness

import asyncio
import base64
import json
import logging
import os
import tempfile
import time
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

TMP = pathlib.Path(tempfile.mkdtemp(prefix="push_fcm_test_"))
KEY_FILE = TMP / "fcm-service-account.json"
os.environ["FCM_SERVICE_ACCOUNT_FILE"] = str(KEY_FILE)
os.environ["VAPID_SUBJECT"] = "mailto:push-test@example.com"
os.environ["VAPID_PRIVATE_KEY"] = ""
os.environ["VAPID_KEY_FILE"] = str(TMP / "vapid.pem")

_harness.bootstrap()

TOKEN_URI = "https://oauth2.example.test/token"
DEVICE = "dEv1ce-T0ken_" + "x" * 140 + ":APA91b"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"


SECRETS: set[str] = set()


@pytest.fixture(autouse=True)
def check_secrets(caplog, request):
    SECRETS.clear()
    try:
        with caplog.at_level(logging.DEBUG, logger="of-relay"):
            yield
    finally:
        KEY_FILE.unlink(missing_ok=True)
    lines = [r.getMessage() for r in caplog.records if r.name.startswith("of-relay")]
    text = "\n".join(lines)
    devices = [DEVICE[:40], *getattr(request.module, "DEVICE_PREFIXES", ())]
    assert not any(secret in text for secret in (*SECRETS, *devices, "PRIVATE KEY", "Bearer")), "secret leaked into push logs"


_mtime = [time.time_ns()]


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _pem(key) -> str:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


def _bump() -> None:
    _mtime[0] += 1_000_000_000
    os.utime(KEY_FILE, ns=(_mtime[0], _mtime[0]))


def _write(raw: str) -> None:
    KEY_FILE.write_text(raw)
    _bump()


def _install(project="proj-a", token_uri: str | None = TOKEN_URI, drop=(), key=None, kid="kid-1"):
    key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = _pem(key)
    SECRETS.add(pem.split("-----")[2].strip()[:64])
    doc = {"type": "service_account", "project_id": project, "private_key_id": kid, "private_key": pem,
           "client_email": f"relay@{project}.iam.example.com", "token_uri": token_uri}
    if token_uri is None:
        del doc["token_uri"]
    for k in drop:
        del doc[k]
    _write(json.dumps(doc))
    return key


class Google:
    def __init__(self, key, mint=None, fcm=None, mint_delay=0.0):
        self.pub = key.public_key()
        self.mint = mint or (lambda n: httpx.Response(200, json={"access_token": f"ya29.tok-{n}", "expires_in": 3599}))
        self.fcm = fcm or (lambda n, req: httpx.Response(200, json={"name": "projects/p/messages/1"}))
        self.mint_delay = mint_delay
        self.entered: asyncio.Event | None = None
        self.gate: asyncio.Event | None = None
        self.mints: list[dict] = []
        self.sends: list[httpx.Request] = []
        self.token_urls: list[str] = []
        self.hits: list[str] = []

    async def __call__(self, req: httpx.Request) -> httpx.Response:
        self.hits.append(str(req.url))
        assert req.method == "POST", req.method
        if req.url.host == "fcm.googleapis.com":
            self.sends.append(req)
            return self.fcm(len(self.sends), req)
        self.token_urls.append(str(req.url))
        form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
        h, c, s = form["assertion"].split(".")
        self.pub.verify(_b64d(s), f"{h}.{c}".encode(), padding.PKCS1v15(), hashes.SHA256())
        self.mints.append({"form": form, "header": json.loads(_b64d(h)), "claims": json.loads(_b64d(c))})
        if self.mint_delay:
            await asyncio.sleep(self.mint_delay)
        if self.gate is not None:
            self.entered.set()
            await self.gate.wait()
        r = self.mint(len(self.mints))
        tok = r.json().get("access_token") if r.status_code == 200 and b"access_token" in r.content else None
        if isinstance(tok, str) and tok:
            SECRETS.add(tok)
        return r


def _body(req: httpx.Request) -> dict:
    return json.loads(req.content)


