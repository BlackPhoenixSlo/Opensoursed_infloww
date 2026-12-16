import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path[:0] = ["/src/scripts/demo-shots"]
sys.path.append("/app/service")
import dataset  # noqa: E402
import privacy_creator  # noqa: E402
from seed import Api, seed  # noqa: E402

APP, PASSWORD, OUT = sys.argv[1:4]
DB = Path("/app/service/data/chatterly.db")
jar: dict[str, str] = {}


class Res:
    def __init__(self, status: int, body: bytes):
        self.status, self.ok, self._body = status, 200 <= status < 300, body

    def text(self) -> str:
        return self._body.decode()

    def json(self):
        return json.loads(self._body)


class Request:
    def fetch(self, url, method="GET", data=None, headers=None):
        h = dict(headers or {})
        if jar:
            h["cookie"] = "; ".join(f"{k}={v}" for k, v in jar.items())
        req = urllib.request.Request(url, data=data.encode() if data else None, headers=h, method=method)
        try:
            r = urllib.request.urlopen(req, timeout=120)
        except urllib.error.HTTPError as e:
            r = e
        for c in r.headers.get_all("set-cookie") or []:
            k, _, v = c.split(";", 1)[0].partition("=")
            jar[k.strip()] = v.strip()
        return Res(r.status, r.read())

    def post(self, url, data):
        return self.fetch(url, "POST", json.dumps(data), {"content-type": "application/json"})


rq = Request()
d = dataset.build()
privacy_creator.add(d)
r = rq.post(f"{APP}/auth/register", {"username": dataset.OWNER_USERNAME, "password": PASSWORD})
if not r.ok:
    sys.exit(f"register -> {r.status} {r.text()[:200]}")
user_id = r.json()["user_id"]
seed(d, db=DB, sessions=Path("/app/service/sessions"), user_id=user_id, api=Api(rq, APP))
privacy_creator.seed_db(DB, d, user_id, d.employees[dataset.MANAGER]["username"])
Path(OUT).write_text("; ".join(f"{k}={v}" for k, v in jar.items()))
print(f"seeded user={user_id} creators={len(d.creators)} messages={len(d.messages)}")
